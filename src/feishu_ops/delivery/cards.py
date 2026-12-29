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
    for button in buttons or []:
        if "behaviors" not in button and isinstance(button.get("value"), dict):
            button = {
                **button,
                "behaviors": [{"type": "callback", "value": button["value"]}],
            }
            button.pop("value", None)
        elements.append(button)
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


def render_error_card(title: str, message: str) -> dict[str, Any]:
    return _card(title, [message])


def render_text_card(text: str) -> dict[str, Any]:
    return _card("飞书运营助手", [text])


def render_result_card(result: dict[str, Any]) -> dict[str, Any]:
    if "skills" in result:
        lines = ["已完成业务技能分析"]
        skills = result.get("skills")
        if isinstance(skills, dict):
            for skill_name, output in skills.items():
                title = skill_name
                payload = output
                if isinstance(output, dict) and "output" in output:
                    title = str(output.get("title") or skill_name)
                    payload = output["output"]
                lines.append(f"**{title}**")
                lines.extend(_render_skill_output(payload))
        return _card("分析结果", lines)

    lines = [f"摘要：{result.get('summary', '')}"]
    lines.extend(f"- {item}" for item in result.get("highlights", []))
    lines.extend(f"行动：{item}" for item in result.get("recommendations", []))
    for task in result.get("tasks", []):
        lines.append(f"任务：{task.get('subject_id', '')}，风险 {task.get('risk_level', '')}")
    return _card("分析结果", lines, [{"tag": "button", "text": {"tag": "plain_text", "content": "重新分析"}, "value": {"action": "rerun"}}])


def _render_skill_output(output: Any) -> list[str]:
    if not isinstance(output, dict) or not output:
        return [f"结果：{output or '无输出'}"]

    lines: list[str] = []
    for key, value in output.items():
        if isinstance(value, list):
            lines.append(f"{key}：")
            lines.extend(f"- {item}" for item in value)
        elif isinstance(value, dict):
            lines.append(f"{key}：{value}")
        else:
            lines.append(f"{key}：{value}")
    return lines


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


def render_management_alert_card(
    skill_name: str,
    candidate: dict[str, Any],
    owner_open_id: str | None,
) -> dict[str, Any]:
    owner = f"<at id=\"{owner_open_id}\"></at>" if owner_open_id else "待分配"
    evidence = candidate.get("evidence") or []
    evidence_text = "、".join(str(item) for item in evidence) or "未提供"
    return _card(
        "运营红线告警",
        [
            f"来源：{skill_name}",
            f"对象：{candidate.get('subject_id') or '未指定'}",
            f"风险等级：{candidate.get('risk_level') or 'high'}",
            f"问题：{candidate.get('violation_type') or candidate.get('reason') or '需要复核'}",
            f"证据：{evidence_text}",
            f"建议动作：{candidate.get('action') or candidate.get('recommendation') or '立即复核'}",
            f"负责人：{owner}",
        ],
    )
