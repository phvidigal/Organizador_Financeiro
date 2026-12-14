"""De/para entre a taxonomia da Pluggy e a nossa — é ele que categoriza.

Desde dez/2026 não há LLM: a categoria de uma transação é a que a Pluggy atribuiu
(o modelo de machine learning deles), traduzida para a nossa taxonomia por este
dicionário. Regras do titular e correção manual vêm por cima (ver
`app/services/categorization/`).

Chaveado pelo `category` em inglês que vem em cada transação e fica gravado em
`transactions.pluggy_category_name` — não pelo id numérico nem pela tradução: o id
é estável mas ilegível numa revisão de código, e `descriptionTranslated` muda sem
aviso.

**N:1 é permitido**, ao contrário do de/para antigo (1:1, que só servia para
comparar palpites com os do LLM): várias categorias deles podem cair numa nossa.

🔬 As chaves foram tiradas da resposta real de `GET /categories` (130 categorias).
Só entram pares de alta confiança. Categoria da Pluggy **sem** entrada aqui não é
adotada: a transação vai para a revisão. É o erro menos ruim — uma categoria
faltando vira pergunta; uma mapeada errado vira um total errado que ninguém nota.
O relatório (`check_category_map`, `POST /categories/pluggy-map`) lista o que eles
têm e nós ainda não traduzimos.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.category import Category

# Pix: a Pluggy não distingue enviado de recebido — a direção está no sinal.
PIX_TRANSFER = "Transfer - PIX"
PIX_RECEIVED_LOCAL = "Receitas > Pix recebido"
PIX_SENT_LOCAL = "Outros > Pix enviado"

PLUGGY_TO_LOCAL: dict[str, str] = {
    # --- Receitas ---
    "Income": "Receitas",
    "Salary": "Receitas > Salário",
    "Entrepreneurial activities": "Receitas > Freelance / PJ",
    "Proceeds interests and dividends": "Receitas > Rendimentos e investimentos",
    "Non-recurring income": "Receitas > Outras receitas",
    # --- Alimentação ---
    "Food and drinks": "Alimentação",
    "Eating out": "Alimentação > Restaurantes e bares",
    "Food delivery": "Alimentação > Delivery",
    "Groceries": "Alimentação > Supermercado",
    # --- Compras ---
    # 🔬 "Shopping" é balde no extrato real: absorveu compra de investimento e
    # recarga de transporte. Fica, porque a alternativa é mandar 15% do extrato
    # para a revisão; as regras do titular são o conserto.
    "Shopping": "Compras",
    "Electronics": "Compras > Eletrônicos",
    "Clothing": "Compras > Vestuário",
    "Houseware": "Compras > Casa e decoração",
    # --- Educação ---
    "Education": "Educação",
    "Bookstore": "Educação > Livros e materiais",
    # N:1: a taxonomia deles é mais fina que a nossa aqui.
    "Online Courses": "Educação > Cursos e mensalidades",
    "University": "Educação > Cursos e mensalidades",
    "School": "Educação > Cursos e mensalidades",
    # --- Lazer ---
    "Leisure": "Lazer",
    "Cinema, theater and concerts": "Lazer > Eventos e cultura",
    "Digital services": "Lazer > Streaming e assinaturas",
    "Travel": "Lazer > Viagens",
    # --- Moradia ---
    "Housing": "Moradia",
    "Rent": "Moradia > Aluguel / Financiamento",
    "Utilities": "Moradia > Água, luz e gás",
    "Telecommunications": "Moradia > Internet e telefone",
    # --- Saúde ---
    "Healthcare": "Saúde",
    "Pharmacy": "Saúde > Farmácia",
    "Hospital clinics and labs": "Saúde > Consultas e exames",
    "Gyms and fitness centers": "Saúde > Academia e bem-estar",
    "Health insurance": "Saúde > Plano de saúde",
    # --- Serviços financeiros ---
    "Bank fees": "Serviços financeiros > Tarifas bancárias",
    "Taxes": "Serviços financeiros > Impostos",
    "Taxes on investments": "Serviços financeiros > Impostos",
    "Interests charged": "Serviços financeiros > Juros e encargos",
    "Insurance": "Serviços financeiros > Seguros",
    # --- Investimentos ---
    # A Pluggy trata investimento como gasto; nós, como TRANSFER (migration 0003):
    # aplicar não é gastar. O `kind` vem da nossa categoria, não da deles.
    #
    # "Pension" e "Retirement" ficam de fora: qual das duas é PGBL/VGBL e qual é
    # aposentadoria do INSS (que seria receita) não dá para afirmar sem medir.
    "Investments": "Investimentos",
    "Automatic investment": "Investimentos",
    "Fixed income": "Investimentos > Renda fixa",
    "Variable income": "Investimentos > Renda variável",
    "Mutual funds": "Investimentos > Fundos de investimento",
    # --- Transferências ---
    # "Transfers" genérico fica de fora de propósito: TRANSFER tira o valor de
    # todos os totais, e isso nunca é inferido por palpite (invariante 4). Vai para
    # a revisão com o `kind` do sinal.
    #
    # "Same person transfer" é palpite de conta própria: entra, mas
    # `decide.decide` o trata como pergunta enquanto não houver evidência
    # (`counterparty_is_holder`).
    "Credit card payment": "Transferências > Pagamento de cartão",
    "Same person transfer": "Transferências > Transferência entre contas próprias",
    # --- Transporte ---
    "Transportation": "Transporte",
    "Gas stations": "Transporte > Combustível",
    "Vehicle maintenance": "Transporte > Manutenção do veículo",
    "Taxi and ride-hailing": "Transporte > Transporte por aplicativo",
    "Public transportation": "Transporte > Transporte público",
    # "Other" fica de fora: adotar "Não categorizado" como decisão esconderia uma
    # pergunta. A transação vai para a revisão.
}


def local_label_for(pluggy_category: str | None, amount: Decimal) -> str | None:
    """Rótulo qualificado da nossa categoria para o palpite da Pluggy, ou `None`.

    `None` quando a Pluggy não categorizou ou quando não há tradução — nos dois
    casos a transação vai para a revisão.
    """
    if not pluggy_category:
        return None
    if pluggy_category == PIX_TRANSFER:
        return PIX_RECEIVED_LOCAL if amount >= 0 else PIX_SENT_LOCAL
    return PLUGGY_TO_LOCAL.get(pluggy_category)


def all_local_targets() -> set[str]:
    """Todo rótulo nosso que o de/para pode produzir."""
    return {*PLUGGY_TO_LOCAL.values(), PIX_RECEIVED_LOCAL, PIX_SENT_LOCAL}


@dataclass
class CategoryMapReport:
    """Quanto da taxonomia da Pluggy o de/para cobre. Só leitura.

    - `mapped`: categorias da Pluggy que têm destino (o Pix conta uma vez);
    - `unmatched_pluggy`: as que eles têm e nós não traduzimos — transação nelas vai
      para a revisão. É a lista para completar `PLUGGY_TO_LOCAL`;
    - `unmapped_local`: as nossas que nenhuma categoria deles alcança — só regra do
      titular ou correção manual chegam nelas;
    - `conflicts`: destinos do de/para que não existem na taxonomia deste tenant, ou
      chaves do de/para que a Pluggy não devolveu (renomeou?).
    """

    mapped: int = 0
    unmatched_pluggy: list[str] = field(default_factory=list)
    unmapped_local: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


def check_category_map(
    *, pluggy_categories: list[dict[str, Any]], local_labels: set[str]
) -> CategoryMapReport:
    """Confere o de/para contra `GET /categories` e a taxonomia do tenant. Puro.

    Não grava nada: desde que a categoria passou a ser decidida pelo de/para no
    código, `categories.pluggy_category_id` deixou de ser usado.
    """
    report = CategoryMapReport()
    descriptions = {
        str(c["description"]) for c in pluggy_categories if c.get("description")
    }
    translated = {*PLUGGY_TO_LOCAL, PIX_TRANSFER}

    report.mapped = len(descriptions & translated)
    report.unmatched_pluggy = sorted(descriptions - translated)
    missing_upstream = [
        f"'{key}' está no de/para mas não veio de GET /categories"
        for key in translated - descriptions
    ]
    missing_locally = [
        f"'{label}' não existe na taxonomia deste tenant"
        for label in all_local_targets() - local_labels
    ]
    report.conflicts = sorted(missing_upstream + missing_locally)
    report.unmapped_local = sorted(local_labels - all_local_targets())
    return report


async def load_local_labels(session: AsyncSession) -> set[str]:
    """Rótulos qualificados das categorias ativas do tenant corrente (escopo do RLS).

    Monta o rótulo aqui, com um self-join, em vez de importar o catálogo da
    categorização: o pacote da Pluggy não depende do resto do app. A taxonomia tem
    dois níveis, e o mesmo separador de `catalog.LABEL_SEPARATOR`.
    """
    parent = aliased(Category)
    result = await session.execute(
        select(parent.name, Category.name)
        .select_from(Category)
        .join(parent, parent.id == Category.parent_id, isouter=True)
        .where(Category.is_active.is_(True), Category.deleted_at.is_(None))
    )
    return {f"{root} > {name}" if root else name for root, name in result}
