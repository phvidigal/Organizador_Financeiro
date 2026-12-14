"""A única escrita das colunas de categorização.

Existe pelo mesmo motivo que `app/services/ingestion.py`: as colunas andam juntas,
e espalhar `UPDATE transactions SET category_id = …` pelo código é exatamente como
o `kind` herdado se perde. Uma camada nova da pipeline deve passar por aqui em vez
de escrever a sua própria versão.

São sete colunas numa tacada só:

    category_id · category_source · categorization_status
    category_confidence · categorized_at · kind · category_rule_id

`kind` é a que se esquece, e é a que importa para o dashboard: sem herdá-la de
`categories.kind`, um pagamento de fatura classificado como "Transferências"
continua contando como gasto. `category_rule_id` é a outra: uma linha que a Pluggy
ou o titular redecide e continua apontando para a regra antiga seria devolvida à
fila quando essa regra fosse desativada — desfazendo uma decisão que não era dela.

São três caminhos de escrita, e a diferença entre eles não é cosmética:
`apply_decision` grava a adoção do palpite da Pluggy, `apply_rule_decision` a de
uma regra, e `apply_manual_decision` a do titular. O último depende de o chamador
ter registrado a linha de `categorization_reviews` — ver o docstring de lá.

`category_confidence` só tem valor em linhas que o LLM decidiu antes de dez/2026,
quando ele foi removido. Nenhum caminho atual o preenche.

**Precedência:** MANUAL > evidência de conta própria > regra do titular > Pluggy.
Os caminhos automáticos repetem `category_source IS DISTINCT FROM 'MANUAL'` no
próprio UPDATE, e não só no chamador: é a guarda que não depende de ninguém lembrar.
"""

import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import case, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import CategorizationStatus, CategorySource, TransactionKind
from app.models.transaction import Transaction
from app.services.categorization.catalog import CategoryEntry
from app.services.categorization.decide import Decision

logger = logging.getLogger(__name__)

NOT_MANUAL = Transaction.category_source.is_distinct_from(CategorySource.MANUAL.value)

# O `kind` de uma linha que volta para a fila: o do sinal, como `derive_kind` de
# `ingestion.py` — é o estado em que ela estava antes de qualquer categorização.
_KIND_FROM_SIGN = case(
    (Transaction.amount >= 0, TransactionKind.INCOME.value),
    else_=TransactionKind.EXPENSE.value,
)

# Os valores que devolvem uma linha à fila, num lugar só.
_BACK_TO_QUEUE: dict[str, object] = {
    "category_id": None,
    "category_source": None,
    "category_rule_id": None,
    "categorization_status": CategorizationStatus.PENDING.value,
    "category_confidence": None,
    "categorized_at": None,
    "kind": _KIND_FROM_SIGN,
}


async def apply_decision(
    session: AsyncSession,
    *,
    transaction_id: uuid.UUID,
    decision: Decision,
    now: datetime | None = None,
) -> None:
    """Grava a adoção do palpite da Pluggy numa transação. Nunca toca em MANUAL.

    `category_source` fica **NULL** quando o resultado é `FAILED`, e é deliberado:
    o upsert de re-sincronização preserva toda linha com `category_source IS NOT
    NULL`, então gravar `'PLUGGY'` num fracasso congelaria a linha em FAILED para
    sempre. Com NULL, o próximo sync a devolve para `PENDING` e ela é tentada de
    novo sozinha.

    `NEEDS_REVIEW` é o oposto: houve decisão — às vezes "não sei" —, ela só precisa
    de um humano. Fica com `category_source = 'PLUGGY'` e é preservada.
    """
    failed = decision.status == CategorizationStatus.FAILED

    values: dict[str, object] = {
        "category_id": decision.category_id,
        "category_source": None if failed else CategorySource.PLUGGY.value,
        "categorization_status": decision.status.value,
        "category_confidence": None,
        "categorized_at": None if failed else (now or datetime.now(UTC)),
        "category_rule_id": None,
    }

    # `kind=None` significa "não mexa": é o caso da linha sem tradução, e da conta
    # própria sem evidência. Fica o `kind` do sinal, que a ingestão já gravou.
    if decision.kind is not None:
        values["kind"] = decision.kind

    await session.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id, NOT_MANUAL)
        .values(**values)
    )


async def apply_manual_decision(
    session: AsyncSession,
    *,
    transaction_id: uuid.UUID,
    category_id: uuid.UUID,
    kind: str,
    now: datetime | None = None,
) -> None:
    """Grava a correção do titular. Irmã de `apply_decision`, e mora aqui pelo mesmo
    motivo: as colunas andam juntas, e quem escreve o próprio `UPDATE` esquece o
    `kind`.

    O status é sempre `CATEGORIZED`: não existe "revisão que precisa de revisão" —
    `NEEDS_REVIEW` é o pedido de resposta, e esta função é a resposta.

    O chamador grava antes uma linha em `categorization_reviews` com o estado
    anterior. É de lá que se lê se o titular **confirmou** o palpite da Pluggy ou o
    **corrigiu** — a única medida do acerto deles, e o insumo para novas regras.

    O `kind` vem do chamador, e não de `categories.kind` como no caminho
    automático, porque a tela permite sobrepô-lo: só o titular sabe se um Pix foi
    para conta própria ou para pagar alguém. Herdar o `kind` da categoria continua
    sendo o default — quem decide é `app/api/v1/transactions.py`.
    """
    await session.execute(
        update(Transaction)
        .where(Transaction.id == transaction_id)
        .values(
            category_id=category_id,
            category_source=CategorySource.MANUAL.value,
            categorization_status=CategorizationStatus.CATEGORIZED.value,
            category_confidence=None,
            categorized_at=now or datetime.now(UTC),
            kind=kind,
            category_rule_id=None,
        )
    )


async def apply_rule_decision(
    session: AsyncSession,
    *,
    transaction_ids: Sequence[uuid.UUID],
    category: CategoryEntry,
    rule_id: uuid.UUID | None,
    now: datetime | None = None,
) -> int:
    """Grava a decisão de uma regra num lote de transações. Nunca toca em MANUAL.

    `rule_id = None` é a regra embutida de conta própria (evidência de
    `counterparty_is_holder`); as demais vêm de `category_rules`.

    Status `CATEGORIZED` e confiança NULL. O `kind` é herdado da categoria
    (invariante 1b).
    """
    if not transaction_ids:
        return 0
    result = await session.execute(
        update(Transaction)
        .where(Transaction.id.in_(list(transaction_ids)), NOT_MANUAL)
        .values(
            category_id=category.id,
            category_source=CategorySource.RULE.value,
            categorization_status=CategorizationStatus.CATEGORIZED.value,
            category_confidence=None,
            categorized_at=now or datetime.now(UTC),
            kind=category.kind,
            category_rule_id=rule_id,
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


async def apply_own_transfer_evidence(
    session: AsyncSession,
    *,
    category: CategoryEntry,
    now: datetime | None = None,
) -> tuple[int, int]:
    """A regra embutida de conta própria, nos dois sentidos. Devolve (promovidas, devolvidas).

    **Promove** toda linha cuja contraparte é o titular e que ainda não está nela —
    inclusive palpites da Pluggy, decisões antigas do LLM e de regras do titular:
    evidência vem antes de palpite e de padrão de texto.

    **Devolve à fila** a linha que esta regra decidiu e cuja evidência sumiu (a
    origem corrigiu quem recebeu o Pix). Sem isso, o upsert do sync — que preserva
    toda linha já decidida — a deixaria fora dos totais para sempre.
    """
    decided_by_evidence = (
        (Transaction.category_source == CategorySource.RULE.value)
        & Transaction.category_rule_id.is_(None)
    )
    # "Ainda não está nela", escrito sem `NOT (...)`: numa linha PENDING as colunas
    # de categoria são NULL, e `NOT (NULL AND NULL)` é NULL — a linha sumiria
    # justamente do caso mais comum. `IS DISTINCT FROM` não tem esse buraco.
    not_yet_there = or_(
        Transaction.category_source.is_distinct_from(CategorySource.RULE.value),
        Transaction.category_rule_id.is_not(None),
        Transaction.category_id.is_distinct_from(category.id),
    )

    promoted = await session.execute(
        update(Transaction)
        .where(
            Transaction.counterparty_is_holder.is_(True),
            Transaction.deleted_at.is_(None),
            NOT_MANUAL,
            not_yet_there,
        )
        .values(
            category_id=category.id,
            category_source=CategorySource.RULE.value,
            categorization_status=CategorizationStatus.CATEGORIZED.value,
            category_confidence=None,
            categorized_at=now or datetime.now(UTC),
            kind=category.kind,
            category_rule_id=None,
        )
        .execution_options(synchronize_session=False)
    )

    demoted = await session.execute(
        update(Transaction)
        .where(decided_by_evidence, Transaction.counterparty_is_holder.is_not(True))
        .values(**_BACK_TO_QUEUE)
        .execution_options(synchronize_session=False)
    )

    return promoted.rowcount or 0, demoted.rowcount or 0


async def reset_rule_decisions(session: AsyncSession, *, rule_id: uuid.UUID) -> int:
    """Devolve à fila o que uma regra do titular decidiu — e só isso.

    É o desfazer de uma regra desativada. A linha que alguém redecidiu depois já não
    aponta para ela (`category_rule_id` é limpo em toda escrita), então não volta.
    """
    result = await session.execute(
        update(Transaction)
        .where(
            Transaction.category_source == CategorySource.RULE.value,
            Transaction.category_rule_id == rule_id,
        )
        .values(**_BACK_TO_QUEUE)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


async def reset_categorization(
    session: AsyncSession,
    *,
    source: CategorySource = CategorySource.PLUGGY,
) -> int:
    """Devolve à fila as transações decididas por uma origem. Nunca toca em `MANUAL`.

    É o que torna barato mudar o de/para: mudou a tradução, reseta as linhas da
    Pluggy e roda de novo. Também é o caminho para reprocessar pela Pluggy o que o
    LLM decidiu antes de dez/2026 (`source=LLM`). Sem isto, a única forma seria um
    `UPDATE` na mão — e quem o escreve esquece de reverter o `kind`, deixando um Pix
    marcado como TRANSFER apontando para categoria nenhuma.

    O `kind` volta a ser derivado do sinal do valor, espelhando `derive_kind` de
    `ingestion.py`: é o estado em que a linha estava antes de qualquer
    categorização.
    """
    if source == CategorySource.MANUAL:
        # A correção do usuário é a única medida do acerto da Pluggy e a base das
        # regras. Nenhum caminho do sistema pode apagá-la — é a mesma razão pela
        # qual o upsert do sync a preserva.
        raise ValueError("reset de category_source='MANUAL' não é permitido")

    result = await session.execute(
        update(Transaction)
        .where(Transaction.category_source == source.value)
        .values(**_BACK_TO_QUEUE)
    )
    affected = result.rowcount or 0
    logger.info("reset de categorização (%s): %s transação(ões)", source.value, affected)
    return affected
