# React + TypeScript + Vite + shadcn/ui

This is a template for a new Vite project with React, TypeScript, and shadcn/ui.

## Adding components

To add components to your app, run the following command:

```bash
npx shadcn@latest add button
```

This will place the ui components in the `src/components` directory.

## Using components

To use the components in your app, import them as follows:

```tsx
import { Button } from "@/components/ui/button"
```

## Trace assistant

The [Trace assistant design](../docs/traces/assistant.md) describes local AVA
analysis, Space model questions, privacy controls and evidence navigation for
SigNoz and Langfuse traces and sessions. Run `pnpm test:trace-evidence` for the adapters and
analysis engine. The browser suites in `tests/e2e/traceAssistant*.spec.ts` use
the AVA browser engine with fixture API responses.

## LoongSuite onboarding coverage

The [guide catalog](src/pages/onboarding/loongsuite.ts) describes open-source
integration paths, not a list of verified production combinations. A project
uses `loongsuite` for its product and runtime. Its saved framework is a setup
preference, not a data filter. Application plugins and Pilot are separate.

Guides default to `not_verified` (Preview). `requires_adapter` and
`alternative_path` entries link out rather than generating setup commands.
Only add a `verified` record to `buildSupportMatrix` after the RFC acceptance
checks. Key it by guide ID and include the exact LoongSuite `version`, guide
`dependency` (library name for manual guides) and `evidence` report reference.
The report must identify the runtime, exporter, application and AI Vision
revisions tested. A changed dependency or release invalidates the recommendation.
Example-only guides cannot qualify for market recommendations.

| Upstream baseline | Local evidence | Limitations |
| --- | --- | --- |
| [Python 0.10.0](https://github.com/alibaba/loongsuite-python/releases/tag/v0.10.0) | LangChain 1.7.0, LangGraph 1.3.6, Deep Agents 0.6.12 and Google ADK 2.17.1 ran with a local model. ADK uses its own tracing; Deep Agents registers its own hooks. | A real model and tool run through a local Django test project is not a stored trace check. Do not install both OpenAI Agents plugin variants. |
| Python SDKs and tools | Local or simulated exports for OpenAI Agents, Claude Agent SDK, AgentScope, Agno, LlamaIndex, OpenAI, Anthropic, MCP, A2A, Mem0 and Vertex AI. | MCP auto-instrumentation requires 1.3.0–1.25.0. MCP + RAG uses manual spans. Vertex AI needs a `GenerateContentRequest` object. Other catalog entries with commands alone are unverified. |
| [Go 1.25 + otel v1.15.0](https://github.com/alibaba/loongsuite-go/tree/v1.15.0/tool/data/rules) | Compiled Eino v0.7.13 workflow and a `sashabaranov/go-openai` v1.41.2 model-call example. [Module versions](src/pages/onboarding/loongsuiteGo.ts) identify separate upstream rules. | The latter exports messages despite disabled content capture. The guide calls the real SDK; its local fixtures are test-only. Check actual payloads and filter locally before using real data. A compiler rule alone does not establish privacy or model coverage. |
| [Java GenAI Utils 0.3.0](https://github.com/alibaba/loongsuite-java/tree/v0.3.0) and [Node GenAI Utils 0.1.1](https://www.npmjs.com/package/@loongsuite/otel-util-genai/v/0.1.1) | [Manual examples](src/pages/onboarding/loongsuiteNative.ts) export a root, a mock model and a multiplication tool. | Not automatic Spring AI or LangChain.js instrumentation. No model usage is invented. |

Do not recommend an integration based on discovery or fixtures alone. Check
the selected and control projects, stored model and tool hierarchy, errors,
cancelled streams, privacy and usage across detail, list and dashboard before
adding a verified version. `pnpm test:onboarding` exercises the command
generators and interactions. After `pnpm build`, run
`pnpm exec playwright test tests/e2e/loongsuiteOnboarding.spec.ts` for the
independent project editor using local API fixtures.

## Trace Labs regression tests

Run from `ai-vision/vfe` with the Node version in `../.nvmrc` and the locked
dependencies (`pnpm install --frozen-lockfile`):

```bash
pnpm test:decision
pnpm test:mcp
pnpm exec playwright install chromium
pnpm test:e2e
```

The functional suites cover Choice / Score / Noul interpretation, native and
inferred decision evidence, reported token totals, Gantt timestamps, MCP secret
masking, space isolation, administrator permissions and asynchronous sync state.
They are also included in `pnpm test`.

`tests/fixtures/kev-4b-live-2026-10-16.json` preserves sanitized responses from
four actual SiliconFlow `kev-4b` requests: Choice / Score / Noul, routing, and
two authorization judgments. Regression tests retain all six answers and the
reported 490 input / 274 output tokens. These tests replay captured evidence;
they do not call the provider. Raw Noul probabilities are shown without claiming
that a tool was authorized or executed.

Decision reconstruction preserves producer evidence: Noul is a raw probability,
not confidence or approval; a later tool call does not establish human approval.
Inline SDK / HTTP requests and explicit native / observation payloads are
supported. A file-only command without linked source evidence is left as a
regular tool span rather than inferred from unrelated conversation code.

The Chromium suite starts a fresh Vite server on `127.0.0.1:41965`. It exercises
the real router, providers and components with deterministic API fixtures:
signed traces, public trace/session shares, summary-to-span navigation, filters,
MCP import, failed-sync recovery and the default trace time window. Unexpected API requests fail the tests;
public routes must not request private configuration. No account, model key or
running backend is needed. If a local HTTP proxy is configured, include
`127.0.0.1,localhost` in both `NO_PROXY` and `no_proxy`.

Failures retain screenshots and Playwright traces in ignored `test-results/`.
The Linux frontend workflow runs this suite and uploads failure evidence.
Browser API fixtures do not prove live ingestion or external model behavior.
Backend `apps.core.tests.test_labs_mcp` separately exercises real local stdio,
HTTP and SSE transports; live third-party MCP and production SigNoz acceptance
remain separate checks.
