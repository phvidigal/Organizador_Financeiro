"""A regra que separa `CATEGORIZED` de `NEEDS_REVIEW`. Pura.

A categoria vem da Pluggy, traduzida pelo de/para
(`app/services/pluggy/category_map.py`). Não há confiança: o palpite deles é
adotado quando há tradução, e vira pergunta em três casos:

1. **sem tradução** — a Pluggy não categorizou, ou a categoria dela não tem par
   na nossa taxonomia. A linha fica sem categoria e com o `kind` do sinal;
2. **Pix** — a Pluggy não sabe com o que foi gasto um Pix enviado, nem de quem
   veio um recebido. Só o titular sabe; a resposta dele costuma virar regra;
3. **conta própria sem evidência** — "Same person transfer" é palpite, e um
   palpite que tiraria o valor de todos os totais (invariante 4). Só a
   evidência (`counterparty_is_holder`) decide sozinha.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from app.models.enums import CategorizationStatus
from app.services.categorization.catalog import CategoryCatalog, CategoryEntry
from app.services.pluggy.category_map import local_label_for

# O que a tela pergunta. Fonte única: `decide` usa para mandar a linha à revisão,
# e `question_for` para a tela dizer o que está sendo perguntado.
PIX_SENT_QUESTION = "Com o que foi gasto este Pix?"
PIX_RECEIVED_QUESTION = "De quem veio este Pix?"
OWN_TRANSFER_QUESTION = "Esta transferência foi entre contas suas?"
NO_CATEGORY_QUESTION = "A Pluggy não soube categorizar. O que foi?"


@dataclass(frozen=True)
class Decision:
    """O que será gravado. `kind=None` significa "não mexa no que já está lá"."""

    status: CategorizationStatus
    category_id: uuid.UUID | None = None
    kind: str | None = None
    # Só para log e para o resumo da execução; não vai para o banco.
    reason: str | None = None


def _question(
    entry: CategoryEntry | None,
    *,
    catalog: CategoryCatalog,
    counterparty_is_holder: bool | None,
) -> str | None:
    """A pergunta que esta categoria representa, se for uma."""
    if entry is None:
        return NO_CATEGORY_QUESTION
    if catalog.pix_sent is not None and entry.id == catalog.pix_sent.id:
        return PIX_SENT_QUESTION
    if catalog.pix_received is not None and entry.id == catalog.pix_received.id:
        return PIX_RECEIVED_QUESTION
    own = catalog.own_transfer
    if own is not None and entry.id == own.id and counterparty_is_holder is not True:
        return OWN_TRANSFER_QUESTION
    return None


def question_for(
    *,
    status: str,
    category_id: uuid.UUID | None,
    counterparty_is_holder: bool | None,
    catalog: CategoryCatalog,
) -> str | None:
    """O que a revisão pergunta ao titular sobre esta linha. `None` fora da fila."""
    if status != CategorizationStatus.NEEDS_REVIEW:
        return None
    entry = catalog.by_id.get(category_id) if category_id is not None else None
    if category_id is not None and entry is None:
        # Categoria desativada depois de gravada: a tela já mostra "categoria
        # inativa", e inventar uma pergunta aqui só confundiria.
        return None
    return _question(entry, catalog=catalog, counterparty_is_holder=counterparty_is_holder)


def decide(
    *,
    pluggy_category: str | None,
    amount: Decimal,
    catalog: CategoryCatalog,
    counterparty_is_holder: bool | None = None,
) -> Decision:
    """Traduz o palpite da Pluggy na decisão de gravação."""
    label = local_label_for(pluggy_category, amount)
    entry = catalog.by_label.get(label) if label is not None else None

    if entry is None:
        # Sem tradução, ou a tradução aponta para uma categoria desativada. O `kind`
        # fica o do sinal (`None` = não mexa): até a resposta, um gasto continua
        # sendo gasto.
        reason = (
            "a Pluggy não categorizou"
            if not pluggy_category
            else f"sem de/para para {pluggy_category!r}"
        )
        return Decision(status=CategorizationStatus.NEEDS_REVIEW, reason=reason)

    question = _question(entry, catalog=catalog, counterparty_is_holder=counterparty_is_holder)
    if question is not None:
        own = catalog.own_transfer
        return Decision(
            status=CategorizationStatus.NEEDS_REVIEW,
            category_id=entry.id,
            # Conta própria sem evidência mantém o `kind` do sinal: até o titular
            # confirmar, o valor continua nos totais — o erro oposto esconderia
            # receita ou gasto real (invariante 4). Os dois Pix herdam o `kind` da
            # categoria (despesa e receita), que é o que o sinal já dizia.
            kind=None if own is not None and entry.id == own.id else entry.kind,
            reason=f"pergunta ao titular: {question}",
        )

    return Decision(
        status=CategorizationStatus.CATEGORIZED,
        category_id=entry.id,
        # Herdar o `kind` da categoria é o que tira o pagamento de fatura e a
        # aplicação em investimento dos totais de despesa.
        kind=entry.kind,
    )
