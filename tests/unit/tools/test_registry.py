import pytest

from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext
from feishu_ops.tools.registry import ToolDefinition, ToolRegistry


class FakePermissionRepository(OperatorPermissionRepository):
    def __init__(self) -> None:
        pass

    def authorize(self, tenant_key, operator_id, dataset, action, team_id=None):
        return tenant_key == "tenant-1" and operator_id == "ou-1" and action == "analyze"


def test_registry_requires_operator_id_and_checks_tool_permission() -> None:
    registry = ToolRegistry(ToolAuthorization(FakePermissionRepository()))
    registry.register(
        ToolDefinition(
            name="understand_artifact",
            dataset="artifact",
            action="analyze",
            handler=lambda payload, context: {"artifact_id": payload["artifact_id"]},
        )
    )
    context = ToolContext("tenant-1", "ou-1", "run-1")

    assert registry.invoke(
        "understand_artifact",
        {"operator_id": "ou-1", "artifact_id": "artifact-1"},
        context,
    ) == {"artifact_id": "artifact-1"}

    with pytest.raises(ToolAuthorizationError, match="operator_id is required"):
        registry.invoke("understand_artifact", {"artifact_id": "artifact-1"}, context)

    with pytest.raises(ToolAuthorizationError, match="does not match"):
        registry.invoke(
            "understand_artifact",
            {"operator_id": "ou-2", "artifact_id": "artifact-1"},
            context,
        )
