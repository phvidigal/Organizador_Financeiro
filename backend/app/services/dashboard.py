"""A agregação do dashboard — o único lugar do sistema que soma dinheiro.

Três regras que não estão em constraint nenhuma, e que um `SUM(amount)` ingênuo
quebra em silêncio:

1. **`TRANSFER` fica fora de receita e despesa.** É a razão de `kind` existir:
   pagamento de fatura, Pix entre contas próprias e aplicação em investimento
   são dinheiro mudando de lugar. Somá-los contaria os mesmos reais duas vezes —
   na compra do cartão e no pagamento da fatura.
2. **A soma é com sinal, por `kind`, e não por sinal do valor.** Um estorno
   categorizado como despesa é `EXPENSE` com valor positivo e *abate* o gasto.
   Separar "entradas" e "saídas" pelo sinal o contaria como receita.
3. **O que não foi decidido entra no total, mas é declarado.** Linha `PENDING`,
   `NEEDS_REVIEW` ou `FAILED` carrega um `kind` provisório — derivado do sinal,
   ou o palpite do LLM que pediu revisão. Tirá-la do total esconderia gasto real
   (invariante 4); deixá-la sem aviso daria um número errado com cara de certo.
   Por isso cada total vem com a parcela `undecided` ao lado.

4. **Transferência entre contas próprias sai de tudo.** Nem receita, nem despesa,
   nem o bloco de transferências: o dinheiro não saiu de casa. Vai para
   `own_transfer`, que a tela mostra como uma nota. Pagamento de fatura e
   aplicação continuam em `transfer` — esses o titular quer ver.

A montagem (`summarize`) é pura e separada da consulta (`load_summary`) pelo
mesmo motivo de `catalog.py`: é ela que precisa de teste, e testá-la não deveria
exigir banco.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date as date_type
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.enums import AccountType, CategorizationStatus, TransactionKind
from app.models.transaction import Transaction
from app.services.categorization.catalog import LABEL_SEPARATOR, CategoryCatalog, load_catalog

# Moeda dos totais. Somar outra moeda junto daria um número sem unidade; as linhas
# que não são BRL ficam fora e são contadas em `other_currency_count`, para a tela
# avisar em vez de esconder.
BASE_CURRENCY = "BRL"

UNCATEGORIZED_LABEL = "Sem categoria"
INACTIVE_LABEL = "Categoria inativa"

ZERO = Decimal("0")


@dataclass(frozen=True)
class AggregateRow:
    """Uma célula do `GROUP BY` de `load_summary`. Sem ORM, de propósito."""

    currency_code: str
    kind: str
    category_id: uuid.UUID | None
    categorization_status: str
    # Soma dos valores positivos e dos negativos, separadas: o total é a soma das
    # duas, mas transferência só faz sentido mostrada como "entrou X, saiu Y".
    inflow: Decimal
    outflow: Decimal
    count: int


@dataclass
class KindTotal:
    """Totais de um `kind`. `total` é com sinal: despesa é negativa."""

    total: Decimal = ZERO
    inflow: Decimal = ZERO
    outflow: Decimal = ZERO
    count: int = 0
    # A parte do total que ainda não foi decidida (status diferente de
    # CATEGORIZED). Está **dentro** de `total`, não somada a ele.
    undecided_total: Decimal = ZERO
    undecided_count: int = 0


@dataclass
class CategoryTotal:
    category_id: uuid.UUID | None
    # Rótulo qualificado ("Alimentação > Delivery") e o nome da folha ("Delivery"):
    # a tela mostra a folha sob a raiz, mas o rótulo inteiro continua sendo o que
    # identifica a categoria sem ambiguidade.
    label: str
    name: str
    total: Decimal = ZERO
    count: int = 0
    undecided_count: int = 0


@dataclass
class RootTotal:
    """Uma raiz da taxonomia com as suas categorias.

    `root_id` é NULL nos dois baldes que não são categoria: "Sem categoria" e
    "Categoria inativa". O rótulo os distingue.
    """

    root_id: uuid.UUID | None
    label: str
    total: Decimal = ZERO
    count: int = 0
    undecided_count: int = 0
    children: list[CategoryTotal] = field(default_factory=list)


@dataclass
class UndecidedCounts:
    """Quantas linhas do período ainda esperam alguém — o LLM ou o titular.

    Só na moeda dos totais: são as linhas que a tela diz estarem dentro deles.
    """

    pending: int = 0
    needs_review: int = 0
    failed: int = 0


@dataclass
class Totals:
    income: KindTotal
    expense: KindTotal
    transfer: KindTotal
    # Receita mais despesa, com sinal. Transferência fica fora — regra 1.
    net: Decimal
    income_by_category: list[RootTotal]
    expense_by_category: list[RootTotal]
    transfer_by_category: list[RootTotal]
    undecided: UndecidedCounts
    other_currency_count: int
    # Fora de tudo — regra 4. `inflow`/`outflow` são o que entrou e saiu das contas
    # conectadas; com o outro lado fora da Pluggy, só uma das pontas aparece.
    own_transfer: KindTotal = field(default_factory=KindTotal)


@dataclass
class DashboardSummary(Totals):
    date_from: date_type | None = None
    date_to: date_type | None = None
    account_id: uuid.UUID | None = None
    currency_code: str = BASE_CURRENCY
    # Data do lançamento mais recente, fora do filtro de período. É o que permite à
    # tela vazia apontar para onde há dado — o sync no tier pessoal depende da
    # coleta da Pluggy, e o mês corrente pode simplesmente não ter chegado ainda.
    latest_date: date_type | None = None
    # Quanto há nas contas **agora**, segundo a última coleta. É fotografia, não
    # fluxo: ignora o período de propósito, e não fecha com `net` — o resultado do
    # mês tira as transferências e conta a compra do cartão na data da compra.
    #
    # Só contas BANK: "saldo" de cartão é dívida, e somá-lo a dinheiro em conta daria
    # um número sem significado. `None` quando o filtro é um cartão.
    current_balance: Decimal | None = None
    balance_updated_at: datetime | None = None
    own_transfer_category_id: uuid.UUID | None = None


def _bucket(
    category_id: uuid.UUID | None, catalog: CategoryCatalog
) -> tuple[tuple[str, uuid.UUID | None], str, str, str]:
    """(chave da raiz, rótulo da raiz, rótulo da categoria, nome da folha)."""
    if category_id is None:
        return ("none", None), UNCATEGORIZED_LABEL, UNCATEGORIZED_LABEL, UNCATEGORIZED_LABEL

    entry = catalog.by_id.get(category_id)
    if entry is None:
        # O catálogo só tem as ativas, de propósito (ver `load_catalog`). Linha que
        # aponta para uma desativada continua contando — desativar não é apagar —,
        # mas sem nome inventado: mesma escolha das telas de revisão e extrato.
        return ("inactive", None), INACTIVE_LABEL, INACTIVE_LABEL.lower(), INACTIVE_LABEL.lower()

    root = catalog.by_id.get(entry.root_id)
    root_label = root.label if root is not None else entry.label
    name = entry.label.rsplit(LABEL_SEPARATOR, 1)[-1]
    return ("root", entry.root_id), root_label, entry.label, name


def _by_magnitude(total: Decimal, label: str) -> tuple[Decimal, str]:
    # Maior valor absoluto primeiro, independente do sinal: despesa é negativa, e
    # ordenar pelo valor cru poria o menor gasto no topo.
    return (-abs(total), label)


def _breakdown(rows: list[AggregateRow], catalog: CategoryCatalog) -> list[RootTotal]:
    roots: dict[tuple[str, uuid.UUID | None], RootTotal] = {}
    children: dict[tuple[str, uuid.UUID | None], dict[uuid.UUID | None, CategoryTotal]] = {}

    for row in rows:
        key, root_label, label, name = _bucket(row.category_id, catalog)
        amount = row.inflow + row.outflow
        decided = row.categorization_status == CategorizationStatus.CATEGORIZED
        undecided = 0 if decided else row.count

        root = roots.get(key)
        if root is None:
            root = roots[key] = RootTotal(root_id=key[1], label=root_label)
            children[key] = {}
        root.total += amount
        root.count += row.count
        root.undecided_count += undecided

        child = children[key].get(row.category_id)
        if child is None:
            child = children[key][row.category_id] = CategoryTotal(
                category_id=row.category_id, label=label, name=name
            )
        child.total += amount
        child.count += row.count
        child.undecided_count += undecided

    for key, root in roots.items():
        root.children = sorted(
            children[key].values(), key=lambda c: _by_magnitude(c.total, c.label)
        )
    return sorted(roots.values(), key=lambda r: _by_magnitude(r.total, r.label))


def summarize(rows: Iterable[AggregateRow], catalog: CategoryCatalog) -> Totals:
    """Monta os totais a partir das células agregadas. Puro."""
    kinds = {kind.value: KindTotal() for kind in TransactionKind}
    per_kind: dict[str, list[AggregateRow]] = {kind.value: [] for kind in TransactionKind}
    undecided = UndecidedCounts()
    other_currency_count = 0
    own_transfer = KindTotal()
    own = catalog.own_transfer

    for row in rows:
        if row.currency_code != BASE_CURRENCY:
            other_currency_count += row.count
            continue

        if own is not None and row.kind == TransactionKind.TRANSFER and row.category_id == own.id:
            # Regra 4. Só com `kind = TRANSFER`: a conta própria que o LLM sugeriu
            # sem evidência fica com o `kind` do sinal até o titular confirmar, e
            # continua nos totais — a pergunta está na revisão.
            amount = row.inflow + row.outflow
            own_transfer.total += amount
            own_transfer.inflow += row.inflow
            own_transfer.outflow += row.outflow
            own_transfer.count += row.count
            if row.categorization_status != CategorizationStatus.CATEGORIZED:
                own_transfer.undecided_total += amount
                own_transfer.undecided_count += row.count
            continue

        # Depois do filtro de moeda, de propósito: a tela diz que as linhas sem
        # decisão "já estão nos totais", e a em dólar não está — ela tem aviso
        # próprio, por `other_currency_count`.
        if row.categorization_status == CategorizationStatus.PENDING:
            undecided.pending += row.count
        elif row.categorization_status == CategorizationStatus.NEEDS_REVIEW:
            undecided.needs_review += row.count
        elif row.categorization_status == CategorizationStatus.FAILED:
            undecided.failed += row.count

        total = kinds[row.kind]
        amount = row.inflow + row.outflow
        total.total += amount
        total.inflow += row.inflow
        total.outflow += row.outflow
        total.count += row.count
        if row.categorization_status != CategorizationStatus.CATEGORIZED:
            total.undecided_total += amount
            total.undecided_count += row.count
        per_kind[row.kind].append(row)

    income = kinds[TransactionKind.INCOME.value]
    expense = kinds[TransactionKind.EXPENSE.value]
    return Totals(
        income=income,
        expense=expense,
        transfer=kinds[TransactionKind.TRANSFER.value],
        net=income.total + expense.total,
        income_by_category=_breakdown(per_kind[TransactionKind.INCOME.value], catalog),
        expense_by_category=_breakdown(per_kind[TransactionKind.EXPENSE.value], catalog),
        transfer_by_category=_breakdown(per_kind[TransactionKind.TRANSFER.value], catalog),
        undecided=undecided,
        other_currency_count=other_currency_count,
        own_transfer=own_transfer,
    )


async def load_summary(
    session: AsyncSession,
    *,
    date_from: date_type,
    date_to: date_type,
    account_id: uuid.UUID | None = None,
) -> DashboardSummary:
    """Totais do período para o tenant corrente. O escopo vem do RLS.

    Uma consulta agrupada por (moeda, kind, categoria, status) e o resto em
    Python: o resultado tem dezenas de células, não milhares de linhas, e montar a
    hierarquia em SQL não compraria nada além de uma query mais difícil de ler.
    """
    filters = [Transaction.deleted_at.is_(None)]
    if account_id is not None:
        filters.append(Transaction.account_id == account_id)

    in_period = [*filters, Transaction.date >= date_from, Transaction.date <= date_to]
    result = await session.execute(
        select(
            Transaction.currency_code,
            Transaction.kind,
            Transaction.category_id,
            Transaction.categorization_status,
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount > 0), ZERO),
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount < 0), ZERO),
            func.count(),
        )
        .where(*in_period)
        .group_by(
            Transaction.currency_code,
            Transaction.kind,
            Transaction.category_id,
            Transaction.categorization_status,
        )
    )
    rows = [
        AggregateRow(
            currency_code=currency,
            kind=kind,
            category_id=category_id,
            categorization_status=status,
            inflow=inflow,
            outflow=outflow,
            count=count,
        )
        for currency, kind, category_id, status, inflow, outflow, count in result
    ]

    catalog = await load_catalog(session)
    totals = summarize(rows, catalog)
    latest_date = await session.scalar(select(func.max(Transaction.date)).where(*filters))
    current_balance, balance_updated_at = await _current_balance(session, account_id)

    return DashboardSummary(
        **vars(totals),
        date_from=date_from,
        date_to=date_to,
        account_id=account_id,
        latest_date=latest_date,
        current_balance=current_balance,
        balance_updated_at=balance_updated_at,
        own_transfer_category_id=catalog.own_transfer.id if catalog.own_transfer else None,
    )


@dataclass
class MonthTotals:
    """Um mês da série do painel.

    Sai de `summarize`, mês a mês, e não de uma soma própria: um segundo caminho que
    somasse dinheiro divergiria do primeiro na primeira regra nova (a conta própria,
    por exemplo), e o gráfico deixaria de fechar com o card do mesmo mês.
    """

    month: date_type
    income: Decimal = ZERO
    expense: Decimal = ZERO
    net: Decimal = ZERO
    # Linhas de receita e despesa ainda sem decisão — estão dentro dos totais.
    undecided_count: int = 0


def month_starts(date_from: date_type, date_to: date_type) -> list[date_type]:
    """O primeiro dia de cada mês tocado pelo intervalo, em ordem."""
    months: list[date_type] = []
    current = date_from.replace(day=1)
    while current <= date_to:
        months.append(current)
        # Dia 28 + 4 sempre cai no mês seguinte, qualquer que seja o mês.
        current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    return months


def summarize_by_month(
    rows: Iterable[tuple[date_type, AggregateRow]],
    catalog: CategoryCatalog,
    months: list[date_type],
) -> list[MonthTotals]:
    """A série, com zero nos meses sem lançamento. Pura.

    O mês vazio entra de propósito: um gráfico que pulasse o mês sem dado colaria
    julho em setembro, e a barra que falta é justamente a informação.
    """
    grouped: dict[date_type, list[AggregateRow]] = {month: [] for month in months}
    for month, row in rows:
        grouped.setdefault(month, []).append(row)

    series: list[MonthTotals] = []
    for month in sorted(grouped):
        totals = summarize(grouped[month], catalog)
        series.append(
            MonthTotals(
                month=month,
                income=totals.income.total,
                expense=totals.expense.total,
                net=totals.net,
                undecided_count=totals.income.undecided_count + totals.expense.undecided_count,
            )
        )
    return series


async def load_monthly(
    session: AsyncSession,
    *,
    date_from: date_type,
    date_to: date_type,
    account_id: uuid.UUID | None = None,
) -> list[MonthTotals]:
    """Receita, despesa e resultado de cada mês do intervalo. O escopo vem do RLS.

    Mesma consulta de `load_summary`, com o mês na chave do `GROUP BY`. Um mês
    cortado pelo intervalo soma só a parte de dentro.
    """
    month = cast(func.date_trunc("month", Transaction.date), Date).label("month")
    filters = [
        Transaction.deleted_at.is_(None),
        Transaction.date >= date_from,
        Transaction.date <= date_to,
    ]
    if account_id is not None:
        filters.append(Transaction.account_id == account_id)

    result = await session.execute(
        select(
            month,
            Transaction.currency_code,
            Transaction.kind,
            Transaction.category_id,
            Transaction.categorization_status,
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount > 0), ZERO),
            func.coalesce(func.sum(Transaction.amount).filter(Transaction.amount < 0), ZERO),
            func.count(),
        )
        .where(*filters)
        .group_by(
            month,
            Transaction.currency_code,
            Transaction.kind,
            Transaction.category_id,
            Transaction.categorization_status,
        )
    )
    rows = [
        (
            month_start,
            AggregateRow(
                currency_code=currency,
                kind=kind,
                category_id=category_id,
                categorization_status=status,
                inflow=inflow,
                outflow=outflow,
                count=count,
            ),
        )
        for month_start, currency, kind, category_id, status, inflow, outflow, count in result
    ]
    catalog = await load_catalog(session)
    return summarize_by_month(rows, catalog, month_starts(date_from, date_to))


async def _current_balance(
    session: AsyncSession, account_id: uuid.UUID | None
) -> tuple[Decimal | None, datetime | None]:
    """Soma de `accounts.balance` das contas BANK em BRL, respeitando o filtro.

    `None` quando não há conta BANK no recorte — o filtro é um cartão, ou a
    instituição não reportou saldo. Zero seria uma afirmação ("não há dinheiro"),
    e não é o que se sabe.
    """
    conditions = [
        Account.type == AccountType.BANK.value,
        Account.currency_code == BASE_CURRENCY,
        Account.balance.is_not(None),
        Account.deleted_at.is_(None),
    ]
    if account_id is not None:
        conditions.append(Account.id == account_id)

    total, updated_at, count = (
        await session.execute(
            select(func.sum(Account.balance), func.max(Account.updated_at), func.count()).where(
                *conditions
            )
        )
    ).one()
    if not count:
        return None, None
    return total, updated_at
