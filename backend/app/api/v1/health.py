"""Health checks."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    """O processo está de pé. Sem dependências — é o healthcheck do container.

    Separado do /health porque um healthcheck que falha quando o banco cai faria
    o Docker reiniciar o backend em loop durante uma indisponibilidade do Postgres,
    sem resolver nada.
    """
    return {"status": "ok"}


@router.get("/health")
async def health(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Prontidão: o backend consegue falar com o banco?"""
    try:
        await session.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception as exc:  # pragma: no cover - caminho de indisponibilidade
        db_status = f"error: {type(exc).__name__}"

    return {"status": "ok" if db_status == "ok" else "degraded", "db": db_status}
