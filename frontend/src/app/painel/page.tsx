// O dashboard: quanto entrou, quanto saiu e para onde foi, mês a mês.
//
// **Nenhum total é calculado aqui.** Tudo sai de `GET /dashboard/summary` e de
// `GET /dashboard/monthly`, que somam por `kind` e deixam `TRANSFER` de fora —
// pagamento de fatura e aplicação não são gasto. A transferência entre contas
// próprias sai até do bloco de transferências e vira uma nota. O cliente só formata,
// e a única conta que faz é a proporção de cada categoria para desenhar a barra.
//
// **O número provisório é declarado, não escondido.** Linha que ainda espera a
// categorização ou a revisão entra no total com o `kind` que tem — tirá-la esconderia gasto real
// —, e a tela diz quanto do total ela representa. É o que impede um "gastei R$ X"
// de parecer certo quando metade dele é palpite.

import type { Metadata } from "next";
import Link from "next/link";

import { BackendDown, PageHead } from "@/components/page-head";
import { TrendChart } from "@/components/trend-chart";
import {
  type Account,
  accountLabel,
  amountClass,
  type DashboardSummary,
  formatDate,
  formatMoney,
  type Kind,
  type KindTotal,
  type Money,
  type MonthlySeries,
  type RootTotal,
} from "@/lib/api";
import { serverFetch } from "@/lib/server";
import { capitalizar, deslocar, nomeDoMes, type Periodo, periodo } from "@/lib/periodo";

export const metadata: Metadata = { title: "Painel" };

// Meses da tendência, contando o aberto.
const TENDENCIA_MESES = 6;

const PERCENT = new Intl.NumberFormat("pt-BR", {
  style: "percent",
  maximumFractionDigits: 1,
});

/** Proporção só para desenhar: `null` quando o total é zero ou o sinal diverge
 *  (uma categoria cujos estornos superam as compras não tem "fatia" do gasto). */
function proporcao(parte: Money, total: Money): number | null {
  const t = Number(total);
  if (t === 0) return null;
  const r = Number(parte) / t;
  return r > 0 ? Math.min(r, 1) : null;
}

function painelHref(mes: string, accountId?: string) {
  const q = new URLSearchParams({ mes });
  if (accountId) q.set("account_id", accountId);
  return `/painel?${q}`;
}

export default async function PainelPage({
  searchParams,
}: {
  searchParams: Promise<{ mes?: string; account_id?: string }>;
}) {
  const params = await searchParams;
  const p = periodo(params.mes);
  const accountId = params.account_id;

  const query = new URLSearchParams({ date_from: p.from, date_to: p.to });
  const serie = new URLSearchParams({
    date_from: `${deslocar(p.mes, -(TENDENCIA_MESES - 1))}-01`,
    date_to: p.to,
  });
  if (accountId) {
    query.set("account_id", accountId);
    serie.set("account_id", accountId);
  }

  const [summary, accounts, monthly] = await Promise.all([
    serverFetch<DashboardSummary>(`/dashboard/summary?${query}`),
    serverFetch<Account[]>("/accounts"),
    serverFetch<MonthlySeries>(`/dashboard/monthly?${serie}`),
  ]);

  if (!summary.ok) return <BackendDown title="Painel" error={summary.error} />;

  const s = summary.data;
  const { pending, needs_review, failed } = s.undecided;
  const semDecisao = pending + needs_review + failed;
  const vazio =
    s.income.count +
      s.expense.count +
      s.transfer.count +
      s.own_transfer.count +
      s.other_currency_count ===
    0;
  // O link leva ao mesmo recorte do número: só a conta própria que saiu dos totais
  // (`kind = TRANSFER`), não a sugestão que ainda espera resposta.
  const extratoDaContaPropria = s.own_transfer_category_id
    ? `/transacoes?${new URLSearchParams({
        category_id: s.own_transfer_category_id,
        date_from: p.from,
        date_to: p.to,
        kind: "TRANSFER",
        ...(accountId ? { account_id: accountId } : {}),
      })}`
    : null;
  const conta = accounts.ok ? accounts.data.find((a) => a.id === accountId) : undefined;

  return (
    <main>
      <PageHead
        title="Painel"
        subtitle={
          <>
            {capitalizar(nomeDoMes(p.mes))}
            {conta ? ` · ${accountLabel(conta, 40)}` : " · todas as contas"}
          </>
        }
      >
        <nav className="month-nav" aria-label="Mês">
          <Link href={painelHref(deslocar(p.mes, -1), accountId)} aria-label="Mês anterior">
            ←
          </Link>
          <span className="month">{capitalizar(nomeDoMes(p.mes))}</span>
          <Link href={painelHref(deslocar(p.mes, 1), accountId)} aria-label="Próximo mês">
            →
          </Link>
        </nav>
      </PageHead>

      {accounts.ok && accounts.data.length > 1 && (
        <div className="chip-group" style={{ marginBottom: "1rem" }}>
          <Link className={"chip" + (accountId ? "" : " chip-active")} href={painelHref(p.mes)}>
            todas as contas
          </Link>
          {accounts.data.map((c) => (
            <Link
              className={"chip" + (c.id === accountId ? " chip-active" : "")}
              key={c.id}
              href={painelHref(p.mes, c.id)}
            >
              {accountLabel(c)}
            </Link>
          ))}
        </div>
      )}

      {vazio ? (
        <SemLancamentos mes={p.mes} latest={s.latest_date} accountId={accountId} />
      ) : (
        <>
          <div className="cards">
            <Total titulo="Receitas" valor={s.income} />
            <Total titulo="Despesas" valor={s.expense} />
            <div className="card">
              <h2>Resultado</h2>
              <div className={"kpi" + (s.net.startsWith("-") ? " kpi-negative" : "")}>
                {formatMoney(s.net)}
              </div>
              <p className="kpi-note">receitas menos despesas · transferências fora</p>
            </div>
            {/* Fotografia, não fluxo: não fecha com o resultado do mês, e o texto diz
                isso — num app de finanças "saldo" é o que está na conta, e a
                comparação com o aplicativo do banco é inevitável. */}
            {s.current_balance !== null && (
              <div className="card">
                <h2>Saldo em conta</h2>
                <div className={"kpi" + (s.current_balance.startsWith("-") ? " kpi-negative" : "")}>
                  {formatMoney(s.current_balance)}
                </div>
                <p className="kpi-note">
                  agora, não no mês · {accountId ? "nesta conta" : "contas correntes, sem cartão"}
                  {s.balance_updated_at && <> · coleta de {formatDate(s.balance_updated_at)}</>}
                </p>
              </div>
            )}
          </div>

          {semDecisao > 0 && (
            <p className="notice">
              <span className="notice-icon" aria-hidden="true">
                i
              </span>
              <span>
                {semDecisao} lançamento(s) deste mês ainda sem decisão
                {needs_review > 0 && (
                  <>
                    {" "}
                    · <Link href="/revisao">{needs_review} aguardando você na revisão</Link>
                  </>
                )}
                {pending > 0 && <> · {pending} a categorizar</>}
                {failed > 0 && <> · {failed} com falha</>}. Já estão nos totais, com valor e
                natureza provisórios — até a categorização, uma transferência conta como
                gasto.
              </span>
            </p>
          )}

          {s.other_currency_count > 0 && (
            <p className="notice notice-warn">
              <span className="notice-icon" aria-hidden="true">
                !
              </span>
              <span>
                {s.other_currency_count} lançamento(s) em moeda diferente de{" "}
                {s.currency_code} ficaram fora dos totais.
              </span>
            </p>
          )}

          {monthly.ok && (
            <section className="card">
              <h2>Últimos {TENDENCIA_MESES} meses</h2>
              <TrendChart
                months={monthly.data.months}
                selected={p.mes}
                hrefFor={(mes) => painelHref(mes, accountId)}
              />
            </section>
          )}

          <div className="panel-grid">
            <Quebra
              titulo="Para onde foi"
              kind="EXPENSE"
              raizes={s.expense_by_category}
              total={s.expense.total}
              periodo={p}
              accountId={accountId}
            />
            <Quebra
              titulo="De onde veio"
              kind="INCOME"
              raizes={s.income_by_category}
              total={s.income.total}
              periodo={p}
              accountId={accountId}
            />
          </div>

          {(s.transfer.count > 0 || s.own_transfer.count > 0) && (
            <section className="card">
              <h2>Fora dos totais</h2>
              {s.transfer.count > 0 && (
                <>
                  <p style={{ margin: 0 }}>
                    {s.transfer.count} transferência(s) — dinheiro que só mudou de lugar:
                    pagamento de fatura, aplicação e resgate. Entrou{" "}
                    <strong>{formatMoney(s.transfer.inflow)}</strong>, saiu{" "}
                    <strong>{formatMoney(s.transfer.outflow)}</strong>.
                  </p>
                  <details>
                    <summary>ver por categoria</summary>
                    <QuebraTabela
                      kind="TRANSFER"
                      raizes={s.transfer_by_category}
                      total={null}
                      periodo={p}
                      accountId={accountId}
                    />
                  </details>
                </>
              )}
              {s.own_transfer.count > 0 && (
                <p style={{ marginBottom: 0 }}>
                  {s.own_transfer.count} transferência(s) entre suas contas não entram em
                  nada — o dinheiro não saiu de casa. Saiu{" "}
                  <strong>{formatMoney(s.own_transfer.outflow)}</strong>, entrou{" "}
                  <strong>{formatMoney(s.own_transfer.inflow)}</strong>
                  {s.own_transfer.undecided_count > 0 && (
                    <> ({s.own_transfer.undecided_count} ainda sem decisão)</>
                  )}
                  .{" "}
                  {extratoDaContaPropria && <Link href={extratoDaContaPropria}>ver quais</Link>}
                </p>
              )}
            </section>
          )}
        </>
      )}
    </main>
  );
}

function Total({ titulo, valor }: { titulo: string; valor: KindTotal }) {
  return (
    <div className="card">
      <h2>{titulo}</h2>
      <div className="kpi">{formatMoney(valor.total)}</div>
      <p className="kpi-note">
        {valor.count} lançamento(s)
        {valor.undecided_count > 0 && (
          <>
            {" "}
            · inclui {formatMoney(valor.undecided_total)} sem decisão ({valor.undecided_count})
          </>
        )}
      </p>
    </div>
  );
}

type QuebraProps = {
  kind: Kind;
  raizes: RootTotal[];
  // `null` esconde a coluna de proporção: transferência não é fatia de nada.
  total: Money | null;
  periodo: Periodo;
  accountId?: string;
};

function Quebra({ titulo, ...props }: QuebraProps & { titulo: string }) {
  return (
    <section className="card card-flush">
      <h2 className="card-title" style={{ padding: "1rem 1.25rem 0" }}>
        {titulo}
      </h2>
      {props.raizes.length === 0 ? (
        <p className="muted" style={{ padding: "0 1.25rem 0.5rem" }}>
          Nada neste mês.
        </p>
      ) : (
        <QuebraTabela {...props} />
      )}
    </section>
  );
}

function QuebraTabela({ kind, raizes, total, periodo, accountId }: QuebraProps) {
  if (raizes.length === 0) return null;

  // Leva ao extrato filtrado pela categoria, no mesmo período e `kind`: é o caminho
  // de "por que esse número?" até a linha que se corrige.
  const extratoHref = (categoryId: string) => {
    const q = new URLSearchParams({
      category_id: categoryId,
      date_from: periodo.from,
      date_to: periodo.to,
      kind,
    });
    if (accountId) q.set("account_id", accountId);
    return `/transacoes?${q}`;
  };

  return (
    <div className="table-scroll">
      <table className="table breakdown">
        <tbody>
          {raizes.map((raiz) => {
            const fatia = total === null ? null : proporcao(raiz.total, total);
            // Uma folha só, com o nome da própria raiz: repetir a linha embaixo
            // seria ruído.
            const soARaiz =
              raiz.children.length === 1 && raiz.children[0].label === raiz.label;
            return [
              <tr key={raiz.root_id ?? raiz.label} className="root">
                <td>
                  {soARaiz && raiz.children[0].category_id ? (
                    <Link href={extratoHref(raiz.children[0].category_id)}>{raiz.label}</Link>
                  ) : (
                    raiz.label
                  )}
                  {raiz.undecided_count > 0 && (
                    <span className="badge">{raiz.undecided_count} sem decisão</span>
                  )}
                </td>
                <td className="bar-cell">
                  {fatia !== null && (
                    <div className="bar-track" title={PERCENT.format(fatia)}>
                      <div
                        className={"bar " + (kind === "INCOME" ? "bar-income" : "bar-expense")}
                        style={{ width: `${fatia * 100}%` }}
                      />
                    </div>
                  )}
                </td>
                <td className="num muted">{fatia !== null ? PERCENT.format(fatia) : ""}</td>
                <td className={"num " + amountClass(raiz.total)}>{formatMoney(raiz.total)}</td>
              </tr>,
              ...(soARaiz
                ? []
                : raiz.children.map((filha) => (
                    <tr key={`${raiz.root_id ?? raiz.label}:${filha.category_id}`} className="child">
                      <td>
                        {filha.category_id ? (
                          <Link href={extratoHref(filha.category_id)}>{filha.name}</Link>
                        ) : (
                          filha.name
                        )}
                        <span className="muted"> · {filha.count}</span>
                      </td>
                      {/* `bar-cell` mesmo vazia: some junto com a da raiz no
                          celular, senão a linha filha fica com uma coluna a mais. */}
                      <td className="bar-cell" />
                      <td />
                      <td className="num">{formatMoney(filha.total)}</td>
                    </tr>
                  ))),
            ];
          })}
        </tbody>
      </table>
    </div>
  );
}

function SemLancamentos({
  mes,
  latest,
  accountId,
}: {
  mes: string;
  latest: string | null;
  accountId?: string;
}) {
  const mesDoUltimo = latest?.slice(0, 7);
  return (
    <div className="card">
      <p style={{ marginTop: 0 }}>Nenhum lançamento em {nomeDoMes(mes)}.</p>
      {latest && mesDoUltimo && mesDoUltimo !== mes ? (
        <p className="muted" style={{ marginBottom: 0 }}>
          O mais recente é de {formatDate(latest)} —{" "}
          <Link href={painelHref(mesDoUltimo, accountId)}>ver {nomeDoMes(mesDoUltimo)}</Link>.
          A coleta é da Pluggy, a cada ~24h; o que ela ainda não trouxe não está aqui.
        </p>
      ) : (
        !latest && (
          <p className="muted" style={{ marginBottom: 0 }}>
            Nada sincronizado ainda. Cadastre uma conexão em{" "}
            <Link href="/conexoes">Conexões</Link>.
          </p>
        )
      )}
    </div>
  );
}
