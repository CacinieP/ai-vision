import { localAgents } from "./localAgents.ts"
import { goGuides } from "./loongsuiteGo.ts"

const example = `from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.tools import tool

@tool(description="Double an integer")
def double(number: int) -> int:
    return number * 2

model = FakeListChatModel(responses=["2"])
`

export type Guide = {
  id: string
  name: string
  language: "Python" | "Go"
  category: "framework" | "agentSdk" | "modelSdk" | "tools" | "data"
  dependency: string
  example?: string
  mode?: "unavailable" | "exampleOnly"
}

const examples = [
  { id: "langchain", name: "LangChain", dependency: "langchain==1.7.0", example: example + `chain = model | (lambda message: {"number": int(message.content)}) | double
print(chain.invoke("Pick a number"))` },
  { id: "langgraph", name: "LangGraph", dependency: "langgraph==1.3.6", example: example + `from langgraph.graph import END, START, StateGraph
from typing import TypedDict

class State(TypedDict):
    number: int

graph = StateGraph(State)
graph.add_node("choose", lambda state: {"number": int(model.invoke("Choose").content)})
graph.add_node("apply_tool", lambda state: {"number": double.invoke(state)})
graph.add_edge(START, "choose")
graph.add_edge("choose", "apply_tool")
graph.add_edge("apply_tool", END)
print(graph.compile().invoke({"number": 1}))` },
  { id: "deepagents", name: "Deep Agents", dependency: "deepagents==0.6.12", example: `from deepagents import create_deep_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

class Demo(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

model = Demo(responses=[AIMessage(content="done")])
agent = create_deep_agent(model=model)
result = agent.invoke({"messages": [("user", "hello")]})
print(result["messages"][-1].content)` },
  { id: "eino", name: "Eino", dependency: "github.com/cloudwego/eino/compose@v0.7.13", example: `package main

import (
    "context"
    "fmt"
    "time"

    "github.com/cloudwego/eino/compose"
)

func main() {
    ctx := context.Background()
    chain := compose.NewChain[int, int]()
    chain.AppendLambda(compose.InvokableLambda(func(ctx context.Context, number int) (int, error) {
        return number * 2, nil
    }))
    run, err := chain.Compile(ctx)
    if err != nil { panic(err) }
    result, err := run.Invoke(ctx, 2)
    if err != nil { panic(err) }
    fmt.Println(result)
    time.Sleep(6 * time.Second)
}` },
  { id: "openai-agents", name: "OpenAI Agents SDK", dependency: "openai-agents==0.28.0", example: `from agents import trace, agent_span, function_span, generation_span

def generate(model, infer):
    with generation_span(model=model) as span:
        answer, inputs, outputs = infer()
        span.span_data.usage = dict(input_tokens=inputs, output_tokens=outputs)
        return answer

with trace("local"):
    with agent_span(name="demo"):
        number = generate("demo", lambda: (2, 3, 1))
        with function_span(name="double"):
            print(number * 2)` },
  { id: "claude-agent-sdk", name: "Claude Agent SDK", dependency: "claude-agent-sdk==0.1.7", example: `import asyncio
from claude_agent_sdk import query

class LocalTransport:
    async def connect(self): pass
    async def close(self): pass
    async def end_input(self): pass
    async def read_messages(self):
        yield dict(type="assistant", message=dict(model="demo", content=[dict(type="text", text="done")]))
        yield dict(type="result", subtype="success", is_error=False, duration_ms=1,
                   duration_api_ms=1, num_turns=1, session_id="sample", result="done",
                   usage=dict(input_tokens=2, output_tokens=1))

async def run():
    async for message in query(prompt="hello", transport=LocalTransport()):
        print(type(message).__name__)

asyncio.run(run())` },
  { id: "google-adk", name: "Google ADK", dependency: "google-adk==2.17.1", example: `import asyncio
from google.adk.agents import Agent
from google.adk.runners import InMemoryRunner
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

class LocalModel(BaseLlm):
    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="done")]))

async def run():
    runner = InMemoryRunner(agent=Agent(name="example", model=LocalModel(model="offline-mock")))
    try:
        await runner.run_debug("hello")
    finally:
        await runner.close()

asyncio.run(run())` },
]

const goOpenAI = `package main

import (
    "context"
    "fmt"
    "net/http"
    "net/http/httptest"
    "time"

    "github.com/sashabaranov/go-openai"
)

func main() {
    server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
        if request.URL.Path != "/v1/chat/completions" {
            http.NotFound(writer, request)
            return
        }
        writer.Header().Set("Content-Type", "application/json")
        fmt.Fprint(writer, \`{"model":"local-fixture","choices":[{"message":{"role":"assistant","content":"42"},"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":1,"total_tokens":6}}\`)
    }))
    defer server.Close()
    config := openai.DefaultConfig("local-only")
    config.BaseURL = server.URL + "/v1"
    client := openai.NewClientWithConfig(config)
    ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
    defer cancel()
    result, err := client.CreateChatCompletion(ctx, openai.ChatCompletionRequest{
        Model: "local-fixture",
        Messages: []openai.ChatCompletionMessage{{Role: "user", Content: "6 * 7"}},
    })
    if err != nil { panic(err) }
    fmt.Println(result.Choices[0].Message.Content)
    time.Sleep(6 * time.Second)
}`

function group(language: Guide["language"], category: Guide["category"], entries: [string, string, string, Guide["mode"]?][]): Guide[] {
  return entries.map(([id, name, dependency, mode]) => ({ id, name, dependency, language, category, mode }))
}

const mcpWorkflow = `import asyncio
import sys
from collections import Counter
from contextlib import contextmanager
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from opentelemetry import trace

tracer = trace.get_tracer("knowledge-workflow")
server = FastMCP("catalog")
documents = ["blue price 13", "red price 42", "green size 7"]

@server.tool()
def lookup(index: int) -> str:
    return documents[index]

@contextmanager
def step(operation, name, kind, **metadata):
    with tracer.start_as_current_span(
        operation + " " + name,
        attributes={"gen_ai.operation.name": operation, "gen_ai.span.kind": kind, **metadata},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except Exception:
            span.set_status(trace.StatusCode.ERROR)
            raise

def research(query):
    with step("invoke_agent", "research", "AGENT", **{"gen_ai.agent.name": "research"}):
        with step("retrieval", "catalog", "RETRIEVER") as search:
            with step("embeddings", "bag-of-words", "EMBEDDING"):
                vectors = [Counter(text.split()) for text in documents]
                target = Counter(query.split())
            matches = [index for index, vector in enumerate(vectors) if vector & target]
            search.set_attribute("app.matches", len(matches))
        with step("rerank", "overlap", "RERANKER"):
            return max(matches, key=lambda index: sum((vectors[index] & target).values()))

async def answer(client, index, generate):
    with step("invoke_agent", "answer", "AGENT", **{"gen_ai.agent.name": "answer"}):
        with step("execute_tool", "lookup", "MCP", **{
            "gen_ai.tool.name": "lookup", "mcp.server.name": "catalog"
        }):
            result = await client.call_tool("lookup", {"index": index})
            if result.isError:
                raise RuntimeError("lookup failed")
        with step("skill", "extract-price", "SKILL", **{"gen_ai.skill.name": "extract-price"}):
            return generate(result.content[0].text.split()[-1])

async def run(generate=str, fail=False):
    async with create_connected_server_and_client_session(server) as client:
        with step("workflow", "catalog", "WORKFLOW"):
            with step("memory", "write", "CHAIN"):
                memory = {"color": "red"}
            with step("memory", "read", "CHAIN"):
                query = memory["color"] + " price"
            index = research(query)
            return await answer(client, len(documents) if fail else index, generate)

if __name__ == "__main__":
    print(asyncio.run(run(fail="--fail" in sys.argv)))`

export const guides: Guide[] = [
  ...examples.map((entry): Guide => ({
    ...entry,
    language: entry.id === "eino" ? "Go" : "Python",
    category: ["openai-agents", "claude-agent-sdk", "google-adk"].includes(entry.id) ? "agentSdk" : "framework",
  })),
  {
    id: "mcp",
    name: "MCP",
    language: "Python",
    category: "tools",
    dependency: "mcp==1.25.0",
    example: `import asyncio
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

server = FastMCP("catalog")

@server.tool()
def lookup(query: str) -> str:
    return "42" if query == "price" else "unknown"

async def run():
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("lookup", {"query": "price"})
        print(result.content[0].text)

asyncio.run(run())`,
  },
  { id: "mcp-workflow", name: "MCP + RAG", language: "Python", category: "tools", dependency: "mcp==1.30.0", example: mcpWorkflow },
  { id: "local-agents", name: "LangChain + RAG", language: "Python", category: "framework", dependency: "langchain==1.7.0", example: localAgents },
  {
    id: "agentscope",
    name: "AgentScope",
    language: "Python",
    category: "framework",
    dependency: "agentscope==1.0.21",
    example: `import asyncio
from agentscope.agent import ReActAgent
from agentscope.message import Msg, TextBlock
from agentscope.model import ChatModelBase, ChatResponse
from agentscope.formatter import OpenAIChatFormatter

class Local(ChatModelBase):
    async def __call__(self, messages, **kwargs):
        return ChatResponse(content=[TextBlock(type="text", text="done")])

agent = ReActAgent(name="demo", sys_prompt="Answer briefly",
                   model=Local("demo", stream=False), formatter=OpenAIChatFormatter())
asyncio.run(agent(Msg("user", "hello", "user")))`,
  },
  ...group("Python", "framework", [
    ["crewai", "CrewAI", "crewai >=0.80"],
    ["autogen", "AutoGen", "autogen-agentchat >=0.7,<0.8"],
    ["microsoft-agent-framework", "Microsoft Agent Framework", "agent-framework-core >=1.0"],
    ["qwen-agent", "Qwen-Agent", "qwen-agent >=0.0.20"],
    ["agno", "Agno", "agno >=2,<3"],
    ["llama-index", "LlamaIndex", "llama-index-core >=0.11.0"],
    ["agentuniverse", "agentUniverse", "agentuniverse==0.1.0a2 · Python >=3.10,<3.13", "unavailable"],
    ["deerflow", "DeerFlow", "bytedance/deer-flow (source) >=2,<3 · Python >=3.12", "unavailable"],
  ]),
  ...group("Python", "agentSdk", [["strands", "Strands Agents", "strands-agents >=1.50.2,<2"]]),
  ...group("Python", "modelSdk", [
    ["google-genai", "Google GenAI", "google-genai >=1.32,<3"],
    ["dashscope", "DashScope", "dashscope >=1.0"],
    ["litellm", "LiteLLM", "litellm >=1.0"],
    ["openai", "OpenAI", "openai >=1.26.0"],
    ["anthropic", "Anthropic", "anthropic >=0.16.0"],
    ["vertexai", "Vertex AI", "google-cloud-aiplatform==2.13.0"],
  ]),
  ...group("Python", "tools", [["a2a", "A2A", "a2a-sdk==1.4.1"]]),
  ...group("Python", "data", [
    ["mem0", "Mem0", "mem0ai==1.0.11"],
    ["weaviate", "Weaviate", "weaviate-client >=3,<5", "unavailable"],
  ]),
  ...goGuides,
  { id: "go-openai", name: "go-openai", language: "Go", category: "modelSdk", dependency: "github.com/sashabaranov/go-openai@v1.41.2", example: goOpenAI, mode: "exampleOnly" },
]

const pythonRelease = "0.10.0"
const upstream = {
  Python: { version: pythonRelease, url: `https://github.com/alibaba/loongsuite-python/releases/tag/v${pythonRelease}` },
  Go: { version: "1.15.0", url: "https://github.com/alibaba/loongsuite-go/releases/tag/v1.15.0" },
  Java: { version: "0.3.0", url: "https://github.com/alibaba/loongsuite-java/tree/v0.3.0" },
  TypeScript: { version: "0.1.1", url: "https://www.npmjs.com/package/@loongsuite/otel-util-genai/v/0.1.1" },
}

type Verification = {
  version: string
  dependency: string
  evidence: string
}

const candidates = [
  ...guides,
  { id: "java", language: "Java", category: "manual", name: "LoongSuite Java · otel-util-genai" } as const,
  { id: "nodejs", language: "TypeScript", category: "manual", name: "@loongsuite/otel-util-genai" } as const,
]

export function buildSupportMatrix(verified: Record<string, Verification>) {
  return candidates.map((guide) => {
    const { version, url } = upstream[guide.language]
    const dependency = "dependency" in guide ? guide.dependency : guide.name
    const record = verified[guide.id]
    if (guide.id === "deerflow") {
      return { ...guide, version, url: "https://github.com/bytedance/deer-flow", status: "alternative_path" as const }
    }
    if (guide.id === "weaviate") {
      return { ...guide, version, url, status: "requires_adapter" as const }
    }
    if (
      !("mode" in guide && guide.mode) &&
      record?.version === version &&
      record.dependency === dependency &&
      record.evidence.trim()
    ) {
      return { ...guide, version, url, status: "verified" as const, evidence: record.evidence }
    }
    return { ...guide, version, url, status: "not_verified" as const }
  })
}

export const supportMatrix = buildSupportMatrix({})

export const onboardingGuides = supportMatrix
  .filter((guide) => guide.status !== "alternative_path" && guide.status !== "requires_adapter" && !("mode" in guide && guide.mode === "unavailable"))
  .sort((left, right) => Number(right.status === "verified") - Number(left.status === "verified"))

export function environment(origin: string, uuid: string, key: string | null, language: Guide["language"] | "Java" | "TypeScript" = "Python") {
  const basic = key ? `Basic ${btoa(`${uuid}:${key}`)}` : "Basic <project-credential>"
  const auth = language === "Java" ? basic : encodeURIComponent(basic)
  return [
    "export OTEL_TRACES_EXPORTER=otlp",
    "export OTEL_METRICS_EXPORTER=none",
    "export OTEL_LOGS_EXPORTER=none",
    `export OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=${language === "TypeScript" ? "NO_CONTENT" : "false"}`,
    ...(language === "Python" ? [
      "export OTEL_INSTRUMENTATION_MCP_CAPTURE_INPUT=false",
      "export ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false",
      "export ADK_CAPTURE_MCP_HTTP_BODIES=false",
    ] : []),
    "export OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf",
    `export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT='${origin}/api/public/otel/v1/traces'`,
    `export OTEL_EXPORTER_OTLP_TRACES_HEADERS='Authorization=${auth}'`,
  ].join("\n")
}

export function install(guide: Guide, complete = false) {
  const commands = setupCommands(guide, complete)
  return commands && [commands.install, commands.run].filter(Boolean).join(" && ")
}

const releasePlugins: Record<string, string> = {
  a2a: "a2a",
  mem0: "mem0",
  vertexai: "vertexai",
  agno: "agno",
  "llama-index": "llama-index",
  mcp: "mcp",
  openai: "openai-v2",
  "openai-agents": "openai-agents",
}

function installReleasePlugin(plugin: string, requirements: string[]) {
  const wheel = `loongsuite_instrumentation_${plugin.replaceAll("-", "_")}-${pythonRelease}-py3-none-any.whl`
  return `python -c '
import hashlib, io, pathlib, subprocess, sys, tarfile, tempfile, urllib.request

url = "https://api.github.com/repos/alibaba/loongsuite-python/releases/assets/931989205"
request = urllib.request.Request(url, headers={"Accept": "application/octet-stream"})
with urllib.request.urlopen(request, timeout=60) as response:
    data = response.read()
if hashlib.sha256(data).hexdigest() != "a4d6a9bb0d80fb3caf56fda2ef5568bf1de1ccf4d0ecb7e0c01be37fb99376f0":
    raise SystemExit("LoongSuite release checksum mismatch")
with tempfile.TemporaryDirectory() as directory, tarfile.open(fileobj=io.BytesIO(data)) as archive:
    wheel = pathlib.Path(directory) / "${wheel}"
    wheel.write_bytes(archive.extractfile(wheel.name).read())
    subprocess.check_call([sys.executable, "-m", "pip", "install", str(wheel), *${JSON.stringify(requirements)}])
'`
}

export function setupCommands(guide: Guide, complete = false) {
  if (guide.mode === "unavailable") return null
  if (guide.mode === "exampleOnly" && !complete) return null
  if (complete && !guide.example) return null
  if (guide.language === "Go") {
    const build = "otel go build -o ./instrumented-app . && ./instrumented-app"
    return { install: complete ? `go mod init example.org/tracecheck && go get ${guide.dependency}` : null, run: build }
  }
  const plugins = ["mcp-workflow", "google-adk"].includes(guide.id) ? [] : [guide.id === "local-agents" ? "langchain" : guide.id]
  if (["deepagents", "langgraph"].includes(guide.id)) plugins.push("langchain")
  if (["deepagents", "langchain", "local-agents"].includes(guide.id)) plugins.push("langgraph")
  const packages = [
    ...(complete ? [guide.dependency] : []),
    `loongsuite-distro==${pythonRelease}`,
    "opentelemetry-exporter-otlp-proto-http==1.45.2",
  ]
  const releasePlugin = releasePlugins[guide.id]
  if (releasePlugin) {
    if (guide.id === "openai") packages.push("wrapt==1.17.3")
    return {
      install: installReleasePlugin(releasePlugin, packages),
      run: guide.id === "mem0" ? "MEM0_TELEMETRY=false loongsuite-instrument python app.py" : "loongsuite-instrument python app.py",
    }
  }
  packages.push(...plugins.map((name) => `'loongsuite-instrumentation-${name}${complete ? "[instruments]" : ""}==${pythonRelease}'`))
  if (guide.id === "local-agents" && complete) packages.push("torch==2.8.0", "transformers==4.56.2")
  if (guide.id === "agentscope" && complete) {
    packages.push("mcp==1.30.0", "greenlet==3.5.6", "tqdm==4.70.2")
  }
  const disabled = guide.id === "google-adk" ? "google-adk" : guide.id === "deepagents" ? "langchain,langgraph" : null
  const runtime = disabled
    ? `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS="\${OTEL_PYTHON_DISABLED_INSTRUMENTATIONS:+$OTEL_PYTHON_DISABLED_INSTRUMENTATIONS,}${disabled}" loongsuite-instrument python app.py`
    : "loongsuite-instrument python app.py"
  return {
    install: `python -m pip install ${packages.join(" ")}`,
    run: runtime,
  }
}
