"""O job de categorização, ponta a ponta contra o banco.

Roda sob `app_tenant_session` — conexão `app_user`, RLS ativo —, e não com a sessão
de owner: o job roda fora de request em produção, e testar com o owner esconderia
uma policy faltando ou um `set_tenant_scope` esquecido, cujo modo de falha é a
consulta devolver zero linhas em silêncio.

A categoria da Pluggy entra pela ingestão (`pluggy_category_name`), exatamente como
o sync a grava. O alvo é a orquestração: o que é gravado, o que fica na fila, quem
ganha de quem.
"""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.models.enums import CategorySource
from app.services.categorization.job import categorize_pending
from app.services.categorization.store import reset_categorization
from app.services.ingestion import upsert_external_transactions
from app.services.pluggy.category_map import PIX_TRANSFER

# Mesmo event loop das fixtures de sessão (ver pyproject.toml).
pytestmark = pytest.mark.asyncio(loop_scope="session")


ALIMENTACAO = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
DELIVERY = uuid.UUID("00000000-0000-0000-0000-0000000000f2")
TRANSFERENCIAS = uuid.UUID("00000000-0000-0000-0000-0000000000f3")
PAGAMENTO_CARTAO = uuid.UUID("00000000-0000-0000-0000-0000000000f4")
OUTROS = uuid.UUID("00000000-0000-0000-0000-0000000000f5")
PIX_ENVIADO = uuid.UUID("00000000-0000-0000-0000-0000000000f6")


@pytest.fixture
async def categories_a(admin_session, tenants):
    """Taxonomia do tenant A.

    A migration só semeia categorias para o tenant padrão, então um tenant de teste
    nasce sem nenhuma.

    "Pagamento de cartão" é TRANSFER de propósito: é o par que prova a herança do
    `kind`, que é o detalhe mais fácil de perder.
    """
    tenant_a, _ = tenants
    rows = [
        (ALIMENTACAO, None, "Alimentação", "EXPENSE"),
        (DELIVERY, ALIMENTACAO, "Delivery", "EXPENSE"),
        (TRANSFERENCIAS, None, "Transferências", "TRANSFER"),
        (PAGAMENTO_CARTAO, TRANSFERENCIAS, "Pagamento de cartão", "TRANSFER"),
        (OUTROS, None, "Outros", "EXPENSE"),
        (PIX_ENVIADO, OUTROS, "Pix enviado", "EXPENSE"),
    ]
    for category_id, parent_id, name, kind in rows:
        await admin_session.execute(
            text(
                "INSERT INTO categories (id, tenant_id, parent_id, name, kind) "
                "VALUES (:id, :t, :p, :n, :k)"
            ),
            {
                "id": str(category_id),
                "t": str(tenant_a),
                "p": str(parent_id) if parent_id else None,
                "n": name,
                "k": kind,
            },
        )
    await admin_session.commit()
    return rows


async def seed_transactions(app_tenant_session, tenant_a, account_a, specs) -> None:
    """Grava pela ingestão, nunca por INSERT próprio (invariante 1 do CLAUDE.md)."""
    async with app_tenant_session(tenant_a) as session:
        await upsert_external_transactions(
            session,
            [
                {
                    "tenant_id": tenant_a,
                    "account_id": account_a,
                    "source": "PLUGGY",
                    "external_id": external_id,
                    "amount": amount,
                    "currency_code": "BRL",
                    "date": date(2026, 8, 1),
                    "description_raw": description,
                    "pluggy_category_id": None,
                    "pluggy_category_name": pluggy_category,
                    "categorization_status": "PENDING",
                }
                for external_id, description, amount, pluggy_category in specs
            ],
        )


async def fetch(app_tenant_session, tenant_a, external_id: str):
    async with app_tenant_session(tenant_a) as session:
        return (
            await session.execute(
                text(
                    "SELECT category_id, category_source, categorization_status, "
                    "category_confidence, categorized_at, kind "
                    "FROM transactions WHERE external_id = :e"
                ),
                {"e": external_id},
            )
        ).one()


async def run(app_tenant_session, tenant_a, **kwargs):
    return await categorize_pending(
        tenant_id=tenant_a, session_scope=app_tenant_session, **kwargs
    )


# ---------------------------------------------------------------------------
# Caminho feliz
# ---------------------------------------------------------------------------


async def test_adopts_the_pluggy_category_writing_every_column(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    """As colunas andam juntas — é a razão de `store.py` existir."""
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("t1", "IFD*IFOOD", Decimal("-53.20"), "Food delivery")],
    )

    outcome = await run(app_tenant_session, tenant_a)

    assert outcome.status == "SUCCESS"
    assert (outcome.processed, outcome.categorized) == (1, 1)

    row = await fetch(app_tenant_session, tenant_a, "t1")
    assert row.category_id == DELIVERY
    assert row.category_source == CategorySource.PLUGGY
    assert row.categorization_status == "CATEGORIZED"
    assert row.category_confidence is None
    assert row.categorized_at is not None
    assert row.kind == "EXPENSE"


async def test_kind_is_inherited_and_flips_expense_to_transfer(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    """O teste que protege o painel.

    A ingestão derivou EXPENSE do sinal negativo, porque nenhuma origem de dado diz
    sozinha que um lançamento é transferência. Categorizar é o momento em que isso
    se resolve — e sem herdar o `kind` da categoria, o pagamento da fatura continua
    contando como gasto e o mês fecha com o dobro do valor.
    """
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("t2", "PAGAMENTO FATURA CARTAO", Decimal("-1200.00"), "Credit card payment")],
    )

    assert (await fetch(app_tenant_session, tenant_a, "t2")).kind == "EXPENSE"

    await run(app_tenant_session, tenant_a)

    row = await fetch(app_tenant_session, tenant_a, "t2")
    assert row.category_id == PAGAMENTO_CARTAO
    assert row.kind == "TRANSFER"


async def test_without_translation_lands_in_review_without_category(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("t3", "LOTERICA", Decimal("-90.00"), "Lottery")],
    )

    outcome = await run(app_tenant_session, tenant_a)

    assert outcome.needs_review == 1
    row = await fetch(app_tenant_session, tenant_a, "t3")
    assert row.categorization_status == "NEEDS_REVIEW"
    assert row.category_id is None
    assert row.kind == "EXPENSE"
    # É decisão — "não sei" — e é preservada no próximo re-sync.
    assert row.category_source == CategorySource.PLUGGY


async def test_pix_sent_is_asked_with_its_category(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("t4", "PIX ENVIADO FULANO", Decimal("-40.00"), PIX_TRANSFER)],
    )

    await run(app_tenant_session, tenant_a)

    row = await fetch(app_tenant_session, tenant_a, "t4")
    assert row.categorization_status == "NEEDS_REVIEW"
    assert row.category_id == PIX_ENVIADO
    assert row.kind == "EXPENSE"


async def test_titular_rule_wins_over_the_pluggy_guess(
    tenants, account_a, categories_a, app_tenant_session, admin_session
) -> None:
    """Precedência: regra do titular > Pluggy."""
    tenant_a, _ = tenants
    await admin_session.execute(
        text(
            "INSERT INTO category_rules (tenant_id, match_type, pattern, category_id) "
            "VALUES (:t, 'CONTAINS', 'IFOOD', :c)"
        ),
        {"t": str(tenant_a), "c": str(ALIMENTACAO)},
    )
    await admin_session.commit()
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("t5", "IFD*IFOOD", Decimal("-30.00"), "Food delivery")],
    )

    outcome = await run(app_tenant_session, tenant_a)

    assert (outcome.by_rule, outcome.processed) == (1, 0)
    row = await fetch(app_tenant_session, tenant_a, "t5")
    assert row.category_id == ALIMENTACAO
    assert row.category_source == CategorySource.RULE


# ---------------------------------------------------------------------------
# A fila
# ---------------------------------------------------------------------------


async def test_queue_skips_what_is_not_pending(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    """Só PENDING entra. É o que torna o job barato de repetir."""
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [
            ("q1", "IFD*IFOOD", Decimal("-30.00"), "Food delivery"),
            ("q2", "JA CATEGORIZADA", Decimal("-10.00"), "Food delivery"),
            ("q3", "EXCLUIDA NA ORIGEM", Decimal("-20.00"), "Food delivery"),
        ],
    )
    async with app_tenant_session(tenant_a) as session:
        await session.execute(
            text(
                "UPDATE transactions SET categorization_status = 'CATEGORIZED', "
                "category_source = 'MANUAL', category_id = :c WHERE external_id = 'q2'"
            ),
            {"c": str(ALIMENTACAO)},
        )
        await session.execute(
            text("UPDATE transactions SET deleted_at = now() WHERE external_id = 'q3'")
        )

    outcome = await run(app_tenant_session, tenant_a)

    assert outcome.processed == 1
    kept = await fetch(app_tenant_session, tenant_a, "q2")
    assert (kept.category_source, kept.category_id) == ("MANUAL", ALIMENTACAO)


async def test_limit_stops_the_run(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [(f"L{i}", "IFD*IFOOD", Decimal("-10.00"), "Food delivery") for i in range(5)],
    )

    outcome = await run(app_tenant_session, tenant_a, limit=2)

    assert outcome.processed == 2
    async with app_tenant_session(tenant_a) as session:
        pending = await session.scalar(
            text("SELECT count(*) FROM transactions WHERE categorization_status = 'PENDING'")
        )
    assert pending == 3


async def test_tenant_without_categories_does_nothing(
    tenants, account_a, app_tenant_session
) -> None:
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("n1", "IFD*IFOOD", Decimal("-10.00"), "Food delivery")],
    )

    outcome = await run(app_tenant_session, tenant_a)

    assert outcome.status == "PARTIAL"
    assert outcome.processed == 0
    assert (await fetch(app_tenant_session, tenant_a, "n1")).categorization_status == "PENDING"


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------


async def test_reset_requeues_automatic_rows_and_never_touches_manual(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    """O que torna barato mudar o de/para — sem custar a correção do usuário."""
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [
            ("X1", "IFD*IFOOD", Decimal("-10.00"), "Food delivery"),
            ("X2", "CORRIGIDA A MAO", Decimal("-20.00"), "Food delivery"),
        ],
    )
    await run(app_tenant_session, tenant_a)

    async with app_tenant_session(tenant_a) as session:
        await session.execute(
            text(
                "UPDATE transactions SET category_source = 'MANUAL', kind = 'TRANSFER' "
                "WHERE external_id = 'X2'"
            )
        )

    async with app_tenant_session(tenant_a) as session:
        affected = await reset_categorization(session, source=CategorySource.PLUGGY)

    assert affected == 1

    reset_row = await fetch(app_tenant_session, tenant_a, "X1")
    assert reset_row.categorization_status == "PENDING"
    assert reset_row.category_id is None
    assert reset_row.category_source is None
    assert reset_row.categorized_at is None
    # `kind` volta a ser derivado do sinal, como estava antes da categorização.
    assert reset_row.kind == "EXPENSE"

    kept = await fetch(app_tenant_session, tenant_a, "X2")
    assert kept.category_source == "MANUAL"
    assert kept.kind == "TRANSFER"


async def test_old_llm_decisions_can_be_redone_by_the_pluggy(
    tenants, account_a, categories_a, app_tenant_session
) -> None:
    """O histórico do LLM fica no banco; `reset(source=LLM)` o reprocessa pela Pluggy."""
    tenant_a, _ = tenants
    await seed_transactions(
        app_tenant_session,
        tenant_a,
        account_a,
        [("H1", "PAGAMENTO FATURA", Decimal("-500.00"), "Credit card payment")],
    )
    async with app_tenant_session(tenant_a) as session:
        await session.execute(
            text(
                "UPDATE transactions SET category_source = 'LLM', category_id = :c, "
                "categorization_status = 'CATEGORIZED', category_confidence = 0.950 "
                "WHERE external_id = 'H1'"
            ),
            {"c": str(ALIMENTACAO)},
        )

    async with app_tenant_session(tenant_a) as session:
        assert await reset_categorization(session, source=CategorySource.LLM) == 1
    await run(app_tenant_session, tenant_a)

    row = await fetch(app_tenant_session, tenant_a, "H1")
    assert (row.category_id, row.category_source, row.kind) == (
        PAGAMENTO_CARTAO,
        CategorySource.PLUGGY,
        "TRANSFER",
    )
    assert row.category_confidence is None


async def test_reset_of_manual_is_refused(tenants, app_tenant_session) -> None:
    """A correção do usuário é a medida do acerto da Pluggy. Nada no sistema a apaga."""
    tenant_a, _ = tenants
    async with app_tenant_session(tenant_a) as session:
        with pytest.raises(ValueError):
            await reset_categorization(session, source=CategorySource.MANUAL)
