"""De/para entre a taxonomia da Pluggy e a nossa — contra o banco.

A tradução em si é pura e está coberta em `test_categorization_pure.py`. Aqui fica
o que só o banco responde: se os destinos do de/para existem na taxonomia semeada
pela migration, e se o relatório de cobertura lê os rótulos certos sob RLS.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import DEFAULT_TENANT_ID
from app.services.pluggy.category_map import (
    all_local_targets,
    check_category_map,
    load_local_labels,
)
from app.services.pluggy.client import _loads
from tests.conftest import TENANT_A
from tests.pluggy_fixtures import CATEGORIES_JSON

pytestmark = pytest.mark.asyncio(loop_scope="session")

PLUGGY_CATEGORIES = _loads(CATEGORIES_JSON.encode())["results"]


async def test_every_target_of_the_map_exists_in_the_seeded_taxonomy(
    admin_session: AsyncSession,
) -> None:
    """Guarda contra o de/para envelhecer em silêncio.

    Renomear uma categoria semeada deixaria a entrada correspondente apontando para
    o vazio, e toda transação dela iria para a revisão sem nenhum erro. Aqui isso
    vira um teste vermelho.
    """
    rows = await admin_session.execute(
        text(
            "SELECT coalesce(p.name || ' > ', '') || c.name AS label FROM categories c "
            "LEFT JOIN categories p ON p.id = c.parent_id WHERE c.tenant_id = :t"
        ),
        {"t": str(DEFAULT_TENANT_ID)},
    )
    seeded = {row.label for row in rows}
    assert seeded, "o seed do tenant padrão sumiu"

    missing = sorted(all_local_targets() - seeded)
    assert not missing, f"o de/para aponta para categorias que não existem: {missing}"


async def test_local_labels_are_qualified_and_scoped_to_the_tenant(
    admin_session: AsyncSession, tenants, app_tenant_session
) -> None:
    tenant_a, _ = tenants
    await admin_session.execute(
        text(
            "INSERT INTO categories (id, tenant_id, parent_id, name, kind) VALUES "
            "('00000000-0000-0000-0000-00000000c0a1', :t, NULL, 'Alimentação', 'EXPENSE'), "
            "('00000000-0000-0000-0000-00000000c0a2', :t, "
            "'00000000-0000-0000-0000-00000000c0a1', 'Supermercado', 'EXPENSE'), "
            "('00000000-0000-0000-0000-00000000c0a3', :t, NULL, 'Desativada', 'EXPENSE')"
        ),
        {"t": str(tenant_a)},
    )
    await admin_session.execute(
        text("UPDATE categories SET is_active = false WHERE name = 'Desativada'")
    )
    await admin_session.commit()

    async with app_tenant_session(TENANT_A) as session:
        labels = await load_local_labels(session)

    # O seed do tenant padrão não aparece: o RLS escopa a leitura.
    assert labels == {"Alimentação", "Alimentação > Supermercado"}


async def test_report_reads_the_fixture_taxonomy(
    admin_session: AsyncSession, tenants, app_tenant_session
) -> None:
    """O fixture traz "Food and drinks" e "Income": os dois têm tradução."""
    async with app_tenant_session(TENANT_A) as session:
        report = check_category_map(
            pluggy_categories=PLUGGY_CATEGORIES,
            local_labels=await load_local_labels(session),
        )

    descriptions = {c["description"] for c in PLUGGY_CATEGORIES}
    assert report.mapped == len(descriptions - set(report.unmatched_pluggy))
    # Tenant de teste sem taxonomia: todo destino do de/para é conflito, e nada se
    # cala sobre isso.
    assert "'Receitas' não existe na taxonomia deste tenant" in report.conflicts
