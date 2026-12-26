"""Film runs: advance one run's FilmGraph (orchestration queue; P07, ADR 0014).

Each ``phimai.orchestration.advance_run`` operation advances one run: its first segment, a
recovery after a crash, or a resume with one owner decision. ``RunAdvancer`` holds the run's
fenced lease, so only one graph invocation runs per run.

The planning model is the deterministic mock in ``PHIMAI_PROVIDER_MODE=mock``. A real language
model needs owner approval (provider, terms and cost) and the budget gateway; until then any
other mode fails closed.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from celery import shared_task

from phimai.agents.director import Director
from phimai.agents.mock import MockPlanningModel
from phimai.agents.ports import PlanningModel
from phimai.agents.verifier import Verifier
from phimai.billing.factory import build_billing_service
from phimai.core.config import ProviderMode, Settings, get_settings
from phimai.core.errors import ProviderNotEnabledError
from phimai.execution.contracts import TaskEnvelope
from phimai.execution.jobs import OperationContext, OperationRunner, PermanentFailure, RunOutcome
from phimai.execution.task_names import ORCHESTRATION_ADVANCE_RUN
from phimai.memory.writer import MemoryWriter
from phimai.orchestration.graph import FilmDeps
from phimai.orchestration.runs import RunAdvancer
from phimai.persistence.database import create_task_db_engine
from phimai.security.content_policy import BasicContentPolicy
from phimai.security.gateway import ZeroCostGate
from phimai_worker.tasks.memory import memory_reader

logger = logging.getLogger("phimai_worker.orchestration")


def planning_model(settings: Settings) -> PlanningModel:
    if settings.provider_mode is ProviderMode.MOCK:
        return MockPlanningModel(ZeroCostGate())
    raise ProviderNotEnabledError("a real planning model needs owner approval (ADR 0014)")


def checkpoint_conninfo(settings: Settings) -> str:
    """The runtime role's libpq URL for the checkpointer (no SQLAlchemy driver prefix)."""
    return settings.database_url.get_secret_value().replace(
        "postgresql+psycopg://", "postgresql://", 1
    )


async def _advance(settings: Settings, envelope: TaskEnvelope) -> RunOutcome:
    engine = create_task_db_engine(settings)

    async def handle(context: OperationContext) -> None:
        try:
            model = planning_model(settings)
        except ProviderNotEnabledError:
            raise PermanentFailure("provider_not_enabled") from None
        async with memory_reader(settings, engine) as reader:
            deps = FilmDeps(
                engine=engine,
                director=Director(model, reader),
                verifier=Verifier(model),
                billing=build_billing_service(settings, engine),
                writer=MemoryWriter(engine),
                policy=BasicContentPolicy(),
            )
            result = await RunAdvancer(deps, checkpoint_conninfo(settings)).advance(context)
        logger.info(
            "film run advanced",
            extra={"fields": {"subject": str(context.subject_id), "result": result}},
        )

    try:
        return await OperationRunner(engine).run(envelope, handle)
    finally:
        await engine.dispose()


@shared_task(name=ORCHESTRATION_ADVANCE_RUN)
def advance_run(envelope: dict[str, Any]) -> str:
    parsed = TaskEnvelope.model_validate(envelope)
    if parsed.task_type != ORCHESTRATION_ADVANCE_RUN:
        raise ValueError("envelope does not match task")
    return asyncio.run(_advance(get_settings(), parsed)).value
