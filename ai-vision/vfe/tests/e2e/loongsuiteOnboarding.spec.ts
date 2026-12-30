import { expect, test } from "@playwright/test"
import { guideAgent, guideFixture, guideSpace } from "./productGuide.fixtures"
import { prepare } from "./traceLabs.fixtures"

test("LoongSuite restores a Node project without a Langfuse catalog or a credential read", async ({
  page,
}, testInfo) => {
  const state = { runs: 0, unexpected: [], guidePending: false }
  const writes: string[] = []
  await prepare(page, "zh-CN")
  await page.route("**/api/**", async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname.endsWith("/agents")) {
      const product = {
        agent_product: "loongsuite",
        agent_name: "loongsuite",
        runtime_type: "loongsuite",
        category: "CUSTOM",
        status: 1,
      }
      return route.fulfill({
        json: {
          code: 0,
          message: "success",
          data: {
            agents: [
              {
                ...product,
                uuid: guideAgent,
                name: "Calculator",
                metadata: { framework: "nodejs" },
              },
            ],
            disabled_agents: [],
            agent_types: [
              { ...product, display_name: "LoongSuite", setup_mode: "OTHER" },
            ],
          },
        },
      })
    }
    if (url.pathname.endsWith("/traces/list")) {
      return route.fulfill({
        json: { code: 0, data: { meta: { totalItems: 0 } } },
      })
    }
    if (request.method() !== "GET") writes.push(url.pathname)
    const result = guideFixture(
      url.pathname,
      request.method(),
      null,
      state,
      url.searchParams
    )
    await route.fulfill({ status: result.status, json: result.body })
  })
  await page.goto(
    `/access/loongsuite-onboarding?spaceId=${guideSpace}&agent_uuid=${guideAgent}`
  )
  const tab = (name: string) => page.getByRole("tab", { name, exact: true })
  await expect(tab("TypeScript")).toHaveAttribute("aria-selected", "true")
  for (const [language, command] of [
    ["TypeScript", "node app.mjs"],
    ["Java", "GenAiTelemetryHandler"],
    ["Go", "otel go build"],
    ["Python", "loongsuite-instrument python app.py"],
  ]) {
    await tab(language).click()
    await expect(
      page.locator("pre").filter({ hasText: command }).first()
    ).toBeVisible()
    await expect(page.locator("body")).not.toContainText("collector.yaml")
    await page.screenshot({ path: testInfo.outputPath(`${language}.png`) })
  }
  expect(writes).toEqual([])
})
