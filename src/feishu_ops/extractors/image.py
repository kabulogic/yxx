import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from feishu_ops.extractors.contracts import ExtractionIssue
from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.storage.object_store import StoredAsset


class VisionField(BaseModel):
    value: Any
    confidence: float = Field(ge=0, le=1)
    evidence_text: str = ""
    bbox: list[int] | None = None
    validation_status: str = "pending"


class VisionPayload(BaseModel):
    fields: dict[str, VisionField]
    warnings: list[str] = []


@dataclass(frozen=True, slots=True)
class ImageExtractionResult:
    source_asset_id: str
    fields: dict[str, VisionField]
    warnings: list[ExtractionIssue]


class VisionExtractor:
    def __init__(self, model_gateway: ModelGateway, confidence_threshold: float = 0.85) -> None:
        self.model_gateway = model_gateway
        self.confidence_threshold = confidence_threshold

    async def extract(self, asset: StoredAsset) -> ImageExtractionResult:
        if not asset.local_path:
            raise ValueError("image asset has no local path")
        path = Path(asset.local_path)
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        content_type = asset.content_type or "image/png"
        image_uri = f"data:{content_type};base64,{encoded}"
        payload = await self.model_gateway.generate_json(
            self._prompt(),
            image_uri,
            VisionPayload.model_json_schema(),
        )
        parsed = VisionPayload.model_validate(payload)
        fields: dict[str, VisionField] = {}
        for name, field in parsed.fields.items():
            status = "passed" if field.confidence >= self.confidence_threshold else "needs_confirmation"
            fields[name] = field.model_copy(update={"validation_status": status})
        warnings = [ExtractionIssue("MODEL_WARNING", warning) for warning in parsed.warnings]
        return ImageExtractionResult(
            source_asset_id=asset.resource_key,
            fields=fields,
            warnings=warnings,
        )

    @staticmethod
    def _prompt() -> str:
        return (
            "读取这张运营截图并输出 JSON。提取 fan_level、fan_change、anniversary、"
            "room_traffic、member_contribution、entry_channel 等可见字段。每个字段必须包含 "
            "value、confidence、evidence_text，数字必须保留原始正负号。无法确认的字段不要猜测。"
        )
