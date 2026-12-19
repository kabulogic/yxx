from dataclasses import dataclass

from sqlalchemy.orm import Session

from feishu_ops.persistence.repositories import OperatorPermissionRepository


class ToolAuthorizationError(PermissionError):
    """Raised when a Tool request has no valid operator permission."""


@dataclass(frozen=True, slots=True)
class ToolContext:
    tenant_key: str
    operator_id: str
    run_id: str
    team_id: str | None = None


class ToolAuthorization:
    def __init__(self, permissions: OperatorPermissionRepository) -> None:
        self.permissions = permissions

    @classmethod
    def from_session(cls, session: Session) -> "ToolAuthorization":
        return cls(OperatorPermissionRepository(session))

    def require(self, context: ToolContext, dataset: str, action: str) -> None:
        if not context.operator_id:
            raise ToolAuthorizationError("operator_id is required")
        allowed = self.permissions.authorize(
            tenant_key=context.tenant_key,
            operator_id=context.operator_id,
            dataset=dataset,
            action=action,
            team_id=context.team_id,
        )
        if not allowed:
            raise ToolAuthorizationError(
                f"permission denied for operator {context.operator_id} "
                f"on dataset {dataset} with action {action}"
            )
