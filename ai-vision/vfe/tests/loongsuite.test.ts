import assert from "node:assert/strict"
import test from "node:test"
import { buildSupportMatrix, environment, guides, install, onboardingGuides, supportMatrix } from "../src/pages/onboarding/loongsuite.ts"

test("recommendations require matching versions and acceptance evidence", () => {
  const record = { version: "0.10.0", dependency: "langchain==1.7.0", evidence: "fixture-report" }
  const status = (data: typeof record) => buildSupportMatrix({ langchain: data }).find(item => item.id === "langchain")?.status
  assert.equal(status(record), "verified")
  assert.equal(status({ ...record, version: "0.9.0" }), "not_verified")
  assert.equal(status({ ...record, dependency: "langchain==1.6.0" }), "not_verified")
  assert.equal(status({ ...record, evidence: " " }), "not_verified")
  assert.equal(buildSupportMatrix({ "go-openai": {
    version: "1.15.0", dependency: "github.com/sashabaranov/go-openai@v1.41.2", evidence: "example-only",
  } }).find(item => item.id === "go-openai")?.status, "not_verified")
})

test("upstream alternatives link out instead of exposing setup commands", () => {
  for (const [id, status] of [["deerflow", "alternative_path"], ["weaviate", "requires_adapter"]]) {
    const entry = supportMatrix.find(item => item.id === id)
    assert.equal(entry?.status, status)
    assert.match(entry!.url, /^https:\/\//)
    assert.ok(!onboardingGuides.some(item => item.id === id))
    assert.equal(install(guides.find(item => item.id === id)!), null)
  }
})

test("LangChain agents install both instrumentations exactly once", () => {
  for (const id of ["langchain", "local-agents", "langgraph", "deepagents"]) {
    const guide = guides.find(item => item.id === id)
    assert.ok(guide)
    for (const complete of [false, true]) {
      const command = install(guide, complete)
      assert.ok(command)
      for (const plugin of ["langchain", "langgraph"]) {
        const dependency = `loongsuite-instrumentation-${plugin}${complete ? "[instruments]" : ""}==0.10.0`
        assert.equal(command.split(dependency).length, 2, `${id}: ${dependency}`)
      }
    }
  }
})

test("OTLP headers select only the requested project and use HTTP protobuf", () => {
  const first = environment("https://example.org", "one", "test-only")
  const second = environment("https://example.org", "two", "other")
  const firstAuth = encodeURIComponent(btoa("one:test-only"))
  assert.ok(first.includes(`Authorization=Basic%20${firstAuth}`))
  assert.ok(!second.includes(firstAuth))
  assert.ok(!environment("https://example.org", "two", null).includes(firstAuth))
  assert.ok(first.includes("https://example.org/api/public/otel/v1/traces"))
  assert.ok(first.includes("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf"))
  assert.ok(first.includes("OTEL_METRICS_EXPORTER=none"))
  assert.ok(first.includes("CAPTURE_MESSAGE_CONTENT=false"))
  assert.ok(first.includes("OTEL_INSTRUMENTATION_MCP_CAPTURE_INPUT=false"))
  assert.ok(first.includes("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false"))
  assert.ok(first.includes("ADK_CAPTURE_MCP_HTTP_BODIES=false"))
  const node = environment("https://example.org", "one", "test-only", "TypeScript")
  assert.match(node, /CAPTURE_MESSAGE_CONTENT=NO_CONTENT/)
  assert.doesNotMatch(node, /MCP_CAPTURE_INPUT/)
})

test("Go uses compile-time instrumentation, not Python, and unpublished packages are not suggested", () => {
  const commands = Object.fromEntries(guides.map(guide => [guide.id, install(guide)]))
  assert.match(commands.eino!, /^otel go build/)
  assert.equal(commands["go-openai"], null)
  assert.match(commands.deepagents!, /loongsuite-instrumentation-langgraph/)
})

test("release-only Python integrations install only their verified wheel, not the whole archive", () => {
  for (const [id, wheel] of Object.entries({
    a2a: "a2a",
    mem0: "mem0",
    vertexai: "vertexai",
    agno: "agno",
    "llama-index": "llama_index",
    mcp: "mcp",
    openai: "openai_v2",
    "openai-agents": "openai_agents",
  })) {
    const command = install(guides.find(item => item.id === id)!)!
    assert.match(command, /hashlib.sha256\(data\).hexdigest\(\) != "[0-9a-f]{64}"/)
    assert.deepEqual(command.match(/loongsuite_instrumentation_\w+-[\w.-]+\.whl/g), [
      `loongsuite_instrumentation_${wheel}-0.10.0-py3-none-any.whl`,
    ])
    assert.doesNotMatch(command, /extractall|subdirectory=|loongsuite-bootstrap/)
    if (id === "openai") assert.ok(command.includes("wrapt==1.17.3"))
    if (id === "mem0") assert.ok(command.includes("MEM0_TELEMETRY=false"))
  }
})

test("automatic MCP uses the supported SDK while manual MCP + RAG avoids duplicate spans", () => {
  const mcp = guides.find(item => item.id === "mcp")!
  const manual = guides.find(item => item.id === "mcp-workflow")!
  assert.match(install(mcp, true)!, /mcp==1\.25\.0/)
  assert.doesNotMatch(install(mcp)!, /mcp==/)
  assert.doesNotMatch(install(manual, true)!, /loongsuite[_-]instrumentation[_-]mcp/)
})

test("ADK uses native tracing without registering a second model span", () => {
  const adk = guides.find(guide => guide.id === "google-adk")!
  assert.match(adk.example!, /generate_content_async/)
  assert.doesNotMatch(adk.example!, /before_model_callback/)
  for (const complete of [true, false]) {
    const command = install(adk, complete)!
    assert.doesNotMatch(command, /loongsuite-instrumentation-google-adk/)
    assert.match(command, /&& OTEL_PYTHON_DISABLED_INSTRUMENTATIONS=.*google-adk" loongsuite-instrument/)
  }
  assert.ok(guides.every(guide => guide === adk || !install(guide)?.includes('google-adk" loongsuite-instrument')))
})

test("Deep Agents registers its own LangChain and LangGraph hooks once", () => {
  const deep = guides.find(guide => guide.id === "deepagents")!
  assert.match(install(deep, true)!, /OTEL_PYTHON_DISABLED_INSTRUMENTATIONS=.*langchain,langgraph" loongsuite-instrument/)
  for (const guide of guides.filter(guide => ["langchain", "langgraph"].includes(guide.id))) {
    assert.doesNotMatch(install(guide)!, /OTEL_PYTHON_DISABLED_INSTRUMENTATIONS/)
  }
})

test("custom Agents models attach measured usage to one generation", () => {
  const example = guides.find(guide => guide.id === "openai-agents")!.example!
  assert.equal(example.match(/with generation_span\(/g)?.length, 1)
  assert.match(example, /span.span_data.usage = dict\(input_tokens=inputs, output_tokens=outputs\)/)
})

test("only standalone examples initialize modules or pin SDK versions", () => {
  for (const guide of guides) {
    const existing = install(guide)
    if (guide.example) {
      const command = install(guide, true)
      assert.ok(command)
      assert.ok(command.includes(guide.dependency))
    }
    else assert.equal(install(guide, true), null)
    if (guide.mode === "unavailable" || guide.mode === "exampleOnly") assert.equal(existing, null)
    else assert.ok(existing)
    assert.doesNotMatch(existing ?? "", /go mod init|go get |\[instruments\]/)
  }
})

test("each language uses its own runtime and model SDKs remain separate", () => {
  assert.equal(new Set(guides.map(item => item.id)).size, guides.length)
  const runtime = {Python: /loongsuite-instrument python/, Go: /^otel go build/}
  for (const guide of guides) {
    const command = install(guide)
    if (command) assert.match(command, runtime[guide.language])
  }
  assert.equal(guides.find(item => item.id === "openai")?.category, "modelSdk")
  assert.equal(guides.find(item => item.id === "openai-agents")?.category, "agentSdk")
})

test("LoongSuite Java receives literal Basic headers while other exporters decode them", () => {
  const basic = `Basic ${btoa("fixture:local-only")}`
  for (const language of ["Python", "Go", "Java", "TypeScript"] as const) {
    const config = environment("https://example.org", "fixture", "local-only", language)
    const expected = language === "Java" ? basic : encodeURIComponent(basic)
    assert.ok(config.includes(`Authorization=${expected}'`))
  }
})

test("AgentScope example pins compatible MCP without modifying existing SDK versions", () => {
  const scope = guides.find(item => item.id === "agentscope")!
  assert.match(install(scope, true)!, /mcp==1\.30\.0 greenlet==3\.5\.6 tqdm==4\.70\.2/)
  assert.doesNotMatch(install(scope)!, /mcp==|agentscope==1\./)
})
