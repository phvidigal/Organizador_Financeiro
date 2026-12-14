"""O navegador no Supabase: `anon` não lê nada, `authenticated` só o próprio tenant.

Com o Supabase, a chave do navegador é pública e o banco responde direto a ela,
sem o backend no meio. O que segura o extrato é a migration 0009 (grants e
policies), e este módulo é o teste dela — pelos mesmos roles que a API do Supabase
usa. Cada consulta roda como a API do Supabase faz: `SET LOCAL ROLE` e os claims
do JWT em `request.jwt.claims`.

Os testes de `test_rls.py` continuam cobrindo o terceiro role, `app_user`, que é o
do backend.
"""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.models import TENANT_SCOPED_TABLES

pytestmark = pytest.mark.asyncio(loop_scope="session")

# O que as telas leem com o PC desligado. Mudou? É decisão de segurança: abrir
# uma tabela para o navegador expõe o que nela houver a qualquer sessão válida.
BROWSER_TABLES = {"accounts", "bank_connections", "categories", "category_rules", "transactions"}

AUTH_A = uuid.UUID("aaaaaaaa-0000-0000-0000-00000000000a")
AUTH_B = uuid.UUID("bbbbbbbb-0000-0000-0000-00000000000b")


@asynccontextmanager
async def as_browser(engine, role: str, sub: uuid.UUID | None = None) -> AsyncIterator:
    """Conexão no papel do navegador, desfeita ao sair."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text(f"SET LOCAL ROLE {role}"))
            if sub is not None:
                await conn.execute(
                    text("SELECT set_config('request.jwt.claims', :c, true)"),
                    {"c": json.dumps({"sub": str(sub), "role": role})},
                )
            yield conn
        finally:
            await trans.rollback()


@pytest.fixture
async def two_tenants_with_data(admin_session, tenants):
    """Uma linha de cada tabela lida pelo navegador, nos dois tenants."""
    tenant_a, tenant_b = tenants
    for tenant, auth_id, tag in ((tenant_a, AUTH_A, "a"), (tenant_b, AUTH_B, "b")):
        params = {"t": str(tenant), "u": str(auth_id), "tag": tag}
        statements = (
            "INSERT INTO users (tenant_id, email, auth_user_id) "
            "VALUES (:t, 'titular-' || :tag || '@exemplo.test', :u)",
            "INSERT INTO bank_connections (tenant_id, pluggy_item_id) "
            "VALUES (:t, gen_random_uuid())",
            "INSERT INTO accounts (tenant_id, type, name) VALUES (:t, 'BANK', 'Conta ' || :tag)",
            "INSERT INTO categories (tenant_id, name, kind) "
            "VALUES (:t, 'Mercado ' || :tag, 'EXPENSE')",
            "INSERT INTO category_rules (tenant_id, match_type, pattern, category_id) "
            "SELECT :t, 'CONTAINS', 'MERCADO', id FROM categories "
            "WHERE tenant_id = :t AND name = 'Mercado ' || :tag",
            "INSERT INTO transactions "
            "(tenant_id, account_id, source, external_id, amount, kind, date, description_raw) "
            "SELECT :t, id, 'PLUGGY', 'ext-' || :tag, -10.00, 'EXPENSE', DATE '2026-12-01', "
            "'MERCADO' FROM accounts WHERE tenant_id = :t",
        )
        for statement in statements:
            await admin_session.execute(text(statement), params)
    await admin_session.commit()
    return tenant_a, tenant_b


async def test_anon_has_no_privilege_on_any_table(admin_session, migrated_database) -> None:
    """Nem as tabelas sem RLS (`tenants`, `alembic_version`): a chave anon é pública."""
    rows = (
        await admin_session.execute(
            text(
                "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = 'anon' AND table_schema = 'public'"
            )
        )
    ).all()
    assert rows == []


async def test_authenticated_only_reads_the_browser_tables(
    admin_session, migrated_database
) -> None:
    rows = (
        await admin_session.execute(
            text(
                "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = 'authenticated' AND table_schema = 'public'"
            )
        )
    ).all()
    assert {(r.table_name, r.privilege_type) for r in rows} == {
        (t, "SELECT") for t in BROWSER_TABLES
    }


async def test_new_tables_are_closed_to_the_browser(admin_engine, migrated_database) -> None:
    """Os privilégios padrão foram revogados: tabela futura não nasce aberta."""
    async with admin_engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text("CREATE TABLE public.tabela_futura (x int)"))
            grants = await conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.role_table_grants "
                    "WHERE table_name = 'tabela_futura' "
                    "AND grantee IN ('anon', 'authenticated')"
                )
            )
        finally:
            await trans.rollback()
    assert grants == 0


async def test_every_tenant_table_has_the_restrictive_guard(admin_session) -> None:
    """Toda tabela com `tenant_id` prende o navegador ao tenant do JWT.

    Sem a policy restritiva, um `GRANT` futuro a `authenticated` numa destas
    tabelas valeria pela `tenant_isolation` antiga, que não olha o JWT.
    """
    rows = (
        await admin_session.execute(
            text(
                "SELECT tablename FROM pg_policies "
                "WHERE schemaname = 'public' AND policyname = 'browser_tenant_guard' "
                "AND permissive = 'RESTRICTIVE' "
                "AND roles @> ARRAY['anon', 'authenticated']::name[]"
            )
        )
    ).scalars()
    assert set(rows) == set(TENANT_SCOPED_TABLES)


async def test_anon_reads_nothing(admin_engine, two_tenants_with_data) -> None:
    for table in sorted(BROWSER_TABLES | {"tenants", "users"}):
        async with as_browser(admin_engine, "anon") as conn:
            with pytest.raises(DBAPIError, match="permission denied"):
                await conn.execute(text(f'SELECT 1 FROM "{table}"'))


async def test_authenticated_sees_only_its_own_tenant(
    admin_engine, two_tenants_with_data
) -> None:
    tenant_a, tenant_b = two_tenants_with_data
    for sub, own, other in ((AUTH_A, tenant_a, tenant_b), (AUTH_B, tenant_b, tenant_a)):
        for table in sorted(BROWSER_TABLES):
            async with as_browser(admin_engine, "authenticated", sub) as conn:
                tenants_seen = set(
                    (await conn.execute(text(f'SELECT DISTINCT tenant_id FROM "{table}"')))
                    .scalars()
                    .all()
                )
            assert tenants_seen == {own}, f"{table} vazou para {sub}"
            assert other not in tenants_seen


async def test_session_variable_does_not_widen_the_browser(
    admin_engine, two_tenants_with_data
) -> None:
    """`app.tenant_id` é do backend. No navegador, a restritiva ignora o valor."""
    tenant_a, tenant_b = two_tenants_with_data
    async with as_browser(admin_engine, "authenticated", AUTH_A) as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_b)}
        )
        seen = set(
            (await conn.execute(text("SELECT DISTINCT tenant_id FROM transactions")))
            .scalars()
            .all()
        )
    assert seen == {tenant_a}


async def test_unknown_or_inactive_login_sees_nothing(
    admin_session, admin_engine, two_tenants_with_data
) -> None:
    async with as_browser(admin_engine, "authenticated", uuid.uuid4()) as conn:
        assert await conn.scalar(text("SELECT count(*) FROM transactions")) == 0
    async with as_browser(admin_engine, "authenticated") as conn:  # sem JWT
        assert await conn.scalar(text("SELECT count(*) FROM transactions")) == 0

    await admin_session.execute(
        text("UPDATE users SET is_active = false WHERE auth_user_id = :u"), {"u": str(AUTH_A)}
    )
    await admin_session.commit()
    async with as_browser(admin_engine, "authenticated", AUTH_A) as conn:
        assert await conn.scalar(text("SELECT count(*) FROM transactions")) == 0


async def test_authenticated_cannot_write(admin_engine, two_tenants_with_data) -> None:
    """Escrita do navegador só por função no banco (etapa 3), nunca direto."""
    statements = (
        "UPDATE transactions SET category_source = 'MANUAL'",
        "DELETE FROM transactions",
        "INSERT INTO category_rules (tenant_id, match_type, pattern, category_id) "
        "SELECT tenant_id, 'CONTAINS', 'X', id FROM categories LIMIT 1",
        "INSERT INTO categorization_reviews (tenant_id) VALUES (gen_random_uuid())",
    )
    for statement in statements:
        async with as_browser(admin_engine, "authenticated", AUTH_A) as conn:
            with pytest.raises(DBAPIError, match="permission denied"):
                await conn.execute(text(statement))


async def test_browser_cannot_call_the_tenant_lookup_for_someone_else(
    admin_engine, two_tenants_with_data
) -> None:
    """A função devolve o tenant do próprio JWT e não aceita argumento."""
    tenant_a, _ = two_tenants_with_data
    async with as_browser(admin_engine, "authenticated", AUTH_A) as conn:
        assert await conn.scalar(text("SELECT app_private.current_tenant_id()")) == tenant_a
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(text("SELECT count(*) FROM users"))
