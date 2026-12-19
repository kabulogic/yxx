import re
import json


START_COMMAND = re.compile(r"^\s*开始分析\s+\d{4}-\d{2}-\d{2}\s*$")
TEAM_COMMAND = re.compile(r"^\s*(?:当前团队|团队)\s*[:：=]\s*.+?\s*$")


def should_use_legacy_batch_flow(text: str) -> bool:
    normalized = text.strip()
    return bool(START_COMMAND.match(normalized) or TEAM_COMMAND.match(normalized))


def extract_event_text(content: str) -> str:
    try:
        decoded = json.loads(content)
    except json.JSONDecodeError:
        return content.strip()
    if isinstance(decoded, dict) and isinstance(decoded.get("text"), str):
        return decoded["text"].strip()
    return str(decoded).strip()
