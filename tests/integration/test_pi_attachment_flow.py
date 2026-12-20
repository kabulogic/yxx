import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from feishu_ops.api.feishu_events import EventEnvelope
from feishu_ops.application.agent_attachments import AgentAttachmentService
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.persistence.models import AgentRunModel, ArtifactModel, Base, BatchModel
from feishu_ops.persistence.repositories import OperatorPermissionRepository


class LocalToken:
    async def get_token(self):
        return "test"


class RecordingPi:
    def __init__(self):
        self.requests = []

    async def run(self, payload):
        self.requests.append(payload)
        return {
            "run_id": payload["run_id"],
            "status": "completed",
            "text": '{"artifact_type":"session_list_csv","business_date":"2026-12-18"}',
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_uploaded_attachment_enters_pi_without_creating_a_batch(
    allowed, tmp_path: Path,
):
    engine = create_engine("sqlite+pysqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    if allowed:
        with sessions() as session:
            OperatorPermissionRepository(session).grant(
                "tenant-1", "ou-1", "operator", "artifact", ["analyze"],
            )

    requests = []

    def feishu(request):
        requests.append(request)
        if "/resources/" in request.url.path:
            return httpx.Response(
                200, content="直播开始时间,曝光人数\n2026/12/18 10:00,12\n".encode("gb18030"),
                headers={"content-type": "text/csv"},
            )
        return httpx.Response(200, json={"code": 0, "data": {"message_id": "reply"}})

    event = EventEnvelope(
        "event-1", "im.message.receive_v1", "app-1", "tenant-1", "om-1",
        "chat-1", "p2p", "file", json.dumps({"file_key": "file-1", "file_name": "export.csv"}),
        {}, sender_open_id="ou-1",
    )
    pi = RecordingPi()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(feishu), base_url="https://feishu.test",
    ) as client:
        service = AgentAttachmentService(sessions, FeishuClient(LocalToken(), client), pi, tmp_path)
        await service.handle(event)
        if allowed:
            await service.handle(event)

    with sessions() as session:
        assert session.scalar(select(BatchModel)) is None
        artifact = session.scalar(select(ArtifactModel))
        run = session.scalar(select(AgentRunModel))
        if allowed:
            assert artifact.artifact_type == "session_list_csv"
            assert artifact.business_date.isoformat() == "2026-12-18"
            assert run.status == "completed"
            assert "attachment_input" not in run.request_payload
        else:
            assert artifact is None
            assert run is None

    assert len(pi.requests) == int(allowed)
    if allowed:
        assert pi.requests[0]["attachment_input"]["tables"][0]["rows"][1][0] == "2026/12/18 10:00"
        assert len(requests) == 2
    else:
        assert len(requests) == 1
        assert "/resources/" not in requests[0].url.path
