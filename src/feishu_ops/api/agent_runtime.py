from collections.abc import Mapping
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException


class PiAgentClient(Protocol):
    async def run(self, request: Mapping[str, Any]) -> dict[str, Any]:
        ...


def create_agent_router(pi_client: PiAgentClient) -> APIRouter:
    router = APIRouter()

    @router.post("/internal/agent/run")
    async def run_agent(payload: dict[str, Any]) -> dict[str, Any]:
        if {"attachment_input", "business_analysis", "chat_query_context"} & payload.keys():
            raise HTTPException(status_code=400, detail="Business input must come from the Feishu worker")
        operator_id = payload.get("operator_id")
        if not isinstance(operator_id, str) or not operator_id:
            raise HTTPException(status_code=400, detail="operator_id is required")
        try:
            result = await pi_client.run(payload)
        except Exception as exc:
            raise HTTPException(status_code=502, detail="Pi Agent Service unavailable") from exc
        return result

    return router
