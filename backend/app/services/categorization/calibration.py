"""A confiança do LLM contra as respostas do titular.

`categorization_reviews` guarda, para cada resposta, a categoria e a confiança que
o LLM tinha dado antes. Comparar as duas é a única medida de acerto do sistema — e
é o que decide se `decide.LOW_CONFIDENCE = 0.70` está no lugar certo:

* se a faixa logo acima do limiar acerta pouco, ele está baixo demais, e erros com
  confiança "alta" passam sem pergunta;
* se a faixa logo abaixo acerta quase sempre, ele está alto demais, e a fila de
  revisão pergunta o que o modelo já sabia.

Só as revisões de decisão do LLM entram (`previous_source = 'LLM'`). A segunda
resposta à mesma linha tem `previous_source = 'MANUAL'`, a de uma linha decidida
por regra tem `'RULE'`, e nenhuma das duas diz nada sobre o modelo.

"Confirmou" é a mesma categoria. A natureza sobreposta na resposta não conta como
erro: o modelo escolhe categoria, e o `kind` vem dela.

A conta (`calibrate`) é pura; a consulta (`load_calibration`) só lê os pares.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization_review import CategorizationReview
from app.models.enums import CategorySource
from app.services.categorization.decide import LOW_CONFIDENCE

# As fronteiras das faixas. O limiar atual é uma delas de propósito: a pergunta é
# justamente como se comportam as duas faixas vizinhas a ele.
BUCKET_EDGES: tuple[Decimal, ...] = (Decimal("0.50"), LOW_CONFIDENCE, Decimal("0.90"))

_FLOOR = Decimal("0.00")
_CEILING = Decimal("1.00")


@dataclass
class CalibrationBucket:
    """Uma faixa `[lower, upper)`; a última inclui o 1."""

    lower: Decimal
    upper: Decimal
    reviews: int = 0
    confirmed: int = 0


@dataclass
class Calibration:
    threshold: Decimal
    buckets: list[CalibrationBucket]
    # Resposta a decisão do LLM sem número — resposta inutilizável, que vai para a
    # revisão sem confiança. Conta no total, fora das faixas.
    without_confidence: CalibrationBucket
    reviews: int = 0
    confirmed: int = 0
    edges: tuple[Decimal, ...] = field(default=BUCKET_EDGES)


def _empty_buckets() -> list[CalibrationBucket]:
    bounds = (_FLOOR, *BUCKET_EDGES, _CEILING)
    return [
        CalibrationBucket(lower=lo, upper=hi)
        for lo, hi in zip(bounds, bounds[1:], strict=False)
    ]


def calibrate(pairs: Iterable[tuple[Decimal | None, bool]]) -> Calibration:
    """`pairs`: (confiança anterior, confirmou?) de cada resposta. Puro."""
    buckets = _empty_buckets()
    without = CalibrationBucket(lower=_FLOOR, upper=_FLOOR)
    result = Calibration(threshold=LOW_CONFIDENCE, buckets=buckets, without_confidence=without)

    for confidence, confirmed in pairs:
        if confidence is None:
            target = without
        else:
            # A última faixa fecha no 1; as outras são abertas em cima.
            target = next((b for b in buckets if confidence < b.upper), buckets[-1])
        target.reviews += 1
        target.confirmed += int(confirmed)
        result.reviews += 1
        result.confirmed += int(confirmed)
    return result


async def load_calibration(session: AsyncSession) -> Calibration:
    """Os pares do tenant corrente. O escopo vem do RLS."""
    result = await session.execute(
        select(
            CategorizationReview.previous_confidence,
            CategorizationReview.previous_category_id.is_not_distinct_from(
                CategorizationReview.new_category_id
            ),
        ).where(CategorizationReview.previous_source == CategorySource.LLM.value)
    )
    return calibrate(result.tuples())


__all__ = ["BUCKET_EDGES", "Calibration", "CalibrationBucket", "calibrate", "load_calibration"]
