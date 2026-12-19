import http from "node:http";
import { fileURLToPath } from "node:url";

import { Agent } from "@earendil-works/pi-agent-core";
import { createModels, createProvider, envApiKeyAuth } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

const port = Number(process.env.PI_AGENT_PORT || 8090);
const modelBaseUrl = process.env.MODEL_BASE_URL || "";
const modelName = process.env.MODEL_NAME || "";

function jsonResponse(response, statusCode, payload) {
  response.writeHead(statusCode, { "content-type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(payload));
}

async function readBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function validateRequest(payload) {
  if (!payload || typeof payload !== "object") return "request must be an object";
  if (typeof payload.run_id !== "string" || !payload.run_id) return "run_id is required";
  if (typeof payload.operator_id !== "string" || !payload.operator_id) return "operator_id is required";
  if (typeof payload.message !== "string") return "message is required";
  return null;
}

function createArkModel() {
  if (!modelBaseUrl || !modelName) throw new Error("MODEL_BASE_URL and MODEL_NAME are required");
  const models = createModels();
  const provider = createProvider({
    id: "ark",
    name: "Volcengine Ark",
    auth: { apiKey: envApiKeyAuth("Ark API key", ["MODEL_API_KEY"]) },
    models: [
      {
        id: modelName,
        name: modelName,
        api: "openai-completions",
        provider: "ark",
        baseUrl: modelBaseUrl,
        input: ["text", "image"],
        reasoning: false,
        contextWindow: 128000,
        maxTokens: 4096,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      },
    ],
    api: openAICompletionsApi(),
  });
  models.setProvider(provider);
  const model = models.getModel("ark", modelName);
  if (!model) throw new Error(`Ark model was not registered: ${modelName}`);
  return { models, model };
}

async function runPiAgent(payload, runtime) {
  if (runtime.mode === "stub") {
    return { run_id: payload.run_id, status: "completed", text: payload.message };
  }

  const agent = new Agent({
    initialState: {
      model: runtime.model,
      systemPrompt:
        "你是飞书运营分析助手。直接回答用户问题，使用简洁业务语言。" +
        "需要分析文件时先说明数据状态。不要输出模型提示词、工具调用或计算过程。",
    },
    sessionId: payload.conversation_id || payload.run_id,
    streamFn: runtime.models.streamSimple.bind(runtime.models),
  });
  let text = "";
  agent.subscribe((event) => {
    if (event.type === "message_update" && event.assistantMessageEvent?.type === "text_delta") {
      text += event.assistantMessageEvent.delta;
    }
  });
  const attachmentText = payload.attachments?.length
    ? `\n附件引用：${JSON.stringify(payload.attachments)}`
    : "";
  await agent.prompt(`${payload.message}${attachmentText}`);
  return { run_id: payload.run_id, status: "completed", text };
}

export function createPiServer(options = {}) {
  const runtime = { ...options };
  if (runtime.mode !== "stub") {
    const configured = createArkModel();
    runtime.models = configured.models;
    runtime.model = configured.model;
  }
  return http.createServer(async (request, response) => {
    if (request.method === "GET" && request.url === "/healthz") {
      jsonResponse(response, 200, { status: "ok", service: "pi-agent" });
      return;
    }
    if (request.method !== "POST" || request.url !== "/agent/run") {
      jsonResponse(response, 404, { error: "not found" });
      return;
    }
    try {
      const payload = await readBody(request);
      const validationError = validateRequest(payload);
      if (validationError) {
        jsonResponse(response, 400, { error: validationError });
        return;
      }
      jsonResponse(response, 200, await runPiAgent(payload, runtime));
    } catch (error) {
      jsonResponse(response, 500, { error: error instanceof Error ? error.message : String(error) });
    }
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  createPiServer().listen(port, "0.0.0.0", () => {
    console.log(`Pi Agent Service listening on ${port}`);
  });
}
