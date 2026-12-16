import base64
import json

import httpx
import pytest

from feishu_ops.config import Settings
from feishu_ops.domain.enums import FileType
from feishu_ops.extractors.image import VisionExtractor
from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.storage.object_store import StoredAsset


def make_asset(tmp_path) -> StoredAsset:
    path = tmp_path / "screenshot.png"
    path.write_bytes(b"fake-image")
    return StoredAsset(
        resource_key="image-key",
        file_name=path.name,
        file_type=FileType.SCREENSHOT,
        file_hash="hash-1",
        object_key="assets/screenshot.png",
        content_type="image/png",
        size_bytes=path.stat().st_size,
        local_path=str(path),
    )


def model_client(payload: dict) -> httpx.AsyncClient:
    async def handler(request: httpx.Request) -> httpx.Response:
        request_payload = json.loads(request.content)
        content = request_payload["messages"][1]["content"]
        assert any(item.get("type") == "image_url" for item in content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
            request=request,
        )

    return httpx.AsyncClient(
        base_url="https://api.siliconflow.cn/v1",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_low_confidence_field_requires_confirmation(tmp_path) -> None:
    client = model_client(
        {
            "fields": {
                "fan_change": {
                    "value": -18,
                    "confidence": 0.5,
                    "evidence_text": "-18",
                }
            },
            "warnings": [],
        }
    )
    gateway = ModelGateway(Settings(model_base_url="https://api.siliconflow.cn/v1"), client=client)

    result = await VisionExtractor(gateway, confidence_threshold=0.85).extract(make_asset(tmp_path))

    assert result.fields["fan_change"].validation_status == "needs_confirmation"
    await client.aclose()


@pytest.mark.asyncio
async def test_high_risk_number_keeps_evidence(tmp_path) -> None:
    client = model_client(
        {
            "fields": {
                "fan_change": {
                    "value": -18,
                    "confidence": 0.95,
                    "evidence_text": "较昨日 -18",
                    "bbox": [10, 20, 30, 40],
                }
            },
            "warnings": [],
        }
    )
    gateway = ModelGateway(Settings(model_base_url="https://api.siliconflow.cn/v1"), client=client)

    result = await VisionExtractor(gateway, confidence_threshold=0.85).extract(make_asset(tmp_path))

    field = result.fields["fan_change"]
    assert field.validation_status == "passed"
    assert field.evidence_text == "较昨日 -18"
    assert field.bbox == [10, 20, 30, 40]
    await client.aclose()
