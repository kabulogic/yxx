# 飞书机器人 AI 运营分析系统 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个通过飞书机器人接收 Excel 和截图，完成数据提取、校验、四类运营 Skill 分析、卡片交付、实时告警和每日 10:00 报告推送的可测试后端系统。

**Architecture:** 采用 FastAPI 事件接收层、PostgreSQL 持久化层、Redis/Celery 异步任务层、对象存储资源层和可替换的大模型网关。事件接收只负责鉴权、幂等、落库和入队，Worker 依次完成资源下载、Excel 或图片提取、标准化校验、Skill 执行和飞书卡片发送。

**Tech Stack:** Python 3.12、FastAPI、Pydantic 2、SQLAlchemy 2、Alembic、PostgreSQL、Redis、Celery、httpx、pandas、openpyxl、pytest、ruff、mypy、对象存储 S3/MinIO、飞书 REST API。

**Spec:** `docs/feishu-bot-ai-operations-spec.md`

## 当前进度（2026-12-17）

| 范围 | 状态 | 依据 |
| --- | --- | --- |
| Task 1 初始化服务 | 已完成 | 配置、应用工厂和健康检查已实现并通过测试 |
| Task 2 持久化层 | 部分完成 | 已有消息、批次、资源和 Skill 运行记录，计划中的其余结果表和任务表仍需补齐 |
| Task 3 事件接收 | 已完成 | 飞书鉴权、事件解析、幂等和入队逻辑已实现并通过测试 |
| Task 4 批次和资源 | 部分完成 | 已有资源存储和就绪判断，消息解析与独立下载 Worker 仍需补齐 |
| Task 5 Excel 提取 | 部分完成 | 已有表头映射、日期校验和基础指标计算，样例文件、环比和完整类型推断仍需补齐 |
| Task 6 图片提取 | 部分完成 | 已有图片编码、模型调用和置信度状态，JSON Schema 约束和 OCR 复核接口仍需补齐 |
| Task 7 标准化校验 | 基本完成 | 标准化、冲突检查和人工确认逻辑已实现并通过测试 |
| Task 8 业务 Skill | 部分完成 | 已有四类输出契约和执行器，确定性规则与运行记录持久化仍需补齐 |
| Task 9 卡片交付 | 部分完成 | 已有卡片渲染和幂等回调，权限、状态校验和路由接入仍需补齐 |
| Task 10 异步流水线 | 部分完成 | 已有阶段编排和重试测试，数据库状态更新和独立阶段任务仍需补齐 |
| Task 11 调度和告警 | 基本完成 | 每日报告、告警发送和指标接口已实现并通过测试，可观测性仍需加强 |
| Task 12 部署和验收 | 部分完成 | Docker Compose、运行手册和部分验收测试已提交，AC-001、AC-006 及静态检查仍未完成 |
| 计划步骤 | 51/61 已完成 | 10 个未勾选步骤对应规格缺口或静态检查问题 |
| 自动化测试 | 已通过 | `uv run --extra dev pytest -q`，54 passed |
| Ruff 检查 | 待处理 | `uv run --extra dev ruff check .` 发现 28 个问题 |
| Mypy 检查 | 待处理 | `uv run --extra dev mypy src` 发现 14 个问题 |

当前功能代码已覆盖事件接收、批次管理、Excel 和图片提取、标准化校验、四类 Skill、卡片交付、异步流水线、每日报告、实时告警和本地部署。剩余工作包括补齐各模块与规格之间的功能差距、补充 AC-001 和 AC-006 验收场景、清理 Ruff 和 Mypy 报错，以及进行真实服务联调。复选框反映对应步骤是否已有提交和测试，表格状态反映与完整规格的差距。

## Global Constraints

- 默认时区必须为 `Asia/Shanghai`。
- 上传后的接收确认必须在 10 秒内返回，事件回调不得等待完整分析。
- 消息幂等键必须使用飞书 `message_id`。
- 业务 Skill 只能读取标准化且校验后的数据。
- 支持的输入包括 `xlsx`、`csv`、图片和文本消息。
- 批次状态必须包含 `collecting`、`ready`、`queued`、`extracting`、`validating`、`analyzing`、`completed`、`partial_failed`、`failed`、`cancelled`。
- 低于置信度阈值的字段不得直接触发高风险告警。
- 定时报告只读取已完成且未撤销的批次。
- 原始消息、原始文件、提取结果、校验结果、Skill 版本和最终卡片必须可追溯关联。
- 事件签名、卡片回调、内部任务接口和租户数据必须经过鉴权与隔离。

## Review Focus

- 重复飞书事件或重复按钮点击必须保持幂等，不得重复创建任务或发送告警。
- 缺少必需文件或报告日期不一致时，批次必须停留在可补充状态并明确显示缺失项。
- Excel 表头别名、重复日期、空值和异常数值不得导致静默错误。
- 图片数字识别置信度不足时，系统必须进入人工确认流程，不得直接生成高风险结论。
- 单个文件、模型调用或消息发送失败时，批次必须保留可重试状态并避免重复执行已成功阶段。

---

### Task 1: 初始化 Python 服务和运行配置

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `src/feishu_ops/__init__.py`
- Create: `src/feishu_ops/config.py`
- Create: `src/feishu_ops/main.py`
- Create: `tests/unit/test_health.py`

**Interfaces:**
- Produces `Settings` with `timezone`, `feishu_app_id`, `feishu_app_secret`, `database_url`, `redis_url`, `object_store_bucket`, `model_base_url`, `model_api_key`.
- Produces `create_app() -> FastAPI` with `GET /healthz`.

- [x] **Step 1: Write the failing test**

在 `tests/unit/test_health.py` 中新增 `test_healthz_returns_ok_and_timezone`，断言响应状态为 200，响应包含 `status="ok"` 和 `timezone="Asia/Shanghai"`。

- [x] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_health.py::test_healthz_returns_ok_and_timezone -v`

Expected: FAIL because the application package and endpoint do not exist。

- [x] **Step 3: Implement configuration and application factory**

在 `config.py` 使用 Pydantic Settings 读取环境变量，并在 `main.py` 实现应用工厂、健康检查和统一错误响应格式。依赖版本写入 `pyproject.toml`，测试依赖包含 pytest、pytest-asyncio 和 httpx，开发检查依赖包含 ruff 和 mypy。

- [x] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_health.py::test_healthz_returns_ok_and_timezone -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add pyproject.toml .env.example src/feishu_ops tests/unit/test_health.py
git commit -m "bootstrap feishu operations service"
```

### Task 2: 建立领域模型、状态机和持久化层

**Files:**
- Create: `src/feishu_ops/domain/enums.py`
- Create: `src/feishu_ops/domain/models.py`
- Create: `src/feishu_ops/persistence/database.py`
- Create: `src/feishu_ops/persistence/models.py`
- Create: `src/feishu_ops/persistence/repositories.py`
- Create: `alembic.ini`
- Create: `migrations/versions/0001_initial_schema.py`
- Create: `tests/unit/domain/test_batch_state.py`
- Create: `tests/integration/persistence/test_repositories.py`

**Interfaces:**
- `BatchStatus` enum with the ten statuses from the spec。
- `BatchRepository.get(batch_id) -> BatchRecord | None`。
- `BatchRepository.create(...) -> BatchRecord`。
- `BatchRepository.transition(batch_id, expected_status, new_status) -> BatchRecord`。
- `MessageEventRepository.claim(message_id) -> bool`。
- `AssetRepository.attach(batch_id, asset) -> AssetRecord`。

- [x] **Step 1: Write failing state and uniqueness tests**

新增 `test_batch_transition_rejects_invalid_edge`、`test_batch_transition_is_compare_and_set` 和 `test_message_id_is_unique`。断言非法状态跳转失败，并发重复 claim 只有一次返回 `True`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/domain/test_batch_state.py tests/integration/persistence/test_repositories.py -v`

Expected: FAIL because the domain and repositories do not exist。

- [ ] **Step 3: Implement models and migrations**

使用 SQLAlchemy 2 定义 `message_events`、`ingest_batches`、`assets`、`extraction_results`、`daily_metrics`、`skill_runs`、`alerts` 和 `tasks`。为 `message_events.message_id`、`assets.file_hash` 和批次状态建立索引或唯一约束。状态转换必须使用条件更新，防止重复 Worker 覆盖状态。

当前已落地 `message_events`、`ingest_batches`、`assets` 和 `skill_runs`，`extraction_results`、`daily_metrics`、`alerts` 和 `tasks` 仍需补齐，因此本步骤保持未完成。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/domain/test_batch_state.py tests/integration/persistence/test_repositories.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/domain src/feishu_ops/persistence alembic.ini migrations tests
git commit -m "add batch domain and persistence models"
```

### Task 3: 实现飞书鉴权、客户端和消息事件接收

**Files:**
- Create: `src/feishu_ops/integrations/feishu/auth.py`
- Create: `src/feishu_ops/integrations/feishu/client.py`
- Create: `src/feishu_ops/api/feishu_events.py`
- Modify: `src/feishu_ops/main.py`
- Create: `tests/unit/integrations/test_feishu_auth.py`
- Create: `tests/unit/api/test_feishu_events.py`

**Interfaces:**
- `TenantTokenProvider.get_token() -> str`。
- `FeishuClient.send_message(receive_id_type, receive_id, content) -> str`。
- `FeishuClient.reply_message(message_id, msg_type, content) -> str`。
- `FeishuClient.update_message(message_id, content) -> None`。
- `parse_event(payload, headers) -> EventEnvelope`。
- `POST /feishu/events`。

- [x] **Step 1: Write failing event tests**

新增 `test_challenge_is_echoed`、`test_invalid_signature_returns_4xx`、`test_duplicate_message_is_accepted_without_enqueue` 和 `test_event_is_persisted_before_enqueue`。使用 mock HTTP 客户端和内存仓储，断言事件只入队一次。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/integrations/test_feishu_auth.py tests/unit/api/test_feishu_events.py -v`

Expected: FAIL because event parsing and Feishu client do not exist。

- [x] **Step 3: Implement authentication and event ingestion**

使用 `httpx.AsyncClient` 封装租户 Token、发送、回复和更新接口。事件处理器完成签名校验、`challenge`、事件解析、`message_id` claim、落库和任务入队。禁止在 HTTP 回调中执行文件下载、Excel 解析或模型调用。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/integrations/test_feishu_auth.py tests/unit/api/test_feishu_events.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/api src/feishu_ops/integrations tests
git commit -m "add feishu event ingestion"
```

### Task 4: 实现上传批次和飞书资源下载

**Files:**
- Create: `src/feishu_ops/application/batches.py`
- Create: `src/feishu_ops/workers/download_assets.py`
- Create: `src/feishu_ops/storage/object_store.py`
- Create: `tests/unit/application/test_batches.py`
- Create: `tests/unit/workers/test_download_assets.py`

**Interfaces:**
- `BatchService.attach_message(message_event) -> AssetRecord`。
- `BatchService.start(batch_id, report_date) -> BatchRecord`。
- `BatchService.readiness(batch_id) -> ReadinessResult`。
- `AssetDownloader.download(message_id, resource_key, resource_type) -> StoredAsset`。
- `ObjectStore.put(stream, key, content_type) -> StoredAsset`。

- [x] **Step 1: Write failing batch tests**

新增 `test_start_reports_missing_required_assets`、`test_unknown_file_is_not_ready`、`test_asset_hash_prevents_duplicate_attachment` 和 `test_resource_download_uses_file_or_image_type`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/application/test_batches.py tests/unit/workers/test_download_assets.py -v`

Expected: FAIL because batch service and object store are absent。

- [ ] **Step 3: Implement batch aggregation and downloader**

从文本命令解析报告日期和批次动作。根据文件名、扩展名和消息类型推断 `team_detail`、`account_daily`、`team_list`、`violation_detail`、`screenshot` 或 `unknown`。资源下载必须记录飞书消息 ID、资源 Key、大小、哈希和对象存储地址。批次缺少必需输入时保持 `collecting`，满足条件后转为 `ready`。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/application/test_batches.py tests/unit/workers/test_download_assets.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/application src/feishu_ops/workers src/feishu_ops/storage tests
git commit -m "add upload batches and resource downloads"
```

### Task 5: 实现 Excel 提取和确定性指标计算

**Files:**
- Create: `src/feishu_ops/extractors/contracts.py`
- Create: `src/feishu_ops/extractors/excel.py`
- Create: `src/feishu_ops/extractors/field_mapping.py`
- Create: `tests/fixtures/excel/account_daily.xlsx`
- Create: `tests/fixtures/excel/duplicate_dates.xlsx`
- Create: `tests/unit/extractors/test_excel.py`

**Interfaces:**
- `FileType` and `ExtractionWarning` data classes。
- `ExcelExtractor.extract(asset: StoredAsset, report_date: date) -> ExcelExtractionResult`。
- `ExcelExtractor.infer_type(filename: str, sheets: list[str]) -> FileType`。
- `MetricCalculator.calculate(records: list[NormalizedRecord]) -> MetricSet`。

- [x] **Step 1: Write failing extraction tests**

新增 `test_extracts_alias_headers`、`test_duplicate_dates_are_warning`、`test_missing_required_column_is_error`、`test_calculates_ratio_and_average` 和 `test_report_date_mismatch_is_rejected`。断言重复日期、缺列和日期不一致不会静默通过。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/extractors/test_excel.py -v`

Expected: FAIL because the extractor and fixtures do not exist。

- [ ] **Step 3: Implement deterministic Excel extraction**

使用 pandas/openpyxl 读取工作表，先按配置的字段别名映射列名，再执行类型转换、日期校验、重复检测、缺失列检查、入库率、比例、均值和环比计算。抽取结果必须包含原始行引用和警告列表。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/extractors/test_excel.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/extractors tests/fixtures tests/unit/extractors
git commit -m "add deterministic excel extraction"
```

### Task 6: 接入多模态模型并实现图片提取 Skill

**Files:**
- Create: `src/feishu_ops/integrations/model_gateway.py`
- Create: `src/feishu_ops/extractors/image.py`
- Create: `src/feishu_ops/extractors/prompts/image_extraction.json`
- Create: `tests/unit/extractors/test_image.py`
- Create: `tests/unit/integrations/test_model_gateway.py`

**Interfaces:**
- `ModelGateway.generate_json(prompt, image_uri, schema, model) -> dict`。
- `VisionExtractor.extract(asset: StoredAsset) -> ImageExtractionResult`。
- `ImageExtractionResult.fields` 必须包含 `value`、`confidence`、`evidence_text` 和 `validation_status`。

- [x] **Step 1: Write failing model and confidence tests**

新增 `test_model_output_is_schema_validated`、`test_low_confidence_field_requires_confirmation`、`test_model_timeout_is_retryable` 和 `test_high_risk_number_keeps_evidence`。使用 mock 模型响应，覆盖正常 JSON、缺字段、超时和低置信度。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/extractors/test_image.py tests/unit/integrations/test_model_gateway.py -v`

Expected: FAIL because the model gateway and image extractor do not exist。

- [ ] **Step 3: Implement model gateway and image extraction**

模型网关统一处理请求超时、重试、JSON Schema 校验和模型版本记录。图片提取 Prompt 固定要求输出粉丝等级、粉丝变化、纪念日、单场流量、团员贡献和进房渠道字段。低于配置置信度的字段生成 `needs_confirmation` 状态。数字密集或高风险字段保留 OCR 二次校验接口。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/extractors/test_image.py tests/unit/integrations/test_model_gateway.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/integrations src/feishu_ops/extractors tests/unit
git commit -m "add multimodal image extraction"
```

### Task 7: 实现标准化、交叉校验和人工确认数据

**Files:**
- Create: `src/feishu_ops/validation/normalizer.py`
- Create: `src/feishu_ops/validation/rules.py`
- Create: `src/feishu_ops/validation/schemas.py`
- Create: `tests/unit/validation/test_normalizer.py`
- Create: `tests/unit/validation/test_rules.py`

**Interfaces:**
- `normalize_batch(extractions: list[ExtractionResult]) -> CanonicalAnalysis`。
- `validate_analysis(analysis: CanonicalAnalysis) -> ValidationReport`。
- `apply_field_confirmation(analysis, field_confirmation) -> CanonicalAnalysis`。

- [x] **Step 1: Write failing validation tests**

新增 `test_normalizes_team_and_account_records`、`test_detects_account_team_conflict`、`test_detects_metric_range_error`、`test_detects_cross_source_conflict` 和 `test_confirmation_clears_pending_field`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/validation -v`

Expected: FAIL because canonical models and validation rules do not exist。

- [x] **Step 3: Implement canonical models and validation**

合并 Excel 与图片结果为规格中的 `CanonicalAnalysis`。校验报告必须区分 `error`、`warning` 和 `needs_confirmation`。存在错误时阻止业务 Skill 执行，只有警告时允许继续并在卡片中显示。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/validation -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/validation tests/unit/validation
git commit -m "add canonical analysis validation"
```

### Task 8: 实现 Skill 契约、执行器和四类业务 Skill

**Files:**
- Create: `src/feishu_ops/skills/contracts.py`
- Create: `src/feishu_ops/skills/runner.py`
- Create: `src/feishu_ops/skills/executive_report.py`
- Create: `src/feishu_ops/skills/account_diagnosis.py`
- Create: `src/feishu_ops/skills/fan_retention.py`
- Create: `src/feishu_ops/skills/violation_tracking.py`
- Create: `src/feishu_ops/skills/prompts/*.json`
- Create: `tests/unit/skills/test_runner.py`
- Create: `tests/unit/skills/test_business_skills.py`

**Interfaces:**
- `SkillRunner.run(skill_name: str, analysis: CanonicalAnalysis) -> SkillRunResult`。
- `ExecutiveReportSkill.run(analysis) -> ExecutiveReport`。
- `AccountDiagnosisSkill.run(analysis) -> list[AccountDiagnosis]`。
- `FanRetentionSkill.run(analysis) -> list[RetentionTask]`。
- `ViolationTrackingSkill.run(analysis) -> list[AlertCandidate]`。

- [x] **Step 1: Write failing Skill contract tests**

新增 `test_runner_rejects_unvalidated_analysis`、`test_all_skill_outputs_match_schema`、`test_violation_skill_marks_high_risk`、`test_skill_run_records_version_and_model` 和 `test_skill_failure_does_not_delete_previous_result`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/skills -v`

Expected: FAIL because the Skill contracts and implementations do not exist。

- [ ] **Step 3: Implement Skill runner and business modules**

Skill Runner 只接受 `ValidationReport` 没有错误的 `CanonicalAnalysis`。确定性规则先计算风险等级和排序，大模型负责原因解释、行动建议、维护话术和经营摘要。所有 Prompt、规则版本和模型版本都写入 `skill_runs`。输出使用 Pydantic Schema 校验，失败时保留错误状态并支持重新运行。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/skills -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/skills tests/unit/skills
git commit -m "add four operations skills"
```

### Task 9: 实现飞书卡片渲染、发送和按钮回调

**Files:**
- Create: `src/feishu_ops/delivery/cards.py`
- Create: `src/feishu_ops/delivery/sender.py`
- Create: `src/feishu_ops/api/card_actions.py`
- Create: `tests/unit/delivery/test_cards.py`
- Create: `tests/unit/api/test_card_actions.py`

**Interfaces:**
- `render_ack_card(batch: BatchView) -> CardPayload`。
- `render_processing_card(batch: BatchView) -> CardPayload`。
- `render_result_card(result: AnalysisResult) -> CardPayload`。
- `render_alert_card(alert: AlertCandidate) -> CardPayload`。
- `CardSender.send_for_message(event, card) -> str`。
- `CardActionHandler.handle(action: CardAction) -> CardActionResult`。

- [x] **Step 1: Write failing card and callback tests**

新增 `test_ack_card_contains_batch_and_missing_files`、`test_result_card_contains_metrics_and_tasks`、`test_alert_card_contains_owner_and_due_time`、`test_card_action_is_idempotent` 和 `test_group_message_uses_reply_route`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/delivery tests/unit/api/test_card_actions.py -v`

Expected: FAIL because card rendering and action handling do not exist。

- [ ] **Step 3: Implement cards and action handling**

渲染器只负责将领域结果转换为飞书卡片 JSON。发送器按 `chat_type` 选择单聊发送或原消息回复。回调处理器校验批次、任务、操作者和当前状态，使用条件更新防止重复点击产生重复副作用。字段确认后重新触发标准化校验，不直接修改原始提取结果。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/delivery tests/unit/api/test_card_actions.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/delivery src/feishu_ops/api/card_actions.py tests/unit
git commit -m "add feishu cards and action callbacks"
```

### Task 10: 编排异步分析流水线和重试

**Files:**
- Create: `src/feishu_ops/workers/pipeline.py`
- Create: `src/feishu_ops/workers/celery_app.py`
- Create: `src/feishu_ops/workers/tasks.py`
- Create: `src/feishu_ops/workers/retry_policy.py`
- Create: `tests/unit/workers/test_pipeline.py`
- Create: `tests/unit/workers/test_retry_policy.py`

**Interfaces:**
- `run_batch(batch_id: str) -> PipelineResult`。
- `extract_assets(batch_id: str) -> None`。
- `validate_batch(batch_id: str) -> None`。
- `run_skills(batch_id: str) -> None`。
- `deliver_results(batch_id: str) -> None`。

- [x] **Step 1: Write failing pipeline tests**

新增 `test_pipeline_runs_stages_in_order`、`test_failed_asset_does_not_rerun_completed_assets`、`test_retryable_model_error_retries_twice` 和 `test_terminal_failure_marks_partial_failed`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/workers -v`

Expected: FAIL because Celery tasks and pipeline orchestration do not exist。

- [ ] **Step 3: Implement Celery pipeline**

使用 Celery chain 或显式阶段任务执行“下载、提取、校验、Skill、交付”。每个阶段开始和结束都更新批次状态。资源下载最多重试 3 次，模型调用最多重试 2 次，阶段成功结果通过数据库状态和结果表复用。重复触发同一批次时必须检查当前状态。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/workers -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/workers tests/unit/workers
git commit -m "add asynchronous analysis pipeline"
```

### Task 11: 实现每日调度、实时告警和可观测性

**Files:**
- Create: `src/feishu_ops/scheduler/daily_report.py`
- Create: `src/feishu_ops/delivery/alerts.py`
- Create: `src/feishu_ops/observability/logging.py`
- Create: `src/feishu_ops/observability/metrics.py`
- Create: `tests/unit/scheduler/test_daily_report.py`
- Create: `tests/unit/delivery/test_alerts.py`

**Interfaces:**
- `DailyReportScheduler.run_for_date(report_date: date) -> int`。
- `AlertDispatcher.dispatch(alert: AlertCandidate) -> DeliveryResult`。
- `Metrics.record_batch_stage(batch_id, stage, duration_ms, status) -> None`。

- [x] **Step 1: Write failing schedule and alert tests**

新增 `test_daily_report_uses_shanghai_timezone`、`test_daily_report_ignores_incomplete_batches`、`test_high_risk_alert_is_dispatched_immediately` 和 `test_alert_delivery_failure_is_recorded`。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/scheduler tests/unit/delivery/test_alerts.py -v`

Expected: FAIL because scheduler, alert dispatcher and metrics are absent。

- [ ] **Step 3: Implement scheduling and observability**

使用 Celery Beat 或等价调度器在 `Asia/Shanghai` 每天 10:00 投递已完成批次的经营报告。Skill 4 产生告警候选后立即入队。记录事件、资源、阶段、Skill、消息发送和任务处理指标，并为批次附加结构化日志字段。

- [x] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/scheduler tests/unit/delivery/test_alerts.py -v`

Expected: PASS。

- [x] **Step 5: Commit**

```bash
git add src/feishu_ops/scheduler src/feishu_ops/delivery/alerts.py src/feishu_ops/observability tests
git commit -m "add daily reports alerts and metrics"
```

### Task 12: 增加部署配置和端到端验收测试

**Files:**
- Create: `Dockerfile`
- Create: `docker-compose.yml`
- Create: `migrations/README.md`
- Create: `docs/operations-runbook.md`
- Create: `tests/integration/test_acceptance_flow.py`
- Create: `tests/integration/fixtures/feishu_events/*.json`

**Interfaces:**
- 本地服务通过 `docker compose up` 启动 API、Worker、PostgreSQL、Redis 和对象存储。
- 测试使用 Fake Feishu Client、Fake Model Gateway 和临时对象存储，不访问真实飞书或真实模型服务。

- [ ] **Step 1: Write end-to-end acceptance tests**

覆盖规格中的 `AC-001` 至 `AC-006`，至少断言上传确认、正常批次、重复事件、缺失文件、低置信度字段、高风险告警和每日推送。

当前验收测试已覆盖重复事件、文件缺失、低置信度字段和高风险告警，并验证部署文件和运行手册。正常批次和每日推送场景仍需补充，因此本步骤保持未完成。

- [x] **Step 2: Run tests to verify they fail**

Run: `pytest tests/integration/test_acceptance_flow.py -v`

Expected: FAIL until all application services are wired together。

- [x] **Step 3: Add deployment and runbook configuration**

Docker Compose 必须配置 API、Celery Worker、Celery Beat、PostgreSQL、Redis 和 MinIO。`.env.example` 中列出飞书、数据库、队列、对象存储和模型服务配置。运行手册记录迁移、启动、健康检查、失败批次重试和日志定位方式。

- [x] **Step 4: Run the complete test suite**

Run: `pytest -q`

Expected: 所有单元测试、集成测试和验收测试 PASS。

- [ ] **Step 5: Run static checks**

Run: `ruff check . && mypy src`

Expected: 无阻断级错误。

- [x] **Step 6: Commit**

```bash
git add Dockerfile docker-compose.yml migrations docs/operations-runbook.md tests/integration
git commit -m "add deployment configuration and acceptance coverage"
```

## Dependency Order

```text
Task 1
  ↓
Task 2
  ↓
Task 3 ─────┐
  ↓         │
Task 4      │
  ↓         │
Task 5 ──┐  │
Task 6 ──┼→ Task 7 → Task 8 → Task 9 → Task 10 → Task 11 → Task 12
         │
         └────────────────────────────────────────────────────────────
```

Task 5 和 Task 6 可以在 Task 4 完成后并行开发。Task 7 依赖两种提取结果，Task 8 依赖标准化数据，Task 9 依赖 Skill 输出，Task 10 负责将全部阶段串联，Task 11 和 Task 12 依赖完整流水线。

## Spec Coverage Check

| Spec 区域 | 计划任务 |
| --- | --- |
| 用户角色与飞书权限 | Task 3、Task 9 |
| 消息事件、签名、challenge、幂等 | Task 3 |
| 文件下载和批次管理 | Task 4 |
| Excel 解析和指标计算 | Task 5 |
| 多模态图片提取和置信度 | Task 6 |
| 标准化、交叉校验和人工确认 | Task 7、Task 9 |
| 四个业务 Skill | Task 8 |
| 卡片和按钮回调 | Task 9 |
| 异步流水线和重试 | Task 10 |
| 每日 10:00 报告和实时告警 | Task 11 |
| 持久化、可追溯和数据隔离 | Task 2、Task 11 |
| 部署和验收场景 | Task 12 |

## Implementation Handoff

当前代码已进入补齐和联调阶段。继续实现前需要确认规格中的文件命名规则、Excel 样例字段、风险阈值、目标群 `chat_id`、模型服务和数据保留周期，并完成持久化表、完整验收场景和静态检查。
