"""Acesso do navegador pelo Supabase: só leitura, só o próprio tenant.

No desenho com Supabase + Netlify (`docs/supabase.md`), o navegador lê o banco
direto, pela API do Supabase, com a sessão do Supabase Auth. Ele entra como o role
`authenticated` (ou `anon`, sem sessão) — e a chave que o identifica é pública,
vai no bundle. A barreira passa a ser só esta migration:

* **`anon` não lê nada.** O Supabase concede, por padrão, todas as tabelas de
  `public` a `anon` e `authenticated` (privilégios padrão do role `postgres`).
  Aqui tudo é revogado, inclusive os padrões das tabelas futuras: tabela nova
  nasce fechada para o navegador, e só abre por `GRANT` explícito.
* **`authenticated` só lê**, e só as cinco tabelas de que as telas precisam
  (`BROWSER_TABLES`). Escrita do navegador, quando vier, vai por função no banco
  que repete as regras do backend (etapa 3 do plano), nunca por `UPDATE` direto
  — senão a correção manual pularia o registro em `categorization_reviews`
  (invariante 1b).
* **O tenant vem do JWT**, por `users.auth_user_id = auth.uid()`, numa função
  `SECURITY DEFINER` fora de `public` (`app_private.current_tenant_id()`), que a
  API do Supabase não expõe.
* **Policy restritiva em toda tabela com `tenant_id`**, para `anon` e
  `authenticated`. Policies permissivas se somam por OU: sem a restritiva, a
  `tenant_isolation` antiga (que lê `app.tenant_id`) valeria também para o
  navegador. Com ela, a sessão do navegador fica presa ao tenant do JWT, mesmo que
  um dia alguém conceda mais do que devia.

O backend no PC não muda: continua como `app_user`, com `SET LOCAL app.tenant_id`
e as policies de sempre. Nenhuma policy daqui se aplica a ele.

**Fora do Supabase** (o Postgres do PC, a CI, a base de testes) os roles `anon` e
`authenticated` e a função `auth.uid()` não existem. A migration os cria como
imitação mínima — roles `NOLOGIN` sem senha, que ninguém alcança sem
`SET ROLE` de um superusuário —, para o mesmo schema valer nos dois lugares e o
teste de isolamento rodar de verdade. No Supabase, já existem e são deixados como
estão. `auth.uid()` imita a do Supabase: lê o `sub` de `request.jwt.claims`.

Revision ID: 0009_supabase_browser_access
Revises: 0008_pix_enviado_despesa
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009_supabase_browser_access"
down_revision: str | None = "0008_pix_enviado_despesa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Congeladas aqui, e não importadas de app.models: a migration descreve o banco
# desta revisão, e a lista do código pode crescer depois.
TENANT_TABLES = (
    "users",
    "bank_connections",
    "accounts",
    "categories",
    "transactions",
    "category_rules",
    "categorization_reviews",
)

# O que as telas leem com o PC desligado: painel, extrato, revisão, regras e o
# aviso de conexão. `users`, `tenants`, `categorization_reviews` e
# `alembic_version` ficam de fora.
BROWSER_TABLES = (
    "accounts",
    "bank_connections",
    "categories",
    "category_rules",
    "transactions",
)

BROWSER_ROLES = ("anon", "authenticated")

# Marca da imitação de `auth.uid()`: o downgrade só remove o que esta migration
# criou, nunca a função verdadeira do Supabase.
STUB_COMMENT = "organizador-financeiro: imitacao local do auth.uid() do Supabase"

TENANT_OF_SESSION = "(SELECT app_private.current_tenant_id())"


def upgrade() -> None:
    op.add_column("users", sa.Column("auth_user_id", postgresql.UUID(as_uuid=True)))
    op.create_index("uq_users_auth_user_id", "users", ["auth_user_id"], unique=True)

    _ensure_supabase_roles()
    _create_tenant_lookup()
    _lock_down_public_schema()
    _create_browser_policies()


def downgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f'DROP POLICY IF EXISTS browser_tenant_guard ON "{table}"')
    for table in BROWSER_TABLES:
        op.execute(f'DROP POLICY IF EXISTS browser_read ON "{table}"')
    tables = ", ".join(f'"{t}"' for t in BROWSER_TABLES)
    op.execute(f"REVOKE SELECT ON {tables} FROM authenticated")
    # Os privilégios padrão revogados não voltam: no Supabase, devolvê-los
    # reabriria toda tabela nova para o navegador. Quem quiser o padrão de volta
    # o concede à mão.
    op.execute("DROP SCHEMA IF EXISTS app_private CASCADE")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF obj_description(to_regprocedure('auth.uid()'), 'pg_proc') = '{STUB_COMMENT}' THEN
                DROP FUNCTION auth.uid();
                -- O schema só sai se ficou vazio: sem CASCADE, nunca leva junto
                -- o que outra coisa pôs lá.
                BEGIN
                    DROP SCHEMA auth;
                EXCEPTION WHEN dependent_objects_still_exist THEN
                    NULL;
                END;
            END IF;
        END
        $$;
        """
    )
    # Os roles ficam: são do cluster inteiro, e no Supabase são dele.
    op.drop_index("uq_users_auth_user_id", table_name="users")
    op.drop_column("users", "auth_user_id")


def _ensure_supabase_roles() -> None:
    """Cria `anon`, `authenticated` e `auth.uid()` só onde não existem."""
    for role in BROWSER_ROLES:
        op.execute(
            f"""
            DO $$
            BEGIN
                IF to_regrole('{role}') IS NULL THEN
                    CREATE ROLE {role} NOLOGIN NOINHERIT;
                END IF;
            END
            $$;
            """
        )
    # A definição é a do Supabase: aceita o claim antigo (`request.jwt.claim.sub`)
    # e o atual (`request.jwt.claims` em JSON).
    op.execute(
        f"""
        DO $$
        BEGIN
            IF to_regprocedure('auth.uid()') IS NULL THEN
                CREATE SCHEMA IF NOT EXISTS auth;
                CREATE FUNCTION auth.uid() RETURNS uuid
                LANGUAGE sql STABLE AS $fn$
                    SELECT coalesce(
                        nullif(current_setting('request.jwt.claim.sub', true), ''),
                        nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub'
                    )::uuid
                $fn$;
                COMMENT ON FUNCTION auth.uid() IS '{STUB_COMMENT}';
                GRANT USAGE ON SCHEMA auth TO anon, authenticated;
                GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated;
            END IF;
        END
        $$;
        """
    )


def _create_tenant_lookup() -> None:
    """`app_private.current_tenant_id()`: o tenant da sessão do navegador.

    `SECURITY DEFINER` porque o navegador não tem (nem deve ter) acesso a
    `users`; roda como o dono da migration, que é dono das tabelas e por isso não
    é filtrado pelo RLS. `search_path` vazio para nenhum objeto com o mesmo nome
    em outro schema ser chamado no lugar. Usuário inativo, apagado ou de tenant
    apagado devolve NULL — e NULL não casa com tenant nenhum.
    """
    op.execute("CREATE SCHEMA app_private")
    op.execute("REVOKE ALL ON SCHEMA app_private FROM PUBLIC")
    op.execute(
        """
        CREATE FUNCTION app_private.current_tenant_id() RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $$
            SELECT u.tenant_id
            FROM public.users u
            JOIN public.tenants t ON t.id = u.tenant_id
            WHERE u.auth_user_id = auth.uid()
              AND u.is_active
              AND u.deleted_at IS NULL
              AND t.deleted_at IS NULL
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_private.current_tenant_id() FROM PUBLIC")
    op.execute("GRANT USAGE ON SCHEMA app_private TO anon, authenticated")
    op.execute("GRANT EXECUTE ON FUNCTION app_private.current_tenant_id() TO anon, authenticated")


def _lock_down_public_schema() -> None:
    roles = ", ".join(BROWSER_ROLES)
    for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
        op.execute(f"REVOKE ALL ON ALL {kind} IN SCHEMA public FROM {roles}")
        # Sem `FOR ROLE`: vale para o role que roda a migration, que é quem cria
        # as tabelas — no Supabase, o `postgres`, dono dos privilégios padrão.
        op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {kind} FROM {roles}")
    op.execute("GRANT USAGE ON SCHEMA public TO authenticated")
    tables = ", ".join(f'"{t}"' for t in BROWSER_TABLES)
    op.execute(f"GRANT SELECT ON {tables} TO authenticated")


def _create_browser_policies() -> None:
    roles = ", ".join(BROWSER_ROLES)
    predicate = f"tenant_id = {TENANT_OF_SESSION}"
    for table in TENANT_TABLES:
        op.execute(
            f'CREATE POLICY browser_tenant_guard ON "{table}" AS RESTRICTIVE '
            f"TO {roles} USING ({predicate}) WITH CHECK ({predicate})"
        )
    for table in BROWSER_TABLES:
        op.execute(
            f'CREATE POLICY browser_read ON "{table}" FOR SELECT '
            f"TO authenticated USING ({predicate})"
        )
