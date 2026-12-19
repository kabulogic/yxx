import httpx
import pytest

from feishu_ops.api.agent_runtime import create_agent_router


class FakePiClient:
    async def run(self, request):
        return {"run_id": request["run_id"], "status": "completed", "text": "已收到"}


@pytest.mark.asyncio
async def test_agent_runtime_route_forwards_operator_and_request_to_pi() -> None:
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(create_agent_router(FakePiClient()))
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/internal/agent/run",
            json={
                "run_id": "run-1",
                "operator_id": "ou-1",
                "tenant_key": "tenant-1",
                "conversation_id": "tenant-1:p2p:ou-1",
                "message": "你好",
            },
        )

    assert response.status_code == 200
    assert response.json() == {"run_id": "run-1", "status": "completed", "text": "已收到"}


@pytest.mark.asyncio
async def test_agent_runtime_route_rejects_missing_operator_id() -> None:
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(create_agent_router(FakePiClient()))
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/internal/agent/run",
            json={"run_id": "run-1", "tenant_key": "tenant-1", "message": "你好"},
        )

    assert response.status_code == 400
