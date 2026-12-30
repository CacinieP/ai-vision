import { expect, test } from "@playwright/test"
import { guideAgent, guideFixture, guideSpace } from "./productGuide.fixtures"
import { prepare, uiText } from "./traceLabs.fixtures"

test("LoongSuite keeps the selected project across dashboard and trace navigation", async ({
  page,
}, testInfo) => {
  const secondUuid = "22222222-2222-4222-8222-222222222222"
  const state = { runs: 0, unexpected: [], guidePending: false }
  const product = {
    agent_product: "loongsuite",
    agent_name: "loongsuite",
    runtime_type: "loongsuite",
    category: "CUSTOM",
    status: 1,
  }
  await prepare(page)
  await page.route("**/api/**", async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname.endsWith("/agents")) {
      return route.fulfill({
        json: {
          code: 0,
          message: "success",
          data: {
            agents: [
              { ...product, uuid: guideAgent, name: "Calculator" },
              {
                ...product,
                uuid: secondUuid,
                name: "QA",
                custom_name: "Support",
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
    const result = guideFixture(
      url.pathname,
      request.method(),
      request.postDataJSON(),
      state,
      url.searchParams
    )
    await route.fulfill({ status: result.status, json: result.body })
  })

  const selector = (name: string) =>
    page.getByRole("button", {
      name: `${uiText("en-US", "agent.selectAgent")}: ${name}`,
      exact: true,
    })
  const expectRead = async (endpoint: string, uuid: string) => {
    const request = await page.waitForRequest((request) =>
      new URL(request.url()).pathname.endsWith(`/traces/${endpoint}`)
    )
    const params =
      request.postDataJSON() ??
      Object.fromEntries(new URL(request.url()).searchParams)
    expect(params).toMatchObject({
      agent_product: "loongsuite",
      agent_uuid: uuid,
    })
  }
  await Promise.all([
    expectRead("metrics", guideAgent),
    page.goto(
      `/dashboard?spaceId=${guideSpace}&agent=loongsuite&agent_uuid=${guideAgent}`
    ),
  ])
  await selector("Calculator").click()
  await expect(page.getByRole("menuitem", { name: /Calculator/ })).toBeVisible()
  const support = page.getByRole("menuitem", { name: /Support/ })
  await expect(support).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath("projects.png") })
  await Promise.all([expectRead("metrics", secondUuid), support.click()])
  await expect(page).toHaveURL(
    (url) => url.searchParams.get("agent_uuid") === secondUuid
  )
  await page.reload()
  await expect(selector("Support")).toBeVisible()
  await Promise.all([
    expectRead("list", secondUuid),
    page.locator('a[href^="/trace?"]').first().click(),
  ])
  await expect(selector("Support")).toBeVisible()
  const dashboard = page.locator('a[href^="/dashboard?"]').first()
  await expect(dashboard).toHaveAttribute(
    "href",
    new RegExp(`agent_uuid=${secondUuid}`)
  )
  await dashboard.click()
  await expect(selector("Support")).toBeVisible()
})
