"""Catálogo, de/para da Pluggy, regra de decisão e regras do titular — síncrono e sem banco.

Módulo **sem** `pytestmark = pytest.mark.asyncio`: nada aqui é assíncrono, e um
teste síncrono dentro de um módulo marcado quebra (ver CLAUDE.md).

É onde vive a maior parte da cobertura da categorização, de propósito: o de/para é
o que mais vai mudar, e mudança em regra de classificação sem teste é regressão que
só aparece quando alguém confere um total na tela — semanas depois.
"""

import uuid
from decimal import Decimal

import pytest

from app.models.enums import CategorizationStatus
from app.services.categorization.catalog import (
    OWN_TRANSFER_LABEL,
    PIX_RECEIVED_LABEL,
    PIX_SENT_LABEL,
    CategoryRow,
    build_catalog,
)
from app.services.categorization.decide import (
    NO_CATEGORY_QUESTION,
    OWN_TRANSFER_QUESTION,
    PIX_RECEIVED_QUESTION,
    PIX_SENT_QUESTION,
    decide,
    question_for,
)
from app.services.categorization.rules import (
    Rule,
    first_match,
    normalize_pattern,
    rule_matches,
    suggest_pattern,
)
from app.services.pluggy.category_map import (
    PIX_RECEIVED_LOCAL,
    PIX_SENT_LOCAL,
    PIX_TRANSFER,
    PLUGGY_TO_LOCAL,
    all_local_targets,
    check_category_map,
    local_label_for,
)

ALIMENTACAO = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
DELIVERY = uuid.UUID("00000000-0000-0000-0000-0000000000a2")
SUPERMERCADO = uuid.UUID("00000000-0000-0000-0000-0000000000a3")
TRANSFERENCIAS = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
PAGAMENTO_CARTAO = uuid.UUID("00000000-0000-0000-0000-0000000000b2")
CONTA_PROPRIA = uuid.UUID("00000000-0000-0000-0000-0000000000b3")
RECEITAS = uuid.UUID("00000000-0000-0000-0000-0000000000d1")
PIX_RECEBIDO = uuid.UUID("00000000-0000-0000-0000-0000000000d2")
OUTROS = uuid.UUID("00000000-0000-0000-0000-0000000000e1")
PIX_ENVIADO = uuid.UUID("00000000-0000-0000-0000-0000000000e2")


def catalog():
    """Taxonomia mínima com o que importa: despesa, transferência e as três perguntas."""
    cat = build_catalog(
        [
            CategoryRow(ALIMENTACAO, None, "Alimentação", "EXPENSE"),
            CategoryRow(DELIVERY, ALIMENTACAO, "Delivery", "EXPENSE"),
            CategoryRow(SUPERMERCADO, ALIMENTACAO, "Supermercado", "EXPENSE"),
            CategoryRow(TRANSFERENCIAS, None, "Transferências", "TRANSFER"),
            CategoryRow(PAGAMENTO_CARTAO, TRANSFERENCIAS, "Pagamento de cartão", "TRANSFER"),
            CategoryRow(
                CONTA_PROPRIA,
                TRANSFERENCIAS,
                "Transferência entre contas próprias",
                "TRANSFER",
            ),
            CategoryRow(RECEITAS, None, "Receitas", "INCOME"),
            CategoryRow(PIX_RECEBIDO, RECEITAS, "Pix recebido", "INCOME"),
            CategoryRow(OUTROS, None, "Outros", "EXPENSE"),
            CategoryRow(PIX_ENVIADO, OUTROS, "Pix enviado", "EXPENSE"),
        ]
    )
    # Os rótulos que o código conhece pelo nome existem neste catálogo.
    assert cat.own_transfer is not None and cat.own_transfer.label == OWN_TRANSFER_LABEL
    assert cat.pix_sent is not None and cat.pix_sent.label == PIX_SENT_LABEL
    assert cat.pix_received is not None and cat.pix_received.label == PIX_RECEIVED_LABEL
    return cat


# ---------------------------------------------------------------------------
# Catálogo e rótulos
# ---------------------------------------------------------------------------


def test_labels_are_qualified_by_parent() -> None:
    """Rótulo qualificado é o que o de/para usa, e o que o torna sem ambiguidade."""
    labels = catalog().labels

    assert "Alimentação" in labels
    assert "Alimentação > Delivery" in labels
    assert "Delivery" not in labels


def test_same_name_under_different_parents_stays_distinct() -> None:
    """O índice único é `(tenant_id, parent_id, name)`: nome repetido é legítimo."""
    moradia = uuid.uuid4()
    transporte = uuid.uuid4()
    cat = build_catalog(
        [
            CategoryRow(moradia, None, "Moradia", "EXPENSE"),
            CategoryRow(transporte, None, "Transporte", "EXPENSE"),
            CategoryRow(uuid.uuid4(), moradia, "Manutenção", "EXPENSE"),
            CategoryRow(uuid.uuid4(), transporte, "Manutenção", "EXPENSE"),
        ]
    )

    assert "Moradia > Manutenção" in cat.labels
    assert "Transporte > Manutenção" in cat.labels
    assert len(cat) == 4


def test_catalog_survives_a_parent_cycle() -> None:
    """Nada no schema impede `A.parent = B AND B.parent = A`; sem o corte, seria
    recursão infinita no carregamento do catálogo."""
    a, b = uuid.uuid4(), uuid.uuid4()
    cat = build_catalog(
        [
            CategoryRow(a, b, "A", "EXPENSE"),
            CategoryRow(b, a, "B", "EXPENSE"),
        ]
    )

    assert len(cat) == 2


# ---------------------------------------------------------------------------
# De/para da Pluggy
# ---------------------------------------------------------------------------


def test_pix_gets_its_direction_from_the_sign() -> None:
    """A Pluggy não distingue Pix enviado de recebido; o sinal distingue."""
    assert local_label_for(PIX_TRANSFER, Decimal("150.00")) == PIX_RECEIVED_LOCAL
    assert local_label_for(PIX_TRANSFER, Decimal("-150.00")) == PIX_SENT_LOCAL
    # Os rótulos do de/para são os que o catálogo conhece pelo nome.
    assert (PIX_RECEIVED_LOCAL, PIX_SENT_LOCAL) == (PIX_RECEIVED_LABEL, PIX_SENT_LABEL)


def test_unknown_or_absent_category_has_no_translation() -> None:
    assert local_label_for(None, Decimal("-10")) is None
    assert local_label_for("", Decimal("-10")) is None
    assert local_label_for("Categoria Inventada", Decimal("-10")) is None


def test_many_pluggy_categories_can_land_in_one_of_ours() -> None:
    """N:1 — a taxonomia deles é mais fina que a nossa em Educação."""
    targets = {local_label_for(name, Decimal("-1")) for name in ("University", "School")}

    assert targets == {"Educação > Cursos e mensalidades"}


def test_generic_transfer_and_other_are_never_adopted() -> None:
    """TRANSFER tira o valor de todos os totais, e não é inferido por palpite
    (invariante 4); "Other" adotado esconderia uma pergunta."""
    assert "Transfers" not in PLUGGY_TO_LOCAL
    assert "Other" not in PLUGGY_TO_LOCAL


def test_coverage_report_lists_what_is_missing_on_each_side() -> None:
    pluggy = [
        {"id": "1", "description": "Groceries"},
        {"id": "2", "description": PIX_TRANSFER},
        {"id": "3", "description": "Lottery"},
    ]
    local = all_local_targets() - {"Alimentação > Supermercado"} | {"Moradia > Condomínio"}

    report = check_category_map(pluggy_categories=pluggy, local_labels=local)

    assert report.mapped == 2
    assert report.unmatched_pluggy == ["Lottery"]
    assert report.unmapped_local == ["Moradia > Condomínio"]
    assert "'Alimentação > Supermercado' não existe na taxonomia deste tenant" in report.conflicts
    # Chave do de/para que a Pluggy não devolveu: renomeada do lado de lá?
    assert "'Salary' está no de/para mas não veio de GET /categories" in report.conflicts


# ---------------------------------------------------------------------------
# Decisão
# ---------------------------------------------------------------------------


def decide_for(pluggy_category, amount="-50.00", holder=None):
    return decide(
        pluggy_category=pluggy_category,
        amount=Decimal(amount),
        catalog=catalog(),
        counterparty_is_holder=holder,
    )


def test_translated_category_is_adopted_with_its_kind() -> None:
    decision = decide_for("Food delivery")

    assert decision.status == CategorizationStatus.CATEGORIZED
    assert decision.category_id == DELIVERY
    assert decision.kind == "EXPENSE"


def test_card_payment_leaves_the_expense_totals() -> None:
    """Herdar o `kind` é o que impede a fatura de contar duas vezes como gasto."""
    decision = decide_for("Credit card payment")

    assert decision.status == CategorizationStatus.CATEGORIZED
    assert decision.category_id == PAGAMENTO_CARTAO
    assert decision.kind == "TRANSFER"


def test_without_translation_goes_to_review_keeping_the_sign() -> None:
    decision = decide_for("Lottery")

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id is None
    assert decision.kind is None
    assert "Lottery" in (decision.reason or "")


def test_uncategorized_by_pluggy_goes_to_review() -> None:
    decision = decide_for(None)

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id is None


def test_translation_to_a_deactivated_category_goes_to_review() -> None:
    """"Groceries" traduz para Supermercado — que não existe neste catálogo."""
    cat = build_catalog([CategoryRow(ALIMENTACAO, None, "Alimentação", "EXPENSE")])

    decision = decide(pluggy_category="Groceries", amount=Decimal("-1"), catalog=cat)

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id is None


def test_pix_sent_is_a_question_and_counts_as_expense() -> None:
    decision = decide_for(PIX_TRANSFER, amount="-80.00")

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id == PIX_ENVIADO
    assert decision.kind == "EXPENSE"
    assert PIX_SENT_QUESTION in (decision.reason or "")


def test_pix_received_is_a_question_and_counts_as_income() -> None:
    """Só o titular sabe se foi pagamento, reembolso ou dinheiro dele mesmo."""
    decision = decide_for(PIX_TRANSFER, amount="80.00")

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id == PIX_RECEBIDO
    assert decision.kind == "INCOME"
    assert PIX_RECEIVED_QUESTION in (decision.reason or "")


def test_own_transfer_guess_without_evidence_is_a_question_not_a_transfer() -> None:
    """"Same person transfer" é palpite — e um palpite que tiraria o valor de todos
    os totais. Vai para a revisão **sem** mexer no `kind`."""
    decision = decide_for("Same person transfer", holder=None)

    assert decision.status == CategorizationStatus.NEEDS_REVIEW
    assert decision.category_id == CONTA_PROPRIA
    assert decision.kind is None


def test_own_transfer_with_evidence_is_decided() -> None:
    decision = decide_for("Same person transfer", holder=True)

    assert decision.status == CategorizationStatus.CATEGORIZED
    assert decision.kind == "TRANSFER"


def test_question_for_only_speaks_inside_the_review_queue() -> None:
    cat = catalog()

    def ask(status, category_id, holder=None):
        return question_for(
            status=status, category_id=category_id, counterparty_is_holder=holder, catalog=cat
        )

    assert ask("NEEDS_REVIEW", PIX_ENVIADO) == PIX_SENT_QUESTION
    assert ask("NEEDS_REVIEW", PIX_RECEBIDO) == PIX_RECEIVED_QUESTION
    assert ask("NEEDS_REVIEW", CONTA_PROPRIA) == OWN_TRANSFER_QUESTION
    assert ask("NEEDS_REVIEW", CONTA_PROPRIA, holder=True) is None
    assert ask("NEEDS_REVIEW", None) == NO_CATEGORY_QUESTION
    assert ask("CATEGORIZED", PIX_ENVIADO) is None
    assert ask("NEEDS_REVIEW", ALIMENTACAO) is None
    # Categoria desativada depois de gravada: a tela já diz "categoria inativa".
    assert ask("NEEDS_REVIEW", uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# Regras do titular
# ---------------------------------------------------------------------------


def rule(pattern: str, match_type: str = "CONTAINS") -> Rule:
    normalized = normalize_pattern(pattern)
    assert normalized is not None
    return Rule(id=uuid.uuid4(), match_type=match_type, pattern=normalized, category_id=DELIVERY)


def test_rule_matches_ignoring_case_accents_and_spacing() -> None:
    r = rule("joão  da silva")

    assert rule_matches(r, "PIX ENVIADO - JOAO DA SILVA 12/08")
    assert rule_matches(r, "Pix enviado João da   Silva")
    assert not rule_matches(r, "PIX ENVIADO MARIA DA SILVA")


def test_exact_rule_needs_the_whole_description() -> None:
    r = rule("netflix.com", match_type="EXACT")

    assert rule_matches(r, "NETFLIX.COM")
    assert not rule_matches(r, "NETFLIX.COM SAO PAULO")


def test_first_match_respects_the_given_order() -> None:
    specific, generic = rule("ifood mercado"), rule("ifood")

    assert first_match([specific, generic], "IFOOD MERCADO SP") is specific
    assert first_match([generic, specific], "IFOOD MERCADO SP") is generic
    assert first_match([specific], "UBER") is None


def test_pattern_too_short_is_refused() -> None:
    """ "PI" está em todo Pix: uma regra assim engoliria o extrato."""
    assert normalize_pattern(" pi ") is None
    assert normalize_pattern("   ") is None
    assert normalize_pattern("abc") == "ABC"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("PIX ENVIADO 12/08 - FULANO DE TAL", "FULANO DE TAL"),
        ("Pix recebido João da Silva", "JOAO DA SILVA"),
        ("TRANSFERENCIA PIX PARA MARIA 0001 12345-6", "MARIA"),
        ("PADARIA DO ZE LTDA  SAO PAULO BR", "PADARIA DO ZE LTDA SAO PAULO"),
        ("PIX ENVIADO 123", None),
    ],
)
def test_suggested_pattern_keeps_what_repeats(description: str, expected: str | None) -> None:
    assert suggest_pattern(description) == expected
