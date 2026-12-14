"""A taxonomia do tenant, indexada por rótulo qualificado.

O de/para da Pluggy (`app/services/pluggy/category_map.py`) não aponta para um
UUID: aponta para um **rótulo**. Este módulo é o de/para entre os dois, e o único
lugar que sabe como um rótulo é construído.

Rótulo é qualificado — `"Alimentação > Delivery"`, não `"Delivery"` — porque o
índice único de categorias é `(tenant_id, parent_id, name)`: dois pais podem ter
filhas de mesmo nome, e um nome cru mapearia duas categorias diferentes na mesma
string.

A parte pura (`build_catalog`) está separada da consulta (`load_catalog`) porque a
construção de rótulos e a resolução são o que precisa de teste, e testá-las não
deveria exigir banco.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.category import Category

logger = logging.getLogger(__name__)

LABEL_SEPARATOR = " > "

# As categorias que o código conhece pelo nome, num lugar só.
#
# A primeira é para onde vai a transferência entre contas próprias — por evidência
# (`counterparty_is_holder`), e não por palpite —, e é a que o painel tira de todos
# os totais. As outras duas são perguntas: "com o que foi gasto este Pix?" e "de
# quem veio este Pix?". A Pluggy não sabe responder nenhuma das duas, então toda
# adoção delas vai para a revisão (`decide.decide`).
#
# Renomear uma delas na taxonomia desliga o comportamento em silêncio; por isso
# `tests/test_migrations.py` confere que o seed as contém.
OWN_TRANSFER_LABEL = "Transferências > Transferência entre contas próprias"
PIX_SENT_LABEL = "Outros > Pix enviado"
PIX_RECEIVED_LABEL = "Receitas > Pix recebido"


@dataclass(frozen=True)
class CategoryRow:
    """O que `build_catalog` precisa saber de uma categoria. Sem ORM, de propósito."""

    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    kind: str


@dataclass(frozen=True)
class CategoryEntry:
    """Uma categoria já resolvida: rótulo, `kind` e a raiz da sua árvore."""

    id: uuid.UUID
    label: str
    kind: str
    root_id: uuid.UUID


@dataclass(frozen=True)
class CategoryCatalog:
    """Taxonomia de um tenant, indexada pelos acessos que o job e a API fazem."""

    entries: tuple[CategoryEntry, ...] = ()
    by_label: dict[str, CategoryEntry] = field(default_factory=dict)
    by_id: dict[uuid.UUID, CategoryEntry] = field(default_factory=dict)

    @property
    def labels(self) -> list[str]:
        """Rótulos em ordem alfabética — a mesma do seletor da tela."""
        return [entry.label for entry in self.entries]

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def own_transfer(self) -> CategoryEntry | None:
        return self.by_label.get(OWN_TRANSFER_LABEL)

    @property
    def pix_sent(self) -> CategoryEntry | None:
        return self.by_label.get(PIX_SENT_LABEL)

    @property
    def pix_received(self) -> CategoryEntry | None:
        return self.by_label.get(PIX_RECEIVED_LABEL)


def build_catalog(rows: Sequence[CategoryRow]) -> CategoryCatalog:
    """Monta o catálogo a partir das linhas de `categories`. Puro."""
    by_id_row = {row.id: row for row in rows}

    def ancestry(row: CategoryRow) -> list[CategoryRow]:
        """Do ancestral mais alto até a própria linha.

        O `seen` protege contra ciclo: nada no schema impede
        `A.parent_id = B AND B.parent_id = A`, e um ciclo aqui seria recursão
        infinita durante o carregamento do catálogo — o job morreria antes de
        decidir a primeira transação, com um `RecursionError` que não diz nada sobre
        a causa.
        """
        chain: list[CategoryRow] = []
        seen: set[uuid.UUID] = set()
        current: CategoryRow | None = row
        while current is not None and current.id not in seen:
            seen.add(current.id)
            chain.append(current)
            current = by_id_row.get(current.parent_id) if current.parent_id else None
        chain.reverse()
        return chain

    entries: list[CategoryEntry] = []
    by_label: dict[str, CategoryEntry] = {}

    for row in rows:
        chain = ancestry(row)
        label = LABEL_SEPARATOR.join(link.name for link in chain)
        if label in by_label:
            # Impossível com a taxonomia de dois níveis atual, mas manter o índice
            # livre de rótulo ambíguo é o que garante que o de/para da Pluggy nunca
            # vire escolha entre duas categorias.
            logger.warning("rótulo de categoria duplicado, ignorando a segunda: %r", label)
            continue
        entry = CategoryEntry(id=row.id, label=label, kind=row.kind, root_id=chain[0].id)
        entries.append(entry)
        by_label[label] = entry

    entries.sort(key=lambda e: e.label)

    return CategoryCatalog(
        entries=tuple(entries),
        by_label=by_label,
        by_id={entry.id: entry for entry in entries},
    )


async def load_catalog(session: AsyncSession) -> CategoryCatalog:
    """Carrega a taxonomia do tenant corrente. O escopo vem do RLS, não de parâmetro.

    Só categorias ativas: uma categoria desativada pelo usuário não deve voltar a
    ser escolhida pelo de/para nem oferecida na tela. As já gravadas continuam
    apontando para ela — desativar não é apagar.
    """
    result = await session.execute(
        select(Category.id, Category.parent_id, Category.name, Category.kind).where(
            Category.is_active.is_(True), Category.deleted_at.is_(None)
        )
    )
    rows = [
        CategoryRow(id=row.id, parent_id=row.parent_id, name=row.name, kind=row.kind)
        for row in result
    ]
    return build_catalog(rows)
