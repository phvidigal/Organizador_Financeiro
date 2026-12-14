"""Coleta agendada: o backend relê as conexões na Pluggy sozinho.

É o que deixa o app útil com o computador do titular desligado — hospedado, ninguém
aperta "Sincronizar". Ligado por `SYNC_INTERVAL_HOURS` (0, o padrão, desliga).

Sem cron nem worker, no molde de `pluggy/runner.py`: uma task no lifespan que
acorda de tempos em tempos e **reusa o caminho do botão** — a mesma reserva em
`last_synced_at` e o mesmo `runner.schedule_sync`, com seu lock por conexão. Não
há um segundo jeito de sincronizar para divergir do primeiro.

A Pluggy coleta do banco a cada ~24h (`next_auto_sync_at`); reler mais que algumas
vezes por dia só repete o mesmo conteúdo.

Mesma limitação do runner: o agendamento é **por processo**. Com
`uvicorn --workers > 1`, cada worker teria o seu — inofensivo pelo upsert e pela
reserva em `last_synced_at`, mas sem ganho nenhum.
"""

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.core.db import SessionLocal
from app.core.tenancy import TenantSessionScope, tenant_session
from app.models.bank_connection import BankConnection
from app.services.pluggy import runner
from app.services.pluggy.client import PluggyClient

logger = logging.getLogger(__name__)

# Espera antes da primeira volta. Curta, porque a reserva em `last_synced_at` já
# impede que um backend reiniciando em loop dispare um sync a cada boot.
FIRST_RUN_DELAY = timedelta(seconds=30)

# Folga na comparação com o intervalo: sem ela, uma volta que acordasse um segundo
# antes do aniversário do último sync o pularia, e a conexão esperaria o dobro.
_SLACK = 0.9


async def _tenant_ids() -> list[uuid.UUID]:
    """`tenants` não tem RLS (não tem `tenant_id`): é a única leitura sem escopo."""
    async with SessionLocal() as session:
        rows = await session.execute(text("SELECT id FROM tenants WHERE deleted_at IS NULL"))
        return [row[0] for row in rows]


async def reserve_due_connections(
    tenant_id: uuid.UUID,
    *,
    interval: timedelta,
    now: datetime,
    session_scope: TenantSessionScope = tenant_session,
) -> list[uuid.UUID]:
    """Conexões vencidas deste tenant, já reservadas.

    Grava `last_synced_at = now` na mesma transação do `FOR UPDATE`, como o
    `POST /connections/{id}/sync`: é isso que impede o botão e o agendamento de
    dispararem a mesma conexão ao mesmo tempo, e que faz a reserva sobreviver a um
    reinício do processo. `SKIP LOCKED`: se o botão estiver segurando a linha, a
    volta a pula em vez de esperar.
    """
    due_before = now - interval * _SLACK
    async with session_scope(tenant_id) as session:
        connections = list(
            await session.scalars(
                select(BankConnection)
                .where(
                    BankConnection.deleted_at.is_(None),
                    (BankConnection.last_synced_at.is_(None))
                    | (BankConnection.last_synced_at <= due_before),
                )
                .order_by(BankConnection.created_at)
                .with_for_update(skip_locked=True)
            )
        )
        for connection in connections:
            connection.last_synced_at = now
        return [connection.id for connection in connections]


async def run_once(
    *,
    interval: timedelta,
    client: PluggyClient,
    on_success: runner.SyncCallback | None,
    session_scope: TenantSessionScope = tenant_session,
    tenant_ids: list[uuid.UUID] | None = None,
    now: datetime | None = None,
) -> int:
    """Uma volta. Devolve quantos syncs foram agendados."""
    now = now or datetime.now(UTC)
    started = 0
    for tenant_id in tenant_ids if tenant_ids is not None else await _tenant_ids():
        for connection_id in await reserve_due_connections(
            tenant_id, interval=interval, now=now, session_scope=session_scope
        ):
            if runner.schedule_sync(
                tenant_id=tenant_id,
                connection_id=connection_id,
                client=client,
                session_scope=session_scope,
                on_success=on_success,
            ):
                started += 1
    return started


async def _loop(
    *,
    interval: timedelta,
    client_factory: Callable[[], PluggyClient],
    on_success: runner.SyncCallback | None,
) -> None:
    await asyncio.sleep(FIRST_RUN_DELAY.total_seconds())
    # Acorda mais vezes que o intervalo: a conexão vence pelo `last_synced_at`
    # dela, e um sync manual no meio empurra o próximo automático para depois.
    tick = min(interval, timedelta(hours=1)).total_seconds()
    while True:
        try:
            started = await run_once(
                interval=interval, client=client_factory(), on_success=on_success
            )
            if started:
                logger.info("coleta agendada: %d sync(s) iniciado(s)", started)
        except Exception:
            # Banco fora do ar, por exemplo. A próxima volta tenta de novo; deixar a
            # exceção subir mataria o agendamento até o próximo restart, sem aviso.
            logger.exception("coleta agendada falhou; tenta de novo em %d s", tick)
        await asyncio.sleep(tick)


_task: asyncio.Task[None] | None = None


def start_sync_schedule(
    *,
    interval: timedelta,
    client_factory: Callable[[], PluggyClient],
    on_success: runner.SyncCallback | None = None,
) -> None:
    """Chamado pelo lifespan. Referência forte em `_task`, como no runner."""
    global _task
    if _task is not None and not _task.done():
        return
    _task = asyncio.create_task(
        _loop(interval=interval, client_factory=client_factory, on_success=on_success),
        name="pluggy-sync-schedule",
    )
    logger.info("coleta agendada a cada %s", interval)


async def stop_sync_schedule() -> None:
    global _task
    if _task is None:
        return
    _task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await _task
    _task = None
