"""O backend atrás de um pooler em modo transação (Supavisor na 6543, PgBouncer).

Só roda com `TEST_TRANSACTION_POOLER=true` e `TEST_APP_DATABASE_URL` apontando
para o pooler: sem ele, conexões não são trocadas entre transações e o teste não
provaria nada. Medido com PgBouncer 1.22 (`pool_mode = transaction`,
`max_prepared_statements = 0`, `default_pool_size = 2`): sem os argumentos de
`app.core.db.connect_args`, mais de cem `DuplicatePreparedStatementError` e
`InvalidSQLStatementNameError` em 240 transações; com eles, nenhum.
"""

import asyncio
import os
import uuid

import pytest
from sqlalchemy import text

pytestmark = [
    pytest.mark.asyncio(loop_scope="session"),
    pytest.mark.skipif(
        os.environ.get("TEST_TRANSACTION_POOLER", "").lower() != "true",
        reason="precisa de TEST_APP_DATABASE_URL atrás de um pooler em modo transação",
    ),
]


async def test_concurrent_transactions_keep_their_own_tenant(app_engine) -> None:
    errors: list[str] = []

    async def worker(tenant: uuid.UUID) -> None:
        for _ in range(40):
            try:
                async with app_engine.begin() as conn:
                    await conn.execute(
                        text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)}
                    )
                    await conn.execute(
                        text("SELECT count(*) FROM categories WHERE name <> :x"), {"x": "-"}
                    )
                    seen = await conn.scalar(
                        text("SELECT current_setting('app.tenant_id', true)")
                    )
                    if seen != str(tenant):
                        errors.append("tenant de outra transação")
            except Exception as exc:  # o teste quer contar, não parar no primeiro
                errors.append(type(exc).__name__)

    await asyncio.gather(*(worker(uuid.uuid4()) for _ in range(6)))
    assert errors == []
