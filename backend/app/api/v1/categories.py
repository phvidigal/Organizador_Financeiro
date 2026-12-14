"""Categorias e o de/para com a taxonomia da Pluggy."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_pluggy_client
from app.core.tenancy import get_tenant_session
from app.schemas.category import CategoryRead
from app.schemas.connection import CategoryMapReportRead
from app.services.categorization.catalog import load_catalog
from app.services.pluggy.category_map import check_category_map, load_local_labels
from app.services.pluggy.client import PluggyClient

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("", response_model=list[CategoryRead])
async def list_categories(
    session: AsyncSession = Depends(get_tenant_session),
) -> list[CategoryRead]:
    """A taxonomia do titular, em rótulos qualificados e ordenados.

    Reusa `load_catalog` — o mesmo carregamento em que o de/para da Pluggy resolve
    os rótulos. Não é economia de código: é o que garante que o seletor da tela
    ofereça exatamente as categorias que a categorização automática pode produzir.
    Duas listas construídas por caminhos diferentes divergiriam na primeira
    categoria criada, e a correção deixaria de ser comparável com o palpite.

    Só categorias ativas, portanto: desativada some daqui como some do de/para.
    Transação que aponte para uma delas fica sem rótulo resolvível — a interface
    mostra "categoria inativa" em vez de inventar um nome.
    """
    catalog = await load_catalog(session)
    return [
        CategoryRead(
            id=entry.id,
            label=entry.label,
            kind=entry.kind,
            root_id=entry.root_id,
        )
        for entry in catalog.entries
    ]


@router.post("/pluggy-map", response_model=CategoryMapReportRead)
async def refresh_pluggy_map(
    session: AsyncSession = Depends(get_tenant_session),
    client: PluggyClient = Depends(get_pluggy_client),
) -> CategoryMapReportRead:
    """Confere a cobertura do de/para contra `GET /categories`. Só leitura.

    O sync já faz isso, mas avulso é o que permite editar `PLUGGY_TO_LOCAL` e ver
    o efeito sem esperar a próxima sincronização.

    O relatório é o insumo para completar o dicionário: `unmatched_pluggy` lista o
    que a Pluggy tem e nós não traduzimos — transação nelas vai para a revisão —, e
    `unmapped_local` lista as nossas que nenhuma categoria deles alcança.
    """
    report = check_category_map(
        pluggy_categories=await client.list_categories(),
        local_labels=await load_local_labels(session),
    )
    return CategoryMapReportRead(**vars(report))
