import assert from "node:assert/strict"
import { spawnSync } from "node:child_process"
import test from "node:test"
import {
  javaApp,
  javaPom,
  nodeApp,
  nodeInstall,
  nodeRun,
} from "../src/pages/onboarding/loongsuiteNative.ts"

test("Node GenAI Utils runs as an ES module with pinned direct dependencies", () => {
  const syntax = spawnSync(process.execPath, ["--input-type=module", "--check"], {
    input: nodeApp,
    encoding: "utf8",
  })
  assert.equal(syntax.status, 0, syntax.stderr)
  assert.equal(nodeRun, "node app.mjs")
  const dependencies = nodeInstall.split(" ").slice(2)
  for (const [, name] of nodeApp.matchAll(/from "([^"]+)"/g)) {
    const version = dependencies.find((entry) => entry.startsWith(`${name}@`))
    assert.match(version ?? "", /@\d+\.\d+\.\d+$/, name)
  }
})

test("GenAI Utils examples expose a trace ID without fabricating usage or embedding credentials", () => {
  assert.match(javaPom, /<artifactId>otel-util-genai<\/artifactId>/)
  assert.match(nodeInstall, /@loongsuite\/otel-util-genai@/)
  for (const example of [javaApp, nodeApp]) {
    assert.match(example, /Trace ID:/)
    assert.match(example, /offline-mock/)
    assert.match(example, /multiply/)
    assert.doesNotMatch(example, /inputTokens|outputTokens|totalTokens/i)
    assert.doesNotMatch(example, /Authorization|https?:\/\/|project-credential/)
  }
})
