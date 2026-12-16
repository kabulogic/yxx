from dataclasses import dataclass, replace
from datetime import date

from feishu_ops.domain.enums import (
    ALLOWED_BATCH_TRANSITIONS,
    BatchStatus,
    InvalidTransitionError,
)


@dataclass(frozen=True, slots=True)
class Batch:
    batch_id: str
    tenant_key: str
    chat_id: str
    report_date: date
    status: BatchStatus = BatchStatus.COLLECTING

    def transition(self, new_status: BatchStatus) -> "Batch":
        allowed = ALLOWED_BATCH_TRANSITIONS[self.status]
        if new_status not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition batch {self.batch_id} from "
                f"{self.status.value} to {new_status.value}"
            )
        return replace(self, status=new_status)
