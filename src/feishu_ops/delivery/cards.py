from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class BatchView:
    batch_id: str
    received_count: int
    file_types: list[str]
    missing_files: list[str]
    status: str


@dataclass(frozen=True, slots=True)
class AlertView:
    subject_id: str
    risk_level: str
    reason: str
    action: str
    owner: str | None
    due_at: str | None


def _card(title: str, lines: list[str], buttons: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": line}
        for line in lines
    ]
    if buttons:
        elements.append({"tag": "action", "actions": buttons})
    return {
        "schema": "2.0",
        "header": {"template": "blue", "title": {"tag": "plain_text", "content": title}},
        "body": {"elements": elements},
    }


def render_ack_card(batch: BatchView) -> dict[str, Any]:
    missing = ", ".join(batch.missing_files) if batch.missing_files else "无"
    return _card(
        "数据接收确认",
        [
            f"批次：`{batch.batch_id}`",
            f"已接收文件：{batch.received_count}",
            f"文件类型：{', '.join(batch.file_types) or '无'}",
            f"缺失文件：{missing}",
            f"状态：{batch.status}",
        ],
    )


def render_processing_card(batch: BatchView) -> dict[str, Any]:
    return _card("数据处理中", [f"批次：`{batch.batch_id}`", f"状态：{batch.status}"])


def render_result_card(result: dict[str, Any]) -> dict[str, Any]:
    lines = [f"摘要：{result.get('summary', '')}"]
    lines.extend(f"- {item}" for item in result.get("highlights", []))
    lines.extend(f"行动：{item}" for item in result.get("recommendations", []))
    for task in result.get("tasks", []):
        lines.append(f"任务：{task.get('subject_id', '')}，风险 {task.get('risk_level', '')}")
    return _card("分析结果", lines, [{"tag": "button", "text": {"tag": "plain_text", "content": "重新分析"}, "value": {"action": "rerun"}}])


def render_alert_card(alert: AlertView) -> dict[str, Any]:
    return _card(
        "实时风险告警",
        [
            f"对象：{alert.subject_id}",
            f"风险等级：{alert.risk_level}",
            f"原因：{alert.reason}",
            f"建议动作：{alert.action}",
            f"负责人：{alert.owner or '待分配'}",
            f"截止时间：{alert.due_at or '待设置'}",
        ],
        [{"tag": "button", "text": {"tag": "plain_text", "content": "确认处理"}, "value": {"action": "confirm"}}],
    )
