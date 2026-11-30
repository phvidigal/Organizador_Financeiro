// A fila de revisão — a tela mais importante da Fase 4.
//
// O que ela produz não é conforto de uso: é `category_source = 'MANUAL'`, que é ao
// mesmo tempo a correção do titular, a base das regras e a única régua para medir o
// acerto do LLM. O quadro de calibração no fim da página é essa régua, lida de
// `categorization_reviews`.
//
// **Os motivos de revisão aparecem como fatos crus, não como veredito.** A regra
// que manda uma linha para cá vive em `decide.decide`, no backend: confiança abaixo
// do limiar, discordância de raiz com a Pluggy, ou uma escolha que **é** uma
// pergunta ("Pix enviado", conta própria sem evidência). Reimplementá-la aqui
// criaria uma segunda cópia que diverge da primeira sem ninguém notar — então a
// pergunta vem pronta do backend (`review_question`), e o resto são os números.

import type { Metadata } from "next";
import Link from "next/link";

import { CategorizeButton } from "@/components/categorize-button";
import { CategoryPicker } from "@/components/category-picker";
import { BackendDown, PageHead } from "@/components/page-head";
import {
  type Account,
  accountLabel,
  amountClass,
  type Calibration,
  type CalibrationBucket,
  type Category,
  type CategorizationStatusRead,
  formatConfidence,
  formatDate,
  formatMoney,
  KIND_LABEL,
  type Page,
  RULE_APPLIED_PARAM,
  serverFetch,
  type Transaction,
} from "@/lib/api";

export const metadata: Metadata = { title: "Revisão" };

const PAGE_SIZE = 50;

// Abaixo disso, a taxa de acerto de uma faixa oscila demais para orientar o limiar.
const AMOSTRA_MINIMA = 20;

export default async function RevisaoPage({
  searchParams,
}: {
  searchParams: Promise<{ offset?: string; [RULE_APPLIED_PARAM]?: string }>;
}) {
  const params = await searchParams;
  const offset = Math.max(0, Number(params.offset ?? 0) || 0);
  const regraAplicada = params[RULE_APPLIED_PARAM];

  const query = new URLSearchParams({
    categorization_status: "NEEDS_REVIEW",
    limit: String(PAGE_SIZE),
    offset: String(offset),
  });

  const [page, categories, accounts, status, calibration] = await Promise.all([
    serverFetch<Page<Transaction>>(`/transactions?${query}`),
    serverFetch<Category[]>("/categories"),
    serverFetch<Account[]>("/accounts"),
    serverFetch<CategorizationStatusRead>("/categorization/status"),
    serverFetch<Calibration>("/categorization/calibration"),
  ]);

  // Sem a taxonomia não há o que oferecer, e sem a fila não há o que responder: as
  // duas são bloqueantes, ao contrário de contas, contadores e calibração.
  if (!page.ok) return <BackendDown title="Revisão" error={page.error} />;
  if (!categories.ok) return <BackendDown title="Revisão" error={categories.error} />;

  const porId = new Map(categories.data.map((c) => [c.id, c]));
  const contas = new Map(accounts.ok ? accounts.data.map((a) => [a.id, a]) : []);

  const { items, total } = page.data;
  const fim = Math.min(offset + PAGE_SIZE, total);
  const fila = status.ok ? status.data.queue : null;

  return (
    <main>
      <PageHead
        title="Revisão"
        subtitle={
          <>
            {total === 0
              ? "Nada aguardando resposta"
              : `${total} lançamento(s) esperando você · exibindo ${offset + 1}–${fim}`}
            {fila && (
              <>
                {" "}
                · {fila.categorized} já decidido(s)
                {fila.pending > 0 && `, ${fila.pending} na fila do LLM`}
                {fila.failed > 0 && `, ${fila.failed} com falha`}
              </>
            )}
          </>
        }
      >
        {status.ok && (
          <CategorizeButton pending={status.data.queue.pending} running={status.data.running} />
        )}
      </PageHead>

      {regraAplicada !== undefined && (
        <p className="notice">
          <span className="notice-icon" aria-hidden="true">
            ✓
          </span>
          <span>
            Regra criada: {regraAplicada} outro(s) lançamento(s) com o mesmo trecho foram
            categorizados junto, e os próximos não vão mais aparecer aqui. Veja em{" "}
            <Link href="/regras">Regras</Link>.
          </span>
        </p>
      )}

      {items.length === 0 ? (
        <div className="card">
          <strong>A fila está vazia.</strong>{" "}
          <span className="muted">
            Novos lançamentos aparecem aqui depois da próxima{" "}
            <Link href="/conexoes">sincronização</Link> e da categorização.
          </span>
        </div>
      ) : (
        <ol className="review-list" style={{ listStyle: "none", padding: 0, margin: 0 }}>
          {items.map((t) => {
            const sugerida = t.category_id ? porId.get(t.category_id) : undefined;
            return (
              <li key={t.id} className="card review-item">
                <div>
                  <div className="review-top">
                    <span className="review-desc">{t.description_raw}</span>
                    <span className={"review-amount " + amountClass(t.amount)}>
                      {formatMoney(t.amount)}
                    </span>
                  </div>
                  <span className="muted">
                    {formatDate(t.date)} · {accountLabel(contas.get(t.account_id), 40)}
                    {t.counterparty_is_holder && <span className="badge">sua conta</span>}
                  </span>
                  {t.review_question && <span className="question">{t.review_question}</span>}
                  <div className="facts">
                    <span>
                      LLM sugeriu{" "}
                      <strong>
                        {/* Categoria desativada depois de gravada não resolve rótulo:
                            `GET /categories` só devolve as ativas, de propósito. */}
                        {t.category_id ? (sugerida?.label ?? "categoria inativa") : "nada"}
                      </strong>{" "}
                      ({KIND_LABEL[t.kind]})
                    </span>
                    <span>
                      confiança <strong>{formatConfidence(t.category_confidence)}</strong>
                    </span>
                    <span>
                      Pluggy <strong>{t.pluggy_category_name ?? "—"}</strong>
                    </span>
                  </div>
                </div>
                <CategoryPicker
                  transactionId={t.id}
                  categories={categories.data}
                  currentCategoryId={t.category_id}
                  currentKind={t.kind}
                  suggestedPattern={t.suggested_rule_pattern}
                  offerConfirm
                />
              </li>
            );
          })}
        </ol>
      )}

      {(offset > 0 || fim < total) && (
        <div className="pager">
          {offset > 0 ? (
            <Link className="button" href={`/revisao?offset=${Math.max(0, offset - PAGE_SIZE)}`}>
              ← Anteriores
            </Link>
          ) : (
            <span />
          )}
          <span className="muted">
            {offset + 1}–{fim} de {total}
          </span>
          {fim < total ? (
            <Link className="button" href={`/revisao?offset=${offset + PAGE_SIZE}`}>
              Próximas →
            </Link>
          ) : (
            <span />
          )}
        </div>
      )}

      <p className="hint">
        Confirmar uma sugestão conta tanto quanto corrigi-la: as duas viram resposta sua,
        e é a comparação entre elas que diz se a confiança do modelo significa alguma
        coisa. Marque “sempre assim” quando o mesmo trecho for se repetir — o próximo
        lançamento com ele não passa mais por aqui.
      </p>

      {calibration.ok && <Calibracao data={calibration.data} />}
    </main>
  );
}

function porcento(parte: number, todo: number): string {
  if (todo === 0) return "—";
  return `${Math.round((parte / todo) * 100)}%`;
}

function faixa(b: CalibrationBucket): string {
  const fmt = (v: string) => Number(v).toLocaleString("pt-BR", { minimumFractionDigits: 2 });
  return `${fmt(b.lower)} a ${fmt(b.upper)}`;
}

/** O acerto do LLM por faixa de confiança, medido pelas suas respostas. */
function Calibracao({ data }: { data: Calibration }) {
  const limiar = Number(data.threshold);
  const linhas = [...data.buckets, ...(data.without_confidence.reviews > 0 ? [data.without_confidence] : [])];

  return (
    <section className="card" aria-labelledby="calibracao" style={{ marginTop: "1.5rem" }}>
      <div className="spread row">
        <h2 id="calibracao" className="card-title">
          Quanto o LLM acerta
        </h2>
        <span className="muted">
          {data.reviews === 0
            ? "sem respostas ainda"
            : `${porcento(data.confirmed, data.reviews)} confirmadas de ${data.reviews} resposta(s)`}
        </span>
      </div>
      <p className="muted" style={{ marginTop: 0 }}>
        Cada resposta sua a uma sugestão do LLM entra aqui: confirmar conta como acerto,
        trocar a categoria conta como erro. Abaixo de{" "}
        <strong>{formatConfidence(data.threshold)}</strong> de confiança a linha vem para a
        revisão; se as faixas logo acima também errarem muito, o limiar está baixo.
      </p>
      {data.reviews === 0 ? null : (
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Confiança</th>
                <th className="num">Respostas</th>
                <th className="num">Confirmadas</th>
                <th style={{ width: "40%" }}>Acerto</th>
              </tr>
            </thead>
            <tbody>
              {linhas.map((b) => {
                const semConfianca = b === data.without_confidence;
                const abaixo = !semConfianca && Number(b.upper) <= limiar;
                const acerto = b.reviews ? b.confirmed / b.reviews : 0;
                return (
                  <tr key={semConfianca ? "sem" : b.lower}>
                    <td className="nowrap">
                      {semConfianca ? "sem número" : faixa(b)}
                      {abaixo && <span className="badge">vai à revisão</span>}
                    </td>
                    <td className="num">{b.reviews}</td>
                    <td className="num">{b.confirmed}</td>
                    <td>
                      {b.reviews === 0 ? (
                        <span className="muted">—</span>
                      ) : (
                        <span className="bar-row">
                          <span className="bar-track" style={{ display: "block" }}>
                            <span
                              className="bar bar-neutral"
                              style={{ display: "block", width: `${acerto * 100}%` }}
                            />
                          </span>
                          <span className="nowrap">
                            {porcento(b.confirmed, b.reviews)}
                            {b.reviews < AMOSTRA_MINIMA && (
                              <span className="muted" title="Poucas respostas: o número ainda oscila">
                                {" "}
                                *
                              </span>
                            )}
                          </span>
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {data.reviews > 0 && data.buckets.some((b) => b.reviews > 0 && b.reviews < AMOSTRA_MINIMA) && (
        <p className="hint" style={{ marginTop: "0.75rem" }}>
          * menos de {AMOSTRA_MINIMA} respostas na faixa — ainda cedo para mexer no limiar
          por causa dela.
        </p>
      )}
    </section>
  );
}
