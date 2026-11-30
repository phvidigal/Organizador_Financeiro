"""Totais do período: receita, despesa e para onde foi o dinheiro."""

import uuid
from datetime import date as date_type

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import get_tenant_session
from app.schemas.dashboard import DashboardSummaryRead, MonthlySeriesRead, MonthTotalsRead
from app.services.dashboard import BASE_CURRENCY, load_monthly, load_summary, month_starts

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# Teto da série mensal. Três anos cabem em qualquer gráfico de barras legível; mais
# que isso é pedido errado, e preencher mês a mês um intervalo de séculos seria
# trabalho à toa.
MAX_MONTHS = 36


def _check_period(date_from: date_type, date_to: date_type) -> None:
    if date_from > date_to:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "date_from posterior a date_to"
        )


@router.get("/summary", response_model=DashboardSummaryRead)
async def get_summary(
    # Obrigatórios: um total sem período é um número que muda de significado a cada
    # sync, e a tela sempre sabe qual mês está mostrando.
    date_from: date_type = Query(description="primeiro dia do período, inclusive"),
    date_to: date_type = Query(description="último dia do período, inclusive"),
    account_id: uuid.UUID | None = Query(None, description="restringe a uma conta"),
    session: AsyncSession = Depends(get_tenant_session),
) -> DashboardSummaryRead:
    """Receita e despesa somadas por `kind`, com a quebra por categoria.

    `TRANSFER` vem separado e fora do `net`. Cada total traz a parcela ainda não
    decidida (`PENDING`, `NEEDS_REVIEW`, `FAILED`) — que está dentro dele: tirá-la
    esconderia gasto real, e é a tela que avisa o quanto do número é provisório.
    """
    _check_period(date_from, date_to)

    summary = await load_summary(
        session, date_from=date_from, date_to=date_to, account_id=account_id
    )
    return DashboardSummaryRead.model_validate(summary)


@router.get("/monthly", response_model=MonthlySeriesRead)
async def get_monthly(
    date_from: date_type = Query(description="primeiro dia da série, inclusive"),
    date_to: date_type = Query(description="último dia da série, inclusive"),
    account_id: uuid.UUID | None = Query(None, description="restringe a uma conta"),
    session: AsyncSession = Depends(get_tenant_session),
) -> MonthlySeriesRead:
    """Receita, despesa e resultado mês a mês — a tendência ao lado do mês aberto.

    Cada mês passa pelo mesmo `summarize` do resumo, então a barra de agosto fecha
    com o card de agosto. Mês sem lançamento vem zerado, não omitido.
    """
    _check_period(date_from, date_to)
    if len(month_starts(date_from, date_to)) > MAX_MONTHS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"a série vai até {MAX_MONTHS} meses",
        )

    series = await load_monthly(
        session, date_from=date_from, date_to=date_to, account_id=account_id
    )
    return MonthlySeriesRead(
        date_from=date_from,
        date_to=date_to,
        account_id=account_id,
        currency_code=BASE_CURRENCY,
        months=[MonthTotalsRead.model_validate(month) for month in series],
    )
