from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class ExecutiveReport(BaseModel):
    summary: str
    highlights: list[str]
    recommendations: list[str]


class AccountDiagnosisItem(BaseModel):
    account_id: str
    problem: str
    evidence: list[str]
    actions: list[str]
    owner: str | None = None
    expected_metric: str | None = None


class AccountDiagnosisOutput(BaseModel):
    diagnoses: list[AccountDiagnosisItem]


class RetentionTaskItem(BaseModel):
    subject_id: str
    risk_level: str = Field(pattern="^(low|medium|high|critical)$")
    reason: str
    script: str
    prohibited: list[str]
    due_at: str | None = None


class RetentionOutput(BaseModel):
    tasks: list[RetentionTaskItem]


class AlertCandidateItem(BaseModel):
    subject_id: str
    risk_level: str = Field(pattern="^(low|medium|high|critical)$")
    violation_type: str
    evidence: list[str]
    action: str
    owner: str | None = None
    due_at: str | None = None
    realtime: bool = False


class ViolationOutput(BaseModel):
    alerts: list[AlertCandidateItem]


class MarkdownSkillOutput(BaseModel):
    """Markdown 技能的通用 JSON 输出。

    业务技能文档规定了输出内容，但没有要求所有技能使用同一种字段结构。
    允许模型返回任意 JSON 对象，同时仍然保证顶层结果是对象。
    """

    model_config = ConfigDict(extra="allow")


OutputModel = TypeVar("OutputModel", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    name: str
    version: str
    output_model: type[BaseModel]
    prompt_prefix: str
    title: str = ""
    source_path: str | None = None


@dataclass(frozen=True, slots=True)
class SkillRunResult:
    skill_name: str
    skill_version: str
    model_version: str
    status: str
    output: dict[str, Any]
    error: str | None = None
    previous_output: dict[str, Any] | None = None
