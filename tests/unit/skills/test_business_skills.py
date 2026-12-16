from datetime import date

import pytest

from feishu_ops.skills.runner import SkillRunner
from feishu_ops.validation.normalizer import CanonicalAnalysis
from feishu_ops.validation.rules import ValidationReport


class FakeSkillGateway:
    async def generate_json(self, prompt, image_uri, schema, model):
        if prompt.startswith("请执行 violation tracking"):
            return {
                "alerts": [
                    {
                        "subject_id": "account-1",
                        "risk_level": "high",
                        "violation_type": "违规话术",
                        "evidence": ["record-1"],
                        "action": "立即复核",
                        "owner": "ops-1",
                        "due_at": "2026-12-15T18:00:00+08:00",
                        "realtime": True,
                    }
                ]
            }
        if prompt.startswith("请执行账号 diagnosis"):
            return {
                "diagnoses": [
                    {
                        "account_id": "account-1",
                        "problem": "流量下降",
                        "evidence": ["traffic=-20%"],
                        "actions": ["调整开场"],
                        "owner": "ops-1",
                        "expected_metric": "traffic",
                    }
                ]
            }
        if prompt.startswith("请执行 fan retention"):
            return {
                "tasks": [
                    {
                        "subject_id": "fan-1",
                        "risk_level": "medium",
                        "reason": "活跃下降",
                        "script": "进行分级维护",
                        "prohibited": ["过度承诺"],
                        "due_at": "2026-12-15T18:00:00+08:00",
                    }
                ]
            }
        return {
            "summary": "stable",
            "highlights": ["team-1"],
            "recommendations": ["follow up"],
        }


def report() -> ValidationReport:
    return ValidationReport(
        analysis=CanonicalAnalysis(
            report_date=date(2026, 12, 15),
            account_metrics=[{"account_id": "account-1", "traffic": 100}],
            violation_records=[{"account_id": "account-1", "severity": "high"}],
        ),
        errors=[],
        warnings=[],
        needs_confirmation=[],
    )


@pytest.mark.asyncio
async def test_all_skill_outputs_match_schema() -> None:
    runner = SkillRunner(FakeSkillGateway())

    results = [
        await runner.run(name, report())
        for name in ("executive_report", "account_diagnosis", "fan_retention", "violation_tracking")
    ]

    assert all(result.status == "succeeded" for result in results)
    assert results[0].output["summary"] == "stable"
    assert results[1].output["diagnoses"][0]["account_id"] == "account-1"
    assert results[2].output["tasks"][0]["risk_level"] == "medium"
    assert results[3].output["alerts"][0]["risk_level"] == "high"
