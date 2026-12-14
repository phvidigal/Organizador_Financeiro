"""Disparo e acompanhamento da categorização (palpite da Pluggy + regras)."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import get_tenant_session, resolve_tenant_id
from app.models.enums import CategorizationStatus, CategorySource
from app.models.transaction import Transaction
from app.schemas.categorization import (
    CategorizationOutcomeRead,
    CategorizationResetRead,
    CategorizationStatusRead,
    QueueCountsRead,
)
from app.services.categorization import runner
from app.services.categorization.store import reset_categorization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/categorization", tags=["categorization"])


async def _queue_counts(session: AsyncSession) -> QueueCountsRead:
    """Fila por status. Uma consulta só, agrupada."""
    result = await session.execute(
        select(Transaction.categorization_status, func.count())
        .where(Transaction.deleted_at.is_(None))
        .group_by(Transaction.categorization_status)
    )
    counts = {row[0]: row[1] for row in result}
    return QueueCountsRead(
        pending=counts.get(CategorizationStatus.PENDING.value, 0),
        categorized=counts.get(CategorizationStatus.CATEGORIZED.value, 0),
        needs_review=counts.get(CategorizationStatus.NEEDS_REVIEW.value, 0),
        failed=counts.get(CategorizationStatus.FAILED.value, 0),
    )


async def _status(session: AsyncSession, tenant_id: uuid.UUID) -> CategorizationStatusRead:
    outcome = runner.last_outcome(tenant_id)
    return CategorizationStatusRead(
        tenant_id=tenant_id,
        running=runner.is_running(tenant_id),
        queue=await _queue_counts(session),
        last_outcome=(
            CategorizationOutcomeRead(
                status=outcome.status,
                started_at=outcome.started_at,
                finished_at=outcome.finished_at,
                processed=outcome.processed,
                categorized=outcome.categorized,
                needs_review=outcome.needs_review,
                failed=outcome.failed,
                by_rule=outcome.by_rule,
                returned_to_queue=outcome.returned_to_queue,
                error=outcome.error,
                warnings=outcome.warnings,
            )
            if outcome is not None
            else None
        ),
    )


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def start_categorization(
    response: Response,
    limit: int | None = Query(
        None,
        ge=1,
        description="máximo de transações decididas pela Pluggy nesta execução",
    ),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
) -> CategorizationStatusRead:
    """Dispara a categorização e devolve **202** imediatamente.

    A execução em si é rápida — não há chamada externa: a categoria da Pluggy já
    veio no sync —, mas continua em background pelo mesmo desenho do sync, e a
    resposta já traz a fila para a tela.

    Não há throttle por tempo: aqui não se consome cota de terceiro, e um segundo
    disparo é recusado pelo lock com **409**.
    """
    started = runner.schedule_categorization(tenant_id=tenant_id, limit=limit)
    if not started:
        response.status_code = status.HTTP_409_CONFLICT
        logger.info("categorização do tenant %s já estava em andamento", tenant_id)

    return await _status(session, tenant_id)


@router.get("/status", response_model=CategorizationStatusRead)
async def get_categorization_status(
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
    session: AsyncSession = Depends(get_tenant_session),
) -> CategorizationStatusRead:
    """Estado da categorização. É este o endpoint que a interface põe em polling."""
    return await _status(session, tenant_id)


@router.post("/reset", response_model=CategorizationResetRead)
async def reset(
    source: CategorySource = Query(
        CategorySource.PLUGGY,
        description="origem cujas decisões voltam para a fila; LLM reprocessa pela "
        "Pluggy o que o modelo antigo decidiu",
    ),
    session: AsyncSession = Depends(get_tenant_session),
) -> CategorizationResetRead:
    """Devolve à fila as transações decididas por uma origem.

    Existe para a iteração do de/para: mudou a tradução, reseta e roda de novo. Sem
    isto, a única forma de reprocessar seria um `UPDATE` na mão — e quem o escreve
    esquece de reverter o `kind`, deixando um Pix marcado como TRANSFER apontando
    para categoria nenhuma.

    `MANUAL` é recusado: a correção do usuário é a única medida do acerto da Pluggy
    e a base das regras. Nenhum caminho do sistema pode apagá-la.
    """
    try:
        affected = await reset_categorization(session, source=source)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None

    return CategorizationResetRead(source=source.value, transactions_reset=affected)
