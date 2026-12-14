"""Schema de categoria.

Espelha `CategoryEntry` de `app/services/categorization/catalog.py`, e não o modelo
`Category`, de propósito: é o mesmo catálogo em que o de/para da Pluggy resolve os
rótulos. **O humano escolhe da mesma lista que a categorização automática pode
produzir** — com duas listas, a correção deixaria de ser comparável ao palpite.
"""

import uuid

from pydantic import BaseModel


class CategoryRead(BaseModel):
    id: uuid.UUID

    # Rótulo qualificado: "Alimentação > Delivery", não "Delivery". O índice único
    # é `(tenant_id, parent_id, name)`, então nome cru pode ser ambíguo entre dois
    # pais — e a hierarquia chega à interface sem um segundo campo.
    label: str

    # INCOME / EXPENSE / TRANSFER. A transação herda este valor ao ser categorizada,
    # e é o default que a tela de revisão oferece — sobreponível pelo titular.
    kind: str

    # Raiz da árvore desta categoria. Serve para agrupar o seletor por `<optgroup>`
    # sem o cliente ter de reconstruir a hierarquia a partir do rótulo.
    root_id: uuid.UUID
