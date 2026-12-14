"""Escopo de tenant — o único lugar que ativa o Row-Level Security.

Todo acesso a dado de tenant passa por aqui. As policies criadas na migration
inicial filtram por `current_setting('app.tenant_id')`, então uma sessão que não
passe por esta dependency simplesmente não enxerga linha nenhuma — o modo de
falha é "não vê nada", nunca "vê o tenant errado".
"""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_session
from app.core.config import Settings, get_settings
from app.core.db import SessionLocal

# Tenant único do MVP, criado pela migration inicial. É o tenant da sessão que o
# login emite (`app/api/v1/auth.py`).
DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


async def resolve_tenant_id(
    request: Request,
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    settings: Settings = Depends(get_settings),
) -> uuid.UUID:
    """Descobre o tenant do request.

    Com login ligado, o tenant é o da sessão que o `AuthMiddleware` validou, e
    `X-Tenant-Id` é ignorado: um header que o cliente escolhe não pode decidir de
    quem é o extrato. Sem sessão aqui, 401 — a rota teria escapado do middleware,
    e a falha precisa ser fechada.

    Com login desligado (app só local), aceita o header e cai no tenant padrão.
    Isso é conveniente para desenvolvimento e inaceitável em produção — daí o
    bloqueio explícito abaixo, para que a lacuna não passe despercebida num deploy.
    """
    if settings.auth_enabled:
        session = current_session(request.scope)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Sessão ausente ou expirada: entre de novo em /login.",
            )
        return session.tenant_id

    if x_tenant_id is not None:
        try:
            return uuid.UUID(x_tenant_id)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="X-Tenant-Id não é um UUID válido",
            ) from None

    if settings.environment == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticação obrigatória: nenhum tenant no request",
        )

    return DEFAULT_TENANT_ID


async def set_tenant_scope(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Aplica o tenant à transação corrente.

    `set_config(..., is_local => true)` equivale a `SET LOCAL`: o valor é
    descartado no fim da transação. Isso importa com pool de conexões — sem o
    escopo local, o tenant vazaria para o próximo request que reaproveitasse a
    mesma conexão física.

    Vai como parâmetro de bind, e não interpolado na string, porque `SET` não
    aceita placeholder e concatenar UUID em SQL abriria injeção.
    """
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )


@asynccontextmanager
async def tenant_session(tenant_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    """Sessão com RLS ativo, dentro de uma transação explícita.

    A transação é aberta aqui de propósito: `SET LOCAL` fora de transação é
    silenciosamente ignorado pelo Postgres, e o resultado seria uma sessão sem
    escopo nenhum sem qualquer erro visível.

    Existe separada de `get_tenant_session` porque nem todo acesso a dado de tenant
    acontece dentro de um request: a task de sync da Pluggy roda depois de a
    resposta ter sido enviada, quando a sessão da dependency já foi fechada. Uma
    sessão de background que esqueça o `SET LOCAL` não falha — ela lê zero linhas.
    """
    async with SessionLocal() as session, session.begin():
        await set_tenant_scope(session, tenant_id)
        yield session


# Assinatura de "algo que abre uma sessão com escopo de tenant". O sync a recebe
# por parâmetro para que o teste possa injetar o banco de teste no lugar do
# `SessionLocal` de produção.
TenantSessionScope = Callable[[uuid.UUID], AbstractAsyncContextManager[AsyncSession]]


async def get_tenant_session(
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> AsyncIterator[AsyncSession]:
    """Dependency do FastAPI. Uma implementação só, em `tenant_session`."""
    async with tenant_session(tenant_id) as session:
        yield session
