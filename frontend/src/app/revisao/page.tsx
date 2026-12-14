// A fila de revisão — a tela mais importante da Fase 4.
//
// O que ela produz não é conforto de uso: é `category_source = 'MANUAL'`, que é ao
// mesmo tempo a correção do titular, a base das regras e a única medida do acerto
// da categorização da Pluggy (o log fica em `categorization_reviews`).
//
// **Os motivos de revisão aparecem como fatos crus, não como veredito.** A regra
// que manda uma linha para cá vive em `decide.decide`, no backend: a Pluggy não
// categorizou, a categoria dela não tem tradução, ou o palpite **é** uma pergunta
// (Pix enviado ou recebido, conta própria sem evidência). Reimplementá-la aqui
// criaria uma segunda cópia que diverge da primeira sem ninguém notar — então a
// pergunta vem pronta do backend (`review_question`).

import type { Metadata } from "next";
import Link from "next/link";

import { CategorizeButton } from "@/components/categorize-button";
import { CategoryPicker } from "@/components/category-picker";
import { BackendDown, PageHead } from "@/components/page-head";
import {
  type Account,
  accountLabel,
  amountClass,
  type Category,
  type CategorizationStatusRead,
  formatConfidence,
  formatDate,
  formatMoney,
  KIND_LABEL,
  type Page,
  RULE_APPLIED_PARAM,
  type Transaction,
} from "@/lib/api";
import { serverFetch } from "@/lib/server";

export const metadata: Metadata = { title: "Revisão" };

const PAGE_SIZE = 50;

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

  const [page, categories, accounts, status] = await Promise.all([
    serverFetch<Page<Transaction>>(`/transactions?${query}`),
    serverFetch<Category[]>("/categories"),
    serverFetch<Account[]>("/accounts"),
    serverFetch<CategorizationStatusRead>("/categorization/status"),
  ]);

  // Sem a taxonomia não há o que oferecer, e sem a fila não há o que responder: as
  // duas são bloqueantes, ao contrário de contas e contadores.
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
                {fila.pending > 0 && `, ${fila.pending} a categorizar`}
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
                      {/* "LLM" só aparece em decisões anteriores a dez/2026. */}
                      {t.category_source === "LLM" ? "LLM sugeriu" : "Sugestão"}{" "}
                      <strong>
                        {/* Categoria desativada depois de gravada não resolve rótulo:
                            `GET /categories` só devolve as ativas, de propósito. */}
                        {t.category_id ? (sugerida?.label ?? "categoria inativa") : "nenhuma"}
                      </strong>{" "}
                      ({KIND_LABEL[t.kind]})
                    </span>
                    {t.category_confidence !== null && (
                      <span>
                        confiança <strong>{formatConfidence(t.category_confidence)}</strong>
                      </span>
                    )}
                    <span>
                      Pluggy <strong>{t.pluggy_category_name ?? "não categorizou"}</strong>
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
        e é a comparação entre elas que mede o quanto a categoria da Pluggy acerta.
        Marque “sempre assim” quando o mesmo trecho for se repetir — o próximo
        lançamento com ele não passa mais por aqui.
      </p>
    </main>
  );
}
