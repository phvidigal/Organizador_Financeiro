"""Coleta agendada (`app/services/sync_schedule.py`), sob a conexão `app_user`.

O sync em si não roda aqui — está coberto em `test_pluggy_sync.py`. O que se testa
é a escolha de quem vence e a reserva em `last_synced_at`, que é o que impede o
agendamento e o botão de dispararem a mesma conexão juntos.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.services import sync_schedule
from app.services.pluggy import runner

pytestmark = pytest.mark.asyncio(loop_scope="session")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
INTERVAL = timedelta(hours=6)


async def make_connection(admin_session, tenant_id, *, last_synced_at, deleted=False):
    connection_id = uuid.uuid4()
    await admin_session.execute(
        text(
            "INSERT INTO bank_connections "
            "(id, tenant_id, pluggy_item_id, status, last_synced_at, deleted_at) "
            "VALUES (:id, :t, :i, 'UPDATED', :synced, :deleted)"
        ),
        {
            "id": str(connection_id),
            "t": str(tenant_id),
            "i": str(uuid.uuid4()),
            "synced": last_synced_at,
            "deleted": NOW if deleted else None,
        },
    )
    await admin_session.commit()
    return connection_id


@pytest.fixture
async def connections(admin_session, tenants):
    tenant_a, tenant_b = tenants
    ids = {
        "never": await make_connection(admin_session, tenant_a, last_synced_at=None),
        "old": await make_connection(admin_session, tenant_a, last_synced_at=NOW - INTERVAL),
        "recent": await make_connection(
            admin_session, tenant_a, last_synced_at=NOW - timedelta(hours=1)
        ),
        "deleted": await make_connection(
            admin_session, tenant_a, last_synced_at=None, deleted=True
        ),
        "other_tenant": await make_connection(admin_session, tenant_b, last_synced_at=None),
    }
    return ids


async def test_reserves_only_what_is_due(connections, tenants, app_tenant_session) -> None:
    tenant_a, _ = tenants

    due = await sync_schedule.reserve_due_connections(
        tenant_a, interval=INTERVAL, now=NOW, session_scope=app_tenant_session
    )

    assert set(due) == {connections["never"], connections["old"]}


async def test_reservation_is_written_so_the_next_round_skips(
    connections, tenants, app_tenant_session, admin_session
) -> None:
    """Gravar `last_synced_at` é a reserva: o botão de `/conexoes` passa a ver o
    throttle, e um backend reiniciando em loop não dispara de novo."""
    tenant_a, _ = tenants

    await sync_schedule.reserve_due_connections(
        tenant_a, interval=INTERVAL, now=NOW, session_scope=app_tenant_session
    )
    again = await sync_schedule.reserve_due_connections(
        tenant_a, interval=INTERVAL, now=NOW + timedelta(minutes=5),
        session_scope=app_tenant_session,
    )
    synced = await admin_session.scalar(
        text("SELECT last_synced_at FROM bank_connections WHERE id = :id"),
        {"id": str(connections["never"])},
    )

    assert again == []
    assert synced == NOW


async def test_run_once_schedules_through_the_runner(
    connections, tenants, app_tenant_session, monkeypatch
) -> None:
    """Mesmo caminho do botão: `runner.schedule_sync`, com o gancho da categorização."""
    calls = []

    def fake_schedule_sync(**kwargs):
        calls.append(kwargs)
        return True

    monkeypatch.setattr(runner, "schedule_sync", fake_schedule_sync)

    def hook(outcome):
        return None

    started = await sync_schedule.run_once(
        interval=INTERVAL,
        client=object(),  # type: ignore[arg-type]
        on_success=hook,
        session_scope=app_tenant_session,
        tenant_ids=list(tenants),
        now=NOW,
    )

    scheduled = {c["connection_id"] for c in calls}
    assert started == 3
    assert scheduled == {connections["never"], connections["old"], connections["other_tenant"]}
    assert all(c["on_success"] is hook for c in calls)
    # Cada sync roda no tenant da própria conexão.
    by_id = {c["connection_id"]: c["tenant_id"] for c in calls}
    assert by_id[connections["other_tenant"]] == tenants[1]
