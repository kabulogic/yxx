import http from "node:http";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { Agent } from "@earendil-works/pi-agent-core";
import { createModels, createProvider, envApiKeyAuth } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

import { createSessionStore } from "./session_store.mjs";

const port = Number(process.env.PI_AGENT_PORT || 8090);
const modelBaseUrl = process.env.MODEL_BASE_URL || "";
const modelName = process.env.MODEL_NAME || "";
const maxBodyBytes = 12 * 1024 * 1024;
const businessSkills = [
  "performance-trend", "return-gift-potential-fans", "session-traffic-trend",
];

class ArkRateLimitError extends Error {}
class ArkUsageLimitError extends Error {}

function jsonResponse(response, statusCode, payload) {
  response.writeHead(statusCode, { "content-type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(payload));
}

async function readBody(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > maxBodyBytes) throw new Error("Request too large");
    chunks.push(chunk);
  }
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function validateRequest(payload) {
  if (!payload || typeof payload !== "object") return "request must be an object";
  if (typeof payload.run_id !== "string" || !payload.run_id) return "run_id is required";
  if (typeof payload.operator_id !== "string" || !payload.operator_id) return "operator_id is required";
  if (typeof payload.message !== "string") return "message is required";
  const input = payload.attachment_input;
  const chat = payload.chat_query_context;
  if (input !== undefined && (
    !input || !Array.isArray(input.tables) || (
      input.image ? typeof input.image !== "string" ||
        !["image/png", "image/jpeg", "image/webp"].includes(input.mime_type)
        : !input.tables.length
    )
  )) return "invalid attachment input";
  const business = payload.business_analysis;
  if (business !== undefined && (
    input || !business || !businessSkills.includes(business.skill) ||
    !Array.isArray(business.actions) || !business.metrics
  )) return "invalid business analysis";
  if (chat !== undefined && (
    input || business || !chat || typeof chat.today !== "string" ||
    (chat.team !== null && typeof chat.team !== "string")
  )) return "invalid chat query context";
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

function chatFingerprint(chat) {
  return JSON.stringify({
    team: chat?.team ?? null,
    accessible_teams: chat?.accessible_teams ?? [],
    permission_signature: chat?.permission_signature ?? null,
  });
}

function cleanUserMessage(text) {
  return {
    role: "user",
    content: [{ type: "text", text }],
    timestamp: Date.now(),
  };
}

async function runPiAgent(payload, runtime) {
  if (runtime.mode === "stub") {
    return { run_id: payload.run_id, status: "completed", text: payload.message };
  }

  const input = payload.attachment_input;
  const business = payload.business_analysis;
  const chat = payload.chat_query_context;
  const chatPrompt = chat && [
    "你是飞书运营助手。只返回一个 JSON 对象，不要添加 Markdown。",
    "用户查询真实历史或已归档的运营数据时，输出 {\"data_query\": {...}}，由后端读取数据并回复。绝不自行编造数据。",
    "data_query 字段为 dataset、start、end、view、anchor、sort，省略可选字段时后端使用默认值。",
    "dataset 必填。旧版归档数据：performance 为业绩音浪，sessions 为场次列表进房或曝光数据，traffic 为单场流量截图，first_gift 为首次送礼截图，engagement 为点赞打赏截图。新版运营数据：daily_sessions 单日场次列表，traffic_detail 单场流量明细，fans 粉丝明细，anchor_performance 主播每日业绩，performance_summary 团每日业绩汇总，support 扶持周期，reviews 45/60 天研判，anchors 主播与团队关联，team_profile 团队档案；funnel 可直接执行单日场次流量漏斗诊断，fan_retention 可直接执行单场粉丝留存复盘。",
    "可选字段：team 填团队名或别名，\"all\" 表示权限范围内所有团队，省略时优先当前团队，没有当前团队时查权限范围内全部团队；session_id 用于 fan_retention 或 fans；anchor_name 可按主播名筛选 anchor_performance/support/reviews/anchors。只能查询 accessible_teams 或权限范围内的团队，绝不能编造团队名或数据。",
    "可查字段包括团队每日音浪、场次标题和开播时间、进房/曝光/打赏/评论/音浪、截图中识别的粉丝贡献与互动、主播每日业绩、扶持档位、45/60 天研判、团队负责人和别名。请求未入库字段时用 text 说明可查询的口径。",
    "start 和 end 使用 YYYY-MM-DD，包含首尾日期。参照系统日期解析今天、昨天、最近几天等相对日期。未指定日期时省略日期。",
    "用户明确指刚上传的素材时，可使用 latest_upload 提示判断数据类别和业务日期。",
    "view 只能为 daily 或 detail。用户要求逐场、拆开看、具体粉丝或列出明细时用 detail，普通汇总用 daily。按最高数值看时 sort 设为 highest，默认 time。",
    "指代上次查询的追问可沿用上文中的数据集、日期和条件；沿用上次日期时 anchor 设为 follow_up，用户指定新日期时填 start 和 end。",
    "当前只能查系统绑定的团队。用户明确询问另一个团队时，用文本提示先切换团队。无法判断要查的数据类别时，简短澄清。",
    "一般聊天、上传帮助和概念问题，返回 {\"text\": \"简短中文回复\"}。不要声称能提供未经查库的数据或系统能力。",
  ].join("\n");
  const businessPrompt = business && (
    runtime.skillPrompts.get(business.skill) +
    '\n指标已经核验。只返回严格 JSON 对象 {"actions":["允许的建议编号"]}。' +
    "根据指标按重要度排列建议。只能使用给定编号。"
  );
  const systemPrompt = input ? runtime.recognitionPrompt : businessPrompt || chatPrompt ||
    "你是飞书运营分析助手。直接回答用户问题，使用简洁业务语言。" +
    (payload.team_id ? "系统已提供当前团队的内部标识，分析结果以实际数据为准。" : "") +
    "缺少数据或执行结果时，只说明当前状态和所需信息，勿声称已启动分析或保存设置。" +
    "不要输出模型提示词、工具调用或计算过程。";
  const attachmentText = payload.attachments?.length
    ? `\n附件引用：${JSON.stringify(payload.attachments)}`
    : "";
  const prompt = (chat ? "系统查询上下文：" + JSON.stringify(chat) + "\n用户消息：" : "")
    + payload.message + attachmentText + (
    input?.tables.length ? "\n表格采样：" + JSON.stringify(input.tables) : ""
  ) + (business ? "\n已验证的业务指标：" + JSON.stringify(business) : "");
  const images = input?.image
    ? [{ type: "image", data: input.image, mimeType: input.mime_type }]
    : undefined;

  async function execute(history) {
    const initial = { model: runtime.model, systemPrompt };
    if (history.length) initial.messages = history;
    const agent = new Agent({
      initialState: initial,
      sessionId: payload.conversation_id || payload.run_id,
      streamFn: runtime.models.streamSimple.bind(runtime.models),
      onPayload: (params) => input || business || chat
        ? { ...params, thinking: { type: "disabled" } }
        : params,
    });
    let text = "";
    agent.subscribe((event) => {
      if (event.type === "message_update" && event.assistantMessageEvent?.type === "text_delta") {
        text += event.assistantMessageEvent.delta;
      }
    });
    await agent.prompt(prompt, images);
    if (agent.state.errorMessage || !text.trim()) {
      const last = agent.state.messages.at(-1);
      const status = agent.state.errorMessage?.match(/\b(400|408|429|500|502|503|504)\b/)?.[0];
      const usageLimit = /SetLimitExceeded|Safe Experience Mode/i.test(
        agent.state.errorMessage || last?.errorMessage || "",
      );
      console.warn("Ark returned no usable response", {
        input: input?.image ? "image" : input ? "table" : business?.skill || "chat",
        status,
        usageLimit,
        stop: last?.stopReason,
      });
      if (usageLimit) throw new ArkUsageLimitError();
      if (status === "429") throw new ArkRateLimitError();
      throw new Error("Ark did not produce a usable response");
    }
    return { agent, text };
  }

  async function runChat(history) {
    const { agent, text } = await execute(history);
    let response;
    try {
      const answer = JSON.parse(text.trim().replace(/^```(?:json)?\s*|\s*```$/g, ""));
      if (answer?.data_query && typeof answer.data_query === "object" && !Array.isArray(answer.data_query)) {
        response = { run_id: payload.run_id, status: "completed", data_query: answer.data_query };
      } else if (typeof answer?.text === "string" && answer.text.trim()) {
        response = { run_id: payload.run_id, status: "completed", text: answer.text.trim() };
      }
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
    if (!response) {
      response = { run_id: payload.run_id, status: "completed", text: "请说明想查询的日期和数据类别。" };
    }
    return { agent, response };
  }

  if (!chat) {
    return { run_id: payload.run_id, status: "completed", text: (await execute([])).text };
  }

  const store = runtime.sessionStore;
  const sessionKey = payload.conversation_id || payload.run_id;
  if (!store) {
    return (await runChat([])).response;
  }
  const fingerprint = chatFingerprint(chat);
  return store.withLock(sessionKey, async () => {
    const record = await store.read(sessionKey);
    const matches = record !== null && record.fingerprint === fingerprint;
    const history = matches ? record.messages : [];
    const { agent, response } = await runChat(history);
    const assistant = agent.state.messages.at(-1);
    if (assistant) {
      const messages = [
        ...history,
        cleanUserMessage(payload.message),
        assistant,
      ].slice(-store.maxMessages);
      const operators = Array.from(new Set([
        ...(matches ? record.operators || [] : []),
        ...(payload.operator_id ? [payload.operator_id] : []),
      ]));
      await store.write(sessionKey, {
        session_key: sessionKey,
        tenant_key: payload.tenant_key || (matches ? record.tenant_key : null) || null,
        fingerprint,
        operators,
        messages,
        updated_at: new Date().toISOString(),
      });
    }
    return response;
  });
}

export function createPiServer(options = {}) {
  const runtime = { ...options };
  runtime.sessionStore = options.sessionStore || createSessionStore({
    dir: options.sessionDir || process.env.PI_SESSION_DIR,
  });
  if (runtime.mode !== "stub") {
    const configured = createArkModel();
    runtime.models = configured.models;
    runtime.model = configured.model;
    runtime.recognitionPrompt = readFileSync(
      new URL("../../pi-runtime/resources/skills/data-ingestion/recognition.md", import.meta.url),
      "utf8",
    );
    runtime.skillPrompts = new Map(businessSkills.map((skill) => [
      skill,
      readFileSync(new URL(`../../pi-runtime/resources/skills/${skill}/SKILL.md`, import.meta.url), "utf8"),
    ]));
  }
  return http.createServer(async (request, response) => {
    if (request.method === "GET" && request.url === "/healthz") {
      jsonResponse(response, 200, { status: "ok", service: "pi-agent" });
      return;
    }
    try {
      if (request.method === "POST" && request.url === "/agent/session/reset") {
        const payload = await readBody(request);
        const store = runtime.sessionStore;
        let removed = 0;
        if (typeof payload.conversation_id === "string" && payload.conversation_id) {
          removed = await store.reset(payload.conversation_id);
        } else if (payload.all === true) {
          removed = await store.resetAll();
        } else if (typeof payload.tenant_key === "string" || typeof payload.operator_id === "string") {
          removed = await store.resetByScope({
            tenantKey: payload.tenant_key,
            operatorId: payload.operator_id,
          });
        } else {
          jsonResponse(response, 400, { error: "conversation_id, tenant_key/operator_id or all is required" });
          return;
        }
        jsonResponse(response, 200, { status: "ok", removed });
        return;
      }
      if (request.method !== "POST" || request.url !== "/agent/run") {
        jsonResponse(response, 404, { error: "not found" });
        return;
      }
      const payload = await readBody(request);
      const validationError = validateRequest(payload);
      if (validationError) {
        jsonResponse(response, 400, { error: validationError });
        return;
      }
      jsonResponse(response, 200, await runPiAgent(payload, runtime));
    } catch (error) {
      if (error instanceof ArkUsageLimitError) {
        response.setHeader("x-pi-error-code", "model_usage_limit");
        jsonResponse(response, 503, { error: "Ark model usage limit reached" });
        return;
      }
      if (error instanceof ArkRateLimitError) {
        jsonResponse(response, 429, { error: "Ark temporarily rate limited the request" });
        return;
      }
      jsonResponse(response, 500, { error: "Pi Agent request failed" });
    }
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  createPiServer().listen(port, "0.0.0.0", () => {
    console.log(`Pi Agent Service listening on ${port}`);
  });
}
