from datetime import date

from feishu_ops.skills.pi_business import (
    analyze_performance_trend,
    analyze_return_gift_potential,
    analyze_session_traffic_trend,
)


def test_performance_trend_marks_guarantee_and_celebration() -> None:
    result = analyze_performance_trend(
        [
            {"report_date": "2026-12-17", "sound_waves": 100000},
            {"report_date": "2026-12-18", "sound_waves": 180000},
            {"report_date": "2026-12-19", "sound_waves": 320000},
        ],
        business_date=date(2026, 12, 19),
        guarantee_target=500000,
    )

    assert result["trend_status"] == "up"
    assert result["guarantee_status"] == "achieved"
    assert result["daily_sound_waves"] == 320000
    assert result["celebration_required"] is True


def test_return_gift_rate_and_potential_fans_use_deduplicated_keys() -> None:
    result = analyze_return_gift_potential(
        current_fans=[
            {"fan_key": "fan-1", "gift_amount": 20, "likes": 80},
            {"fan_key": "fan-2", "gift_amount": 0, "likes": 120},
            {"fan_key": "fan-2", "gift_amount": 10, "likes": 30},
        ],
        historical_first_gift_fans=["fan-1", "fan-1", "fan-3"],
    )

    assert result["return_gift_rate"] == 0.5
    assert result["match_quality"] == "high"
    assert result["potential_fans"][0]["fan_key"] == "fan-2"


def test_session_traffic_trend_flags_declining_total_and_focus_session() -> None:
    result = analyze_session_traffic_trend(
        current_sessions=[
            {"session_id": "s-1", "traffic": 50},
            {"session_id": "s-2", "traffic": 30},
        ],
        historical_sessions=[
            {"report_date": "2026-12-17", "session_id": "s-1", "traffic": 100},
            {"report_date": "2026-12-18", "session_id": "s-1", "traffic": 90},
            {"report_date": "2026-12-17", "session_id": "s-2", "traffic": 60},
            {"report_date": "2026-12-18", "session_id": "s-2", "traffic": 50},
        ],
    )

    assert result["trend_status"] == "down"
    assert result["focus_sessions"][0]["session_id"] == "s-1"
