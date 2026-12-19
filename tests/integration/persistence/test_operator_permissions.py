from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import pytest

from feishu_ops.persistence.models import Base
from feishu_ops.persistence.repositories import OperatorPermissionRepository
from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext


def session_factory():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def factory() -> Session:
        return Session(engine)

    return factory


def test_permission_is_limited_to_operator_dataset_and_team() -> None:
    factory = session_factory()
    with factory() as session:
        repository = OperatorPermissionRepository(session)
        repository.grant(
            tenant_key="tenant-1",
            operator_id="ou-1",
            role="operator",
            dataset="session_metrics",
            actions=["read", "analyze"],
            team_scope=["team-1"],
        )

        assert repository.authorize("tenant-1", "ou-1", "session_metrics", "read", "team-1")
        assert not repository.authorize("tenant-1", "ou-1", "session_metrics", "write", "team-1")
        assert not repository.authorize("tenant-1", "ou-1", "session_metrics", "read", "team-2")
        assert not repository.authorize("tenant-1", "ou-2", "session_metrics", "read", "team-1")


def test_tool_authorization_rejects_missing_or_unauthorized_operator() -> None:
    factory = session_factory()
    with factory() as session:
        repository = OperatorPermissionRepository(session)
        repository.grant(
            tenant_key="tenant-1",
            operator_id="ou-1",
            role="operator",
            dataset="session_metrics",
            actions=["read"],
            team_scope=["team-1"],
        )
        authorization = ToolAuthorization(repository)

        authorization.require(
            ToolContext("tenant-1", "ou-1", "run-1", "team-1"),
            "session_metrics",
            "read",
        )

        with pytest.raises(ToolAuthorizationError, match="operator_id is required"):
            authorization.require(ToolContext("tenant-1", "", "run-1", "team-1"), "session_metrics", "read")

        with pytest.raises(ToolAuthorizationError, match="permission denied"):
            authorization.require(
                ToolContext("tenant-1", "ou-1", "run-1", "team-2"),
                "session_metrics",
                "read",
            )
