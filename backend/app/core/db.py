"""Engine e sessões assíncronas do SQLAlchemy."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings


def connect_args(transaction_pooler: bool) -> dict[str, Any]:
    """Argumentos do asyncpg para o pooler em modo transação.

    Sem cache de statements e com nome único por statement: o pooler troca a
    conexão do Postgres entre uma transação e outra, e um nome repetido colidiria
    com o de outra sessão (`DuplicatePreparedStatementError`). É a receita da
    documentação do SQLAlchemy para PgBouncer.
    """
    if not transaction_pooler:
        return {}
    return {
        "statement_cache_size": 0,  # cache do asyncpg
        "prepared_statement_cache_size": 0,  # cache do SQLAlchemy sobre o asyncpg
        "prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__",
    }


def _build_engine() -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        str(settings.database_url),
        echo=False,
        pool_pre_ping=True,  # descarta conexões mortas depois de o Postgres reiniciar
        pool_size=5,
        max_overflow=10,
        connect_args=connect_args(settings.database_transaction_pooler),
    )


engine: AsyncEngine = _build_engine()

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # objetos continuam legíveis depois do commit
    autoflush=False,
)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Sessão sem escopo de tenant.

    Use apenas em endpoints que não tocam dados de tenant (health check,
    metadados públicos). Para qualquer coisa com `tenant_id`, use
    `app.core.tenancy.get_tenant_session`, que ativa o RLS.
    """
    async with SessionLocal() as session:
        yield session
