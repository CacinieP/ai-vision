import type { Guide } from "./loongsuite.ts"

function goGuide(
  category: Guide["category"],
  id: string,
  name: string,
  dependency: string,
  example?: string
): Guide {
  return { language: "Go", category, id, name, dependency, example }
}

export const goGuides = [
  goGuide("framework", "eino", "Eino", "github.com/cloudwego/eino/compose@v0.7.13", `package main

import (
    "context"
    "fmt"

    "github.com/cloudwego/eino/compose"
)

func main() {
    chain := compose.NewChain[int, int]()
    chain.AppendLambda(compose.InvokableLambda(func(ctx context.Context, number int) (int, error) {
        return number * 2, nil
    }))
    run, err := chain.Compile(context.Background())
    if err != nil { panic(err) }
    result, err := run.Invoke(context.Background(), 2)
    if err != nil { panic(err) }
    fmt.Println(result)
}`),
  goGuide(
    "framework",
    "langchaingo",
    "LangChainGo",
    "github.com/tmc/langchaingo ≥ v0.1.13"
  ),
  goGuide(
    "framework",
    "trpc-agent-go",
    "tRPC-Agent-Go",
    "trpc.group/trpc-go/trpc-agent-go ≥ v0.1.0"
  ),
  goGuide("agentSdk", "adk-go", "Google ADK", "google.golang.org/adk ≥ v0.2.0"),
  goGuide(
    "modelSdk",
    "openai-go",
    "OpenAI Go v1",
    "github.com/openai/openai-go ≥ v1.5.0, < v2.0.0"
  ),
  goGuide(
    "modelSdk",
    "openai-go-v2",
    "OpenAI Go v2",
    "github.com/openai/openai-go/v2 ≥ v2.0.0, < v3.0.0"
  ),
  goGuide(
    "modelSdk",
    "openai-go-v3",
    "OpenAI Go v3",
    "github.com/openai/openai-go/v3 ≥ v3.0.0"
  ),
  goGuide(
    "modelSdk",
    "anthropic-go",
    "Anthropic Go",
    "github.com/anthropics/anthropic-sdk-go ≥ v1.25.0"
  ),
  goGuide(
    "modelSdk",
    "genai-go",
    "Google GenAI",
    "google.golang.org/genai ≥ v1.30.0"
  ),
  goGuide(
    "modelSdk",
    "deepseek-go",
    "DeepSeek Go",
    "github.com/cohesion-org/deepseek-go ≥ v1.3.0"
  ),
  goGuide(
    "modelSdk",
    "ollama-go",
    "Ollama Go",
    "github.com/ollama/ollama ≥ v0.3.14"
  ),
  goGuide(
    "modelSdk",
    "meguminn-go-openai",
    "go-openai (meguminnnnnnnnn)",
    "github.com/meguminnnnnnnnn/go-openai ≥ v0.0.0-20250821095446-07791bea23a0"
  ),
  goGuide(
    "tools",
    "mcp-go",
    "MCP Go SDK",
    "github.com/modelcontextprotocol/go-sdk ≥ v0.7.0"
  ),
  goGuide(
    "tools",
    "mark3labs-mcp-go",
    "mcp-go (mark3labs)",
    "github.com/mark3labs/mcp-go [v0.20.0, v0.20.2) ∪ [v0.21.0, ∞)"
  ),
]
