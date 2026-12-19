import hashlib
import json
import re
from pathlib import Path
from typing import Any, ClassVar

from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.skills.account_diagnosis import definition as account_diagnosis
from feishu_ops.skills.contracts import MarkdownSkillOutput, SkillDefinition, SkillRunResult
from feishu_ops.skills.executive_report import definition as executive_report
from feishu_ops.skills.fan_retention import definition as fan_retention
from feishu_ops.skills.violation_tracking import definition as violation_tracking
from feishu_ops.validation.rules import ValidationReport


class UnvalidatedAnalysisError(ValueError):
    """Raised when a Skill receives data without a successful validation report."""


class SkillRunner:
    # 旧版技能定义保留给已有调用方。新的业务技能从 docs/markdown 加载。
    legacy_definitions: ClassVar[dict[str, SkillDefinition]] = {
        item.name: item
        for item in (executive_report, account_diagnosis, fan_retention, violation_tracking)
    }

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_name: str = "",
        skills_path: str | Path | None = None,
    ) -> None:
        self.model_gateway = model_gateway
        self.model_name = model_name
        self._last_success: dict[str, dict[str, Any]] = {}
        self.skills_path = self._resolve_skills_path(skills_path)
        self.markdown_definitions = self.load_markdown_definitions(self.skills_path)
        self.definitions = {**self.legacy_definitions, **self.markdown_definitions}

    @staticmethod
    def _default_skills_path() -> Path:
        return Path(__file__).resolve().parents[3] / "docs" / "markdown"

    @classmethod
    def _resolve_skills_path(cls, skills_path: str | Path | None) -> Path:
        if skills_path is None or not str(skills_path).strip():
            return cls._default_skills_path()
        configured = Path(skills_path)
        if configured.is_absolute() or configured.is_dir():
            return configured
        repository_path = cls._default_skills_path().parent.parent / configured
        return repository_path if repository_path.is_dir() else configured

    @staticmethod
    def load_markdown_definitions(path: str | Path) -> dict[str, SkillDefinition]:
        """读取业务技能文档，文档内容会原样作为模型提示词的一部分。"""

        skill_path = Path(path)
        if not skill_path.is_dir():
            return {}

        definitions: dict[str, SkillDefinition] = {}
        for document in sorted(skill_path.glob("*.md")):
            content = document.read_text(encoding="utf-8").strip()
            match = re.search(r"^#\s*SKILL-(\d+)\s*[：:]\s*(.+?)\s*$", content, re.MULTILINE)
            if match is None:
                continue
            number, title = match.groups()
            name = f"skill_{int(number):02d}"
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
            definitions[name] = SkillDefinition(
                name=name,
                version=f"markdown-{digest}",
                output_model=MarkdownSkillOutput,
                prompt_prefix=(
                    "请严格按照以下 AI 运营技能文档执行。文档中的触发条件、阈值、"
                    "输出要求和禁忌红线均适用。只返回一个合法 JSON 对象，字段可根据该技能的"
                    "任务自由组织，但必须覆盖文档要求的结果。\n\n"
                    f"{content}"
                ),
                title=f"SKILL-{int(number):02d}：{title}",
                source_path=str(document),
            )
        return definitions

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
        except Exception as exc:  # noqa: BLE001 - Skill failures are returned to callers
            return SkillRunResult(
                skill_name=skill_name,
                skill_version=definition.version,
                model_version=self.model_name,
                status="failed",
                output={},
                error=str(exc),
                previous_output=self._last_success.get(skill_name),
            )
