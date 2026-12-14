"""Orquestração da categorização.

Três passos, na ordem da precedência, sobre a fila `PENDING` do tenant:

1. **evidência de conta própria** (`counterparty_is_holder`), sobre o histórico
   inteiro;
2. **regras do titular**, sobre o que ainda não tem decisão;
3. **palpite da Pluggy**, traduzido pelo de/para, sobre o que sobrou
   (`decide.decide`).

Não há chamada externa: a categoria da Pluggy já veio no sync e está gravada em
`transactions.pluggy_category_name`. Por isso o job é rápido e cabe numa unidade de
trabalho por página — e é retomável do mesmo jeito que antes: a fila é definida por
`categorization_status`, e o que foi gravado fica gravado.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantSessionScope, tenant_session
from app.models.enums import CategorizationStatus
from app.models.transaction import Transaction
from app.services.categorization.catalog import (
    OWN_TRANSFER_LABEL,
    CategoryCatalog,
    load_catalog,
)
from app.services.categorization.decide import Decision, decide
from app.services.categorization.rules import apply_rules, load_active_rules
from app.services.categorization.store import apply_decision, apply_own_transfer_evidence

logger = logging.getLogger(__name__)

# Linhas lidas e gravadas por unidade de trabalho. Uma queda no meio preserva as
# páginas anteriores, e nenhuma transação de banco segura milhares de linhas.
_PAGE_SIZE = 200

CategorizationStatusLiteral = Literal["SUCCESS", "PARTIAL", "FAILED"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class CategorizationOutcome:
    """Resumo de uma execução. Vive em memória; o durável está em `transactions`."""

    tenant_id: uuid.UUID
    started_at: datetime
    status: CategorizationStatusLiteral = "SUCCESS"
    finished_at: datetime | None = None
    # Linhas decididas pelo palpite da Pluggy nesta execução; é o que `limit` limita.
    processed: int = 0
    categorized: int = 0
    needs_review: int = 0
    failed: int = 0
    # Decididas antes da Pluggy: pela evidência de conta própria ou por uma regra
    # do titular.
    by_rule: int = 0
    # Linhas que a regra de conta própria tinha decidido e voltaram para a fila
    # porque a evidência sumiu.
    returned_to_queue: int = 0
    error: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PendingRow:
    """O que `decide` precisa saber de uma linha da fila. Sem ORM, de propósito."""

    id: uuid.UUID
    amount: Decimal
    pluggy_category_name: str | None
    counterparty_is_holder: bool | None


async def categorize_pending(
    *,
    tenant_id: uuid.UUID,
    session_scope: TenantSessionScope = tenant_session,
    limit: int | None = None,
    now: Callable[[], datetime] = _utcnow,
) -> CategorizationOutcome:
    """Consome a fila `PENDING` do tenant.

    `session_scope` e `now` são injetáveis pelo mesmo motivo do sync: `tenant_session`
    está preso ao `SessionLocal` de produção, e o teste precisa do banco de teste.

    Nunca levanta. Quem chama é uma task de background, e exceção que escapa dali só
    aparece como "Task exception was never retrieved", possivelmente minutos depois
    e sem contexto.
    """
    outcome = CategorizationOutcome(tenant_id=tenant_id, started_at=now())
    phase = "carregar catálogo"

    try:
        async with session_scope(tenant_id) as session:
            catalog = await load_catalog(session)

        if not catalog:
            outcome.status = "PARTIAL"
            outcome.warnings.append("tenant sem categorias ativas; nada a categorizar")
            outcome.finished_at = now()
            return outcome

        phase = "aplicar regras"
        async with session_scope(tenant_id) as session:
            await _apply_rules(session, catalog=catalog, outcome=outcome, now=now())

        # Fusível contra laço infinito: se uma escrita não pegar, a mesma linha
        # voltaria na próxima página e o job giraria para sempre.
        attempted_ids: set[uuid.UUID] = set()

        while limit is None or outcome.processed < limit:
            phase = "ler a fila"
            remaining = None if limit is None else limit - outcome.processed
            page_size = _PAGE_SIZE if remaining is None else min(_PAGE_SIZE, remaining)

            async with session_scope(tenant_id) as session:
                page = await _next_page(session, page_size=page_size)
                if not page:
                    break
                if attempted_ids.issuperset(row.id for row in page):
                    outcome.status = "PARTIAL"
                    outcome.warnings.append(
                        "a fila devolveu apenas transações já processadas; execução interrompida"
                    )
                    logger.error("fila de categorização não avança; interrompendo")
                    break

                for row in page:
                    attempted_ids.add(row.id)
                    phase = f"categorizar {row.id}"
                    try:
                        decision = decide(
                            pluggy_category=row.pluggy_category_name,
                            amount=row.amount,
                            catalog=catalog,
                            counterparty_is_holder=row.counterparty_is_holder,
                        )
                    except Exception as exc:  # noqa: BLE001 - uma linha ruim não derruba o job
                        logger.exception("erro inesperado ao categorizar %s", row.id)
                        decision = Decision(
                            status=CategorizationStatus.FAILED, reason=str(exc)[:200]
                        )

                    await apply_decision(
                        session, transaction_id=row.id, decision=decision, now=now()
                    )
                    outcome.processed += 1
                    _count(outcome, decision)

        if outcome.failed:
            outcome.status = "PARTIAL"
        outcome.finished_at = now()
        return outcome

    except Exception as exc:  # noqa: BLE001 - a task de background não pode explodir
        logger.exception("categorização do tenant %s falhou em '%s'", tenant_id, phase)
        outcome.status = "FAILED"
        outcome.error = {
            "phase": phase,
            "type": type(exc).__name__,
            "message": str(exc)[:500],
            "at": now().isoformat(),
        }
        outcome.finished_at = now()
        return outcome


async def _apply_rules(
    session: AsyncSession,
    *,
    catalog: CategoryCatalog,
    outcome: CategorizationOutcome,
    now: datetime,
) -> None:
    """O passo de regras, na ordem da precedência.

    1. **Evidência de conta própria**, sobre o histórico inteiro e não só a fila:
       corrige também o que a Pluggy ou o LLM decidiram antes de a evidência
       existir. Devolve à fila o que perdeu a evidência.
    2. **Regras do titular**, só sobre o que ainda não tem decisão. A regra nova já
       foi aplicada ao histórico quando foi criada (`PATCH /transactions/{id}`).

    O que sobrar `PENDING` segue para o palpite da Pluggy.
    """
    own = catalog.own_transfer
    if own is None:
        outcome.warnings.append(
            f"categoria {OWN_TRANSFER_LABEL!r} não encontrada; "
            "transferência entre contas próprias não será reconhecida"
        )
    else:
        promoted, demoted = await apply_own_transfer_evidence(session, category=own, now=now)
        outcome.by_rule += promoted
        outcome.returned_to_queue += demoted

    outcome.by_rule += await apply_rules(
        session,
        rules=await load_active_rules(session),
        catalog=catalog,
        include_automatic=False,
        now=now,
    )


def _count(outcome: CategorizationOutcome, decision: Decision) -> None:
    if decision.status == CategorizationStatus.CATEGORIZED:
        outcome.categorized += 1
    elif decision.status == CategorizationStatus.NEEDS_REVIEW:
        outcome.needs_review += 1
    elif decision.status == CategorizationStatus.FAILED:
        outcome.failed += 1


async def _next_page(session: AsyncSession, *, page_size: int) -> list[PendingRow]:
    """Próxima página da fila.

    `ORDER BY date DESC` casa com `ix_transactions_pending`, que é parcial
    (`WHERE categorization_status = 'PENDING'`) e encolhe conforme o backlog é
    processado. O mais recente primeiro é o que o usuário vê primeiro na tela.
    """
    result = await session.execute(
        select(
            Transaction.id,
            Transaction.amount,
            Transaction.pluggy_category_name,
            Transaction.counterparty_is_holder,
        )
        .where(
            Transaction.categorization_status == CategorizationStatus.PENDING.value,
            Transaction.deleted_at.is_(None),
        )
        .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        .limit(page_size)
    )
    return [
        PendingRow(
            id=row.id,
            amount=row.amount,
            pluggy_category_name=row.pluggy_category_name,
            counterparty_is_holder=row.counterparty_is_holder,
        )
        for row in result
    ]


__all__ = ["CategorizationOutcome", "categorize_pending"]
