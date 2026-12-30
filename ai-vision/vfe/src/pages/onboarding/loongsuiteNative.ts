export const javaPom = `<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>example</groupId><artifactId>genai</artifactId><version>1</version>
  <dependencies>
    <dependency><groupId>com.alibaba.loongsuite</groupId><artifactId>otel-util-genai</artifactId><version>0.3.0</version></dependency>
    <dependency><groupId>io.opentelemetry</groupId><artifactId>opentelemetry-sdk-extension-autoconfigure</artifactId><version>1.62.0</version></dependency>
    <dependency><groupId>io.opentelemetry</groupId><artifactId>opentelemetry-exporter-otlp</artifactId><version>1.62.0</version></dependency>
  </dependencies>
</project>`

export const javaApp = `import com.alibaba.loongsuite.otel.util.genai.GenAiTelemetryHandler;
import io.opentelemetry.sdk.autoconfigure.AutoConfiguredOpenTelemetrySdk;

public class App {
    public static void main(String[] args) {
        try (var sdk = AutoConfiguredOpenTelemetrySdk.initialize().getOpenTelemetrySdk()) {
            var handler = GenAiTelemetryHandler.create(sdk);
            handler.workflowRun("calculator", workflow -> {
                System.out.println("Trace ID: " + workflow.getSpan().getSpanContext().getTraceId());
                int[] factors;
                try (var model = handler.inference("mock", "offline-mock")) {
                    factors = new int[] {6, 7};
                }
                handler.toolRun("multiply", tool ->
                    System.out.println(Math.multiplyExact(factors[0], factors[1])));
            });
        }
    }
}`

export const nodeInstall =
  "npm install @loongsuite/otel-util-genai@0.1.1 @opentelemetry/api@1.9.0 @opentelemetry/context-async-hooks@2.10.0 @opentelemetry/sdk-trace@2.10.0 @opentelemetry/exporter-trace-otlp-proto@0.221.0"

export const nodeApp = `import { context, trace } from "@opentelemetry/api"
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks"
import { TracerProvider, BatchSpanProcessor } from "@opentelemetry/sdk-trace"
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto"
import {
  ExtendedTelemetryHandler, createInvokeAgentInvocation,
  createLLMInvocation, createExecuteToolInvocation,
} from "@loongsuite/otel-util-genai"

context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable())
const provider = new TracerProvider({
  spanProcessors: [new BatchSpanProcessor({ exporter: new OTLPTraceExporter() })],
})
trace.setGlobalTracerProvider(provider)
try {
  const handler = new ExtendedTelemetryHandler()
  const agent = createInvokeAgentInvocation("mock", { agentName: "calculator" })
  await handler.invokeAgent(agent, () => context.with(agent.contextToken, async () => {
    console.log("Trace ID:", agent.span.spanContext().traceId)
    let factors
    const model = createLLMInvocation({ provider: "mock", requestModel: "offline-mock" })
    await handler.llm(model, () => { factors = [6, 7] })
    await handler.executeTool(createExecuteToolInvocation("multiply"), () => {
      console.log(factors[0] * factors[1])
    })
  }))
} finally {
  await provider.shutdown()
}`

export const nodeRun = "node app.mjs"
