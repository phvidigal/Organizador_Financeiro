// Extrato completo, com correção de categoria por linha.
//
// Não é o dashboard: aqui não há soma nem gráfico de propósito, porque enquanto
// houver transação na fila as transferências ainda contam como receita e
// despesa (ver a invariante do `kind` no CLAUDE.md), e um total nesta tela seria um
// número errado com cara de certo.
//
// A edição por linha existe porque a fila de `/revisao` **não** pega tudo: um
// palpite errado da Pluggy que tem tradução no de/para passa direto e nunca é
// perguntado. Sem um caminho de correção aqui, ele ficaria sem conserto. O editor
// fica fechado até alguém pedir (`RowEditor`) — o extrato é, quase sempre, leitura.
//
// **Transferência entre contas próprias fica oculta por padrão** — o dinheiro não
// saiu de casa, e na leitura do dia a dia é ruído. Um chip a traz de volta, porque
// o extrato também serve para conferir o que o sync gravou.

import type { Metadata } from "next";
import Link from "next/link";

import { BackendDown, PageHead } from "@/components/page-head";
import { EditableRow } from "@/components/row-editor";
import {
  type Account,
  accountLabel,
  amountClass,
  BROWSER_API,
  type Category,
  formatDate,
  formatMoney,
  type Kind,
  KIND_LABEL,
  type Page,
  RULE_APPLIED_PARAM,
  SOURCE_LABEL,
  type Transaction,
} from "@/lib/api";
import { serverFetch } from "@/lib/server";
import { capitalizar, deslocar, mesCorrente, nomeDoDia, nomeDoMes, periodo } from "@/lib/periodo";

export const metadata: Metadata = { title: "Transações" };

const PAGE_SIZE = 100;

// Filtros que atravessam a paginação e a troca de conta. Período e `kind` chegam
// do painel, que abre o extrato de uma categoria no mesmo recorte do total que a
// pessoa clicou. `proprias=mostrar` desliga a ocultação da conta própria.
const FILTROS = [
  "account_id",
  "category_id",
  "date_from",
  "date_to",
  "kind",
  "categorization_status",
  "q",
  "proprias",
] as const;
type Filtros = Partial<Record<(typeof FILTROS)[number], string>>;

// O que vai para a API, na mesma grafia.
const DA_API = [
  "account_id",
  "category_id",
  "date_from",
  "date_to",
  "kind",
  "categorization_status",
  "q",
] as const;

function href(filtros: Filtros, mudancas: Filtros = {}, offset = 0) {
  const q = new URLSearchParams();
  for (const [chave, valor] of Object.entries({ ...filtros, ...mudancas })) {
    if (valor) q.set(chave, valor);
  }
  if (offset > 0) q.set("offset", String(offset));
  const query = q.toString();
  return query ? `/transacoes?${query}` : "/transacoes";
}

const NATUREZAS: { valor: Kind | ""; rotulo: string }[] = [
  { valor: "", rotulo: "todas" },
  { valor: "EXPENSE", rotulo: "saídas" },
  { valor: "INCOME", rotulo: "entradas" },
  { valor: "TRANSFER", rotulo: "transferências" },
];

const SITUACOES = [
  { valor: "", rotulo: "qualquer situação" },
  { valor: "NEEDS_REVIEW", rotulo: "na revisão" },
  { valor: "PENDING", rotulo: "a categorizar" },
  { valor: "FAILED", rotulo: "com falha" },
];

export default async function TransacoesPage({
  searchParams,
}: {
  searchParams: Promise<Filtros & { offset?: string; [RULE_APPLIED_PARAM]?: string }>;
}) {
  const params = await searchParams;
  const offset = Math.max(0, Number(params.offset ?? 0) || 0);
  const filtros: Filtros = {};
  for (const chave of FILTROS) {
    if (params[chave]) filtros[chave] = params[chave];
  }

  // Filtrar por uma categoria é pedir para vê-la — inclusive a conta própria, que é
  // para onde o link do painel leva.
  const ocultarProprias = filtros.proprias !== "mostrar" && !filtros.category_id;

  const recorte = new URLSearchParams();
  for (const chave of DA_API) {
    if (filtros[chave]) recorte.set(chave, filtros[chave]);
  }
  if (ocultarProprias) recorte.set("hide_own_transfers", "true");
  const query = new URLSearchParams(recorte);
  query.set("limit", String(PAGE_SIZE));
  query.set("offset", String(offset));

  const [page, accounts, categories] = await Promise.all([
    serverFetch<Page<Transaction>>(`/transactions?${query}`),
    serverFetch<Account[]>("/accounts"),
    serverFetch<Category[]>("/categories"),
  ]);

  if (!page.ok) return <BackendDown title="Transações" error={page.error} />;

  const contas = new Map(accounts.ok ? accounts.data.map((a) => [a.id, a]) : []);
  const porId = new Map(categories.ok ? categories.data.map((c) => [c.id, c]) : []);

  const { items, total } = page.data;
  const fim = Math.min(offset + PAGE_SIZE, total);
  const temRecorte = FILTROS.some((chave) => chave !== "proprias" && filtros[chave]);
  const regraAplicada = params[RULE_APPLIED_PARAM];

  // Atalhos de período: o mês corrente e o anterior. Um recorte que veio do painel
  // (outro mês) aparece como chip próprio, ativo.
  const esteMes = periodo(mesCorrente());
  const mesPassado = periodo(deslocar(esteMes.mes, -1));
  const periodos = [esteMes, mesPassado];
  const periodoAtivo = periodos.find(
    (p) => p.from === filtros.date_from && p.to === filtros.date_to,
  );
  const outroPeriodo = (filtros.date_from || filtros.date_to) && !periodoAtivo;

  return (
    <main>
      <PageHead
        title="Transações"
        subtitle={
          total === 0
            ? "Nenhum lançamento neste recorte"
            : `${total} lançamento(s)${temRecorte ? " neste recorte" : ""} · exibindo ${offset + 1}–${fim}`
        }
      >
        {/* Link para o backend, não fetch: o navegador baixa o arquivo direto, com o
            nome que a API deu. Mesmo recorte da tela, sem paginação. */}
        <a className="button" href={`${BROWSER_API}/transactions/export.csv?${recorte}`} download>
          Exportar CSV
        </a>
      </PageHead>

      {regraAplicada !== undefined && (
        <p className="notice">
          <span className="notice-icon" aria-hidden="true">
            ✓
          </span>
          <span>
            Regra criada: {regraAplicada} outro(s) lançamento(s) com o mesmo trecho mudaram
            junto. Ela vale também para os próximos — veja em <Link href="/regras">Regras</Link>.
          </span>
        </p>
      )}

      <div className="filters">
        {/* GET puro: a busca vira parte da URL, como os outros filtros, e funciona sem
            JavaScript. Os demais filtros atravessam por campos ocultos. */}
        <form className="search" method="get" action="/transacoes" role="search">
          {FILTROS.filter((chave) => chave !== "q").map(
            (chave) =>
              filtros[chave] && (
                <input key={chave} type="hidden" name={chave} value={filtros[chave]} />
              ),
          )}
          <input
            type="search"
            name="q"
            defaultValue={filtros.q ?? ""}
            placeholder="Buscar na descrição"
            aria-label="Buscar na descrição"
            maxLength={100}
          />
          <button type="submit">Buscar</button>
          {temRecorte && (
            <Link className="button button-ghost" href="/transacoes">
              Limpar filtros
            </Link>
          )}
        </form>

        <div className="chip-group" aria-label="Período">
          <Link
            className={"chip" + (filtros.date_from || filtros.date_to ? "" : " chip-active")}
            href={href(filtros, { date_from: "", date_to: "" })}
          >
            todo o período
          </Link>
          {periodos.map((p) => (
            <Link
              key={p.mes}
              className={"chip" + (periodoAtivo === p ? " chip-active" : "")}
              href={href(filtros, { date_from: p.from, date_to: p.to })}
            >
              {capitalizar(nomeDoMes(p.mes))}
            </Link>
          ))}
          {outroPeriodo && (
            <span className="chip chip-active">
              {formatDate(filtros.date_from ?? null)} a {formatDate(filtros.date_to ?? null)}
            </span>
          )}
        </div>

        <div className="chip-group" aria-label="Natureza e situação">
          {NATUREZAS.map((n) => (
            <Link
              key={n.valor || "todas"}
              className={"chip" + ((filtros.kind ?? "") === n.valor ? " chip-active" : "")}
              href={href(filtros, { kind: n.valor })}
            >
              {n.rotulo}
            </Link>
          ))}
          <span aria-hidden="true" style={{ width: "0.5rem" }} />
          {SITUACOES.map((s) => (
            <Link
              key={s.valor || "qualquer"}
              className={
                "chip" + ((filtros.categorization_status ?? "") === s.valor ? " chip-active" : "")
              }
              href={href(filtros, { categorization_status: s.valor })}
            >
              {s.rotulo}
            </Link>
          ))}
        </div>

        {accounts.ok && accounts.data.length > 0 && (
          <div className="chip-group" aria-label="Conta">
            <Link
              className={"chip" + (filtros.account_id ? "" : " chip-active")}
              href={href(filtros, { account_id: "" })}
            >
              todas as contas
            </Link>
            {accounts.data.map((conta) => (
              <Link
                className={"chip" + (conta.id === filtros.account_id ? " chip-active" : "")}
                key={conta.id}
                href={href(filtros, { account_id: conta.id })}
              >
                {accountLabel(conta)}
              </Link>
            ))}
            {!filtros.category_id && (
              <Link
                className={"chip" + (ocultarProprias ? "" : " chip-active")}
                href={href(filtros, { proprias: ocultarProprias ? "mostrar" : "" })}
              >
                {ocultarProprias
                  ? "mostrar transferências entre suas contas"
                  : "transferências entre suas contas visíveis"}
              </Link>
            )}
          </div>
        )}

        {filtros.category_id && (
          <p className="muted" style={{ margin: 0 }}>
            Categoria: <strong>{porId.get(filtros.category_id)?.label ?? "categoria inativa"}</strong>{" "}
            · <Link href={href(filtros, { category_id: "" })}>tirar o filtro</Link>
          </p>
        )}
      </div>

      {items.length === 0 ? (
        <div className="card">
          {temRecorte ? (
            "Nada neste recorte."
          ) : (
            <>
              Nada aqui ainda. Cadastre uma conexão em <Link href="/conexoes">Conexões</Link>{" "}
              e sincronize.
            </>
          )}
        </div>
      ) : (
        <div className="card card-flush">
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Descrição</th>
                  <th className="hide-mobile">Categoria</th>
                  <th className="num">Valor</th>
                  <th>
                    <span className="sr-only">Corrigir</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.flatMap((t, i) => {
                  const novoDia = i === 0 || items[i - 1].date !== t.date;
                  const categoria = t.category_id
                    ? (porId.get(t.category_id)?.label ?? "categoria inativa")
                    : "sem categoria";
                  return [
                    novoDia && (
                      <tr key={`dia-${t.date}`} className="day">
                        <td colSpan={4}>{capitalizar(nomeDoDia(t.date))}</td>
                      </tr>
                    ),
                    <EditableRow
                      key={t.id}
                      columns={4}
                      transactionId={t.id}
                      currentCategoryId={t.category_id}
                      currentKind={t.kind}
                      suggestedPattern={t.suggested_rule_pattern}
                    >
                      <td className="desc">
                        {t.description_raw}
                        {/* Sem `posted_at` = ainda não compensou. */}
                        {t.posted_at === null && <span className="badge">pendente</span>}
                        {t.counterparty_is_holder && (
                          <span className="badge" title="O outro lado é você, pelo CPF ou nome">
                            sua conta
                          </span>
                        )}
                        <span className="desc-sub">{accountLabel(contas.get(t.account_id), 40)}</span>
                        {/* No celular a coluna de categoria some; ela vem aqui. */}
                        <span className="desc-sub mobile-only">
                          {categoria}
                          {t.categorization_status === "NEEDS_REVIEW" && " · revisar"}
                        </span>
                      </td>
                      <td className="hide-mobile">
                        {categoria}
                        {t.categorization_status === "NEEDS_REVIEW" && (
                          <span className="badge badge-strong">revisar</span>
                        )}
                        <span className="desc-sub">
                          {KIND_LABEL[t.kind]}
                          {t.category_source && <> · {SOURCE_LABEL[t.category_source]}</>}
                          {t.categorization_status === "PENDING" && <> · na fila</>}
                        </span>
                      </td>
                      <td className={"num " + amountClass(t.amount)}>{formatMoney(t.amount)}</td>
                    </EditableRow>,
                  ];
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {(offset > 0 || fim < total) && (
        <div className="pager">
          {offset > 0 ? (
            <Link className="button" href={href(filtros, {}, Math.max(0, offset - PAGE_SIZE))}>
              ← Anteriores
            </Link>
          ) : (
            <span />
          )}
          <span className="muted">
            {offset + 1}–{fim} de {total}
          </span>
          {fim < total ? (
            <Link className="button" href={href(filtros, {}, offset + PAGE_SIZE)}>
              Próximas →
            </Link>
          ) : (
            <span />
          )}
        </div>
      )}

      <p className="hint">
        Corrigir aqui grava a mesma resposta que a tela de{" "}
        <Link href="/revisao">revisão</Link> — e nenhuma sincronização a sobrescreve.
      </p>
    </main>
  );
}
