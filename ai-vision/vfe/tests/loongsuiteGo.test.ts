import assert from "node:assert/strict"
import test from "node:test"
import { setupCommands } from "../src/pages/onboarding/loongsuite.ts"
import { goGuides } from "../src/pages/onboarding/loongsuiteGo.ts"

test("Go version ranges are guidance, not install commands for existing modules", () => {
  for (const guide of goGuides) {
    const commands = setupCommands(guide)
    assert.ok(commands, guide.id)
    assert.equal(commands.run.startsWith("otel go build "), true, guide.id)
    assert.doesNotMatch(commands.run, /go (get|mod init)|[≥∞]/, guide.id)
    if (guide.example) {
      assert.equal(guide.id === "eino", true, guide.id)
      assert.equal(commands.install, null, guide.id)
      assert.match(setupCommands(guide, true)?.install ?? "", /^go mod init example\.org\/tracecheck && go get /, guide.id)
    } else {
      assert.equal(commands.install, null, guide.id)
      assert.equal(setupCommands(guide, true), null, guide.id)
    }
  }
})

test("official OpenAI module majors stay distinct from community clients", () => {
  const official = goGuides.filter((guide) =>
    guide.dependency.startsWith("github.com/openai/openai-go")
  )
  assert.deepEqual(
    official.map((guide) => guide.dependency.split(" ")[0]),
    [
      "github.com/openai/openai-go",
      "github.com/openai/openai-go/v2",
      "github.com/openai/openai-go/v3",
    ]
  )
  assert.equal(new Set(official.map((guide) => guide.name)).size, 3)
})

test("the community MCP guide excludes the gap between upstream rules", () => {
  const community = goGuides.find((guide) =>
    guide.dependency.startsWith("github.com/mark3labs/mcp-go ")
  )
  assert.equal(community?.category, "tools")
  assert.match(
    community.dependency,
    /\[v0\.20\.0, v0\.20\.2\) ∪ \[v0\.21\.0, ∞\)/
  )
})
