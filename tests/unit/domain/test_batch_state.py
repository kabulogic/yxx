from datetime import date

import pytest

from feishu_ops.domain.enums import BatchStatus, InvalidTransitionError
from feishu_ops.domain.models import Batch


def test_batch_transition_rejects_invalid_edge() -> None:
    batch = Batch(
        batch_id="batch-1",
        tenant_key="tenant-1",
        chat_id="chat-1",
        report_date=date(2026, 12, 15),
    )

    with pytest.raises(InvalidTransitionError):
        batch.transition(BatchStatus.COMPLETED)


def test_batch_transition_accepts_collecting_to_ready() -> None:
    batch = Batch(
        batch_id="batch-1",
        tenant_key="tenant-1",
        chat_id="chat-1",
        report_date=date(2026, 12, 15),
    )

    ready = batch.transition(BatchStatus.READY)

    assert ready.status is BatchStatus.READY
    assert batch.status is BatchStatus.COLLECTING
