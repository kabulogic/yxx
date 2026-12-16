import json
from typing import Any

from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.skills.account_diagnosis import definition as account_diagnosis
from feishu_ops.skills.contracts import SkillDefinition, SkillRunResult
from feishu_ops.skills.executive_report import definition as executive_report
from feishu_ops.skills.fan_retention import definition as fan_retention
from feishu_ops.skills.violation_tracking import definition as violation_tracking
from feishu_ops.validation.rules import ValidationReport


class UnvalidatedAnalysisError(ValueError):
    """Raised when a Skill receives data without a successful validation report."""


class SkillRunner:
    definitions: dict[str, SkillDefinition] = {
        item.name: item
        for item in (executive_report, account_diagnosis, fan_retention, violation_tracking)
    }

    def __init__(self, model_gateway: ModelGateway, model_name: str = "") -> None:
        self.model_gateway = model_gateway
        self.model_name = model_name
        self._last_success: dict[str, dict[str, Any]] = {}

    async def run(self, skill_name: str, analysis: ValidationReport) -> SkillRunResult:
        if not isinstance(analysis, ValidationReport) or analysis.errors:
            raise UnvalidatedAnalysisError("Skill input must be a validation report without errors")
        definition = self.definitions.get(skill_name)
        if definition is None:
            raise KeyError(f"unknown Skill: {skill_name}")

        prompt = f"{definition.prompt_prefix}\n\n输入数据：{json.dumps(analysis.analysis.__dict__, default=str, ensure_ascii=False)}"
        try:
            payload = await self.model_gateway.generate_json(
                prompt,
                None,
                definition.output_model.model_json_schema(),
                self.model_name,
            )
            validated = definition.output_model.model_validate(payload)
            output = validated.model_dump(mode="json")
            self._last_success[skill_name] = output
            return SkillRunResult(
                skill_name=skill_name,
                skill_version=definition.version,
                model_version=self.model_name,
                status="succeeded",
                output=output,
            )
        except Exception as exc:
            return SkillRunResult(
                skill_name=skill_name,
                skill_version=definition.version,
                model_version=self.model_name,
                status="failed",
                output={},
                error=str(exc),
                previous_output=self._last_success.get(skill_name),
            )
