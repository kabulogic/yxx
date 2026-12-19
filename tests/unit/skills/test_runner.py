from datetime import date
from pathlib import Path

import pytest

from feishu_ops.skills.contracts import SkillRunResult
from feishu_ops.skills.runner import SkillRunner, UnvalidatedAnalysisError
from feishu_ops.validation.normalizer import CanonicalAnalysis
from feishu_ops.validation.rules import ValidationReport


class FakeModelGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_json(self, prompt, image_uri, schema, model):
        self.calls += 1
        return {
            "summary": "stable",
            "highlights": ["team-1"],
            "recommendations": ["follow up"],
        }


def valid_report() -> ValidationReport:
    return ValidationReport(
        analysis=CanonicalAnalysis(report_date=date(2026, 12, 15)),
        errors=[],
        warnings=[],
        needs_confirmation=[],
    )


@pytest.mark.asyncio
async def test_runner_rejects_unvalidated_analysis() -> None:
    runner = SkillRunner(FakeModelGateway())

    with pytest.raises(UnvalidatedAnalysisError):
        await runner.run("executive_report", CanonicalAnalysis())


@pytest.mark.asyncio
async def test_skill_run_records_version_and_model() -> None:
    runner = SkillRunner(FakeModelGateway(), model_name="model-1")

    result = await runner.run("executive_report", valid_report())

    assert isinstance(result, SkillRunResult)
    assert result.status == "succeeded"
    assert result.skill_version == "1.0.0"
    assert result.model_version == "model-1"


@pytest.mark.asyncio
async def test_skill_failure_does_not_delete_previous_result() -> None:
    gateway = FakeModelGateway()
    runner = SkillRunner(gateway)
    first = await runner.run("executive_report", valid_report())
    gateway.generate_json = failing_generate_json

    second = await runner.run("executive_report", valid_report())

    assert first.output == second.previous_output


def test_runner_loads_markdown_skills() -> None:
    skills_path = Path(__file__).parents[3] / "docs" / "markdown"

    runner = SkillRunner(FakeModelGateway(), skills_path=skills_path)

    assert list(runner.markdown_definitions) == [
        "skill_01",
        "skill_02",
        "skill_03",
        "skill_04",
        "skill_05",
        "skill_06",
        "skill_07",
    ]
    assert "SKILL-01" in runner.markdown_definitions["skill_01"].prompt_prefix
    assert runner.markdown_definitions["skill_01"].version.startswith("markdown-")


async def failing_generate_json(*args, **kwargs):
    raise RuntimeError("model unavailable")
