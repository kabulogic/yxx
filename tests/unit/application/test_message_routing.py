import json

from feishu_ops.application.message_routing import extract_event_text, should_use_legacy_batch_flow


def test_legacy_batch_commands_keep_existing_pipeline() -> None:
    assert should_use_legacy_batch_flow("开始分析 2026-12-19") is True
    assert should_use_legacy_batch_flow("当前团队：星光团") is True


def test_normal_text_uses_pi_agent_flow() -> None:
    assert should_use_legacy_batch_flow("帮我看看今天的业绩趋势") is False


def test_extract_event_text_reads_feishu_text_content() -> None:
    assert extract_event_text(json.dumps({"text": "你好"})) == "你好"
