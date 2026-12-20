"""Payment reconciliation (maintenance queue; P06, ADR 0013).

``phimai.billing.reconcile_order`` asks the provider about one open order. A payment it reports
goes through the same verified, credit-once path as a callback. An unpaid order past its
expiry is closed. The relay queues these operations (``phimai_schedule_payment_reconciliation``),
so a lost callback is still credited, and an abandoned order still expires.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task

from phimai.billing.factory import build_billing_service
from phimai.core.config import Settings, get_settings
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import OperationContext, OperationRunner, RunOutcome
from phimai.execution.task_names import BILLING_RECONCILE_ORDER
from phimai.persistence.database import create_task_db_engine

logger = logging.getLogger("phimai_worker.billing")


async def _reconcile(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)
    billing = build_billing_service(settings, engine)

    async def handle(context: OperationContext) -> None:
        result = await billing.reconcile_order(context.owner_id, context.subject_id)
        logger.info(
            "payment order reconciled",
            extra={"fields": {"order_id": str(context.subject_id), "result": result}},
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


@shared_task(name=BILLING_RECONCILE_ORDER)
def reconcile_order(envelope: dict[str, Any]) -> str:
    parsed = TaskEnvelope.model_validate(envelope)
    if parsed.task_type != BILLING_RECONCILE_ORDER:
        raise ValueError("envelope does not match task")
    return asyncio.run(_reconcile(get_settings(), parsed)).value
