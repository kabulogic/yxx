from dataclasses import dataclass, replace
from datetime import date

from feishu_ops.domain.enums import (
    ALLOWED_BATCH_TRANSITIONS,
    BatchStatus,
    InvalidTransitionError,
)


@dataclass(frozen=True, slots=True)
class AssetRecord:
    asset_id: int
    batch_id: str
    message_id: str
    resource_key: str
    file_name: str
    file_type: str
    file_hash: str
    object_key: str
    content_type: str | None
    size_bytes: int | None


@dataclass(frozen=True, slots=True)
class Batch:
    batch_id: str
    tenant_key: str
    chat_id: str
    report_date: date
    operator_open_id: str | None = None
    team_name: str | None = None
    team_source: str | None = None
    team_status: str = "pending"
    status: BatchStatus = BatchStatus.COLLECTING

    def transition(self, new_status: BatchStatus) -> "Batch":
        allowed = ALLOWED_BATCH_TRANSITIONS[self.status]
        if new_status not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition batch {self.batch_id} from "
                f"{self.status.value} to {new_status.value}"
            )
        return replace(self, status=new_status)
