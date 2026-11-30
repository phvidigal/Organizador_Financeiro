// Receita e despesa dos últimos meses, lado a lado.
//
// Server Component, sem biblioteca de gráfico e sem JavaScript no navegador: são
// duas séries em seis meses, e colunas em HTML com altura em porcentagem dão conta.
// Cada mês é um link para ele mesmo no painel, e a dica com os três números aparece
// no hover e no foco do teclado. A mesma informação está na tabela logo abaixo.
//
// **Despesa é desenhada pelo módulo.** O valor vem negativo do backend; as duas
// colunas crescem da mesma linha de base para comparar altura com altura. Um mês em
// que os estornos superam as compras (despesa positiva) desenha coluna zero — o
// número certo continua na dica e na tabela.
//
// Nenhuma soma aqui: cada número sai de `GET /dashboard/monthly`, que monta o mês
// com o mesmo `summarize` do resumo.

import Link from "next/link";

import { formatMoney, type MonthTotals } from "@/lib/api";
import { capitalizar, nomeCurtoDoMes, nomeDoMes } from "@/lib/periodo";

const COMPACT = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });

/** Um teto "redondo" acima do maior valor, e o passo das linhas de grade. */
function escala(maximo: number): { teto: number; passo: number } {
  if (maximo <= 0) return { teto: 1, passo: 1 };
  const bruto = maximo / 4;
  const ordem = 10 ** Math.floor(Math.log10(bruto));
  const passo = [1, 2, 2.5, 5, 10].map((f) => f * ordem).find((p) => p >= bruto) ?? 10 * ordem;
  return { teto: Math.ceil(maximo / passo) * passo, passo };
}

function altura(valor: number, teto: number): string {
  return `${Math.max(0, Math.min(1, valor / teto)) * 100}%`;
}

export function TrendChart({
  months,
  selected,
  hrefFor,
}: {
  months: MonthTotals[];
  // "2026-08": o mês aberto no painel, destacado.
  selected: string;
  hrefFor: (mes: string) => string;
}) {
  const pontos = months.map((m) => ({
    ...m,
    mes: m.month.slice(0, 7),
    receita: Math.max(0, Number(m.income)),
    despesa: Math.max(0, -Number(m.expense)),
  }));
  const { teto, passo } = escala(Math.max(...pontos.map((p) => Math.max(p.receita, p.despesa))));
  const linhas: number[] = [];
  for (let v = 0; v <= teto + passo / 2; v += passo) linhas.push(v);

  return (
    <div className="trend">
      <div className="trend-legend" aria-hidden="true">
        <span>
          <span className="swatch swatch-income" />
          Receitas
        </span>
        <span>
          <span className="swatch swatch-expense" />
          Despesas
        </span>
      </div>

      <div className="trend-plot">
        <div className="trend-axis" aria-hidden="true">
          {linhas.map((v) => (
            <span key={v} style={{ bottom: altura(v, teto) }}>
              {v === 0 ? "0" : COMPACT.format(v)}
            </span>
          ))}
        </div>
        <div className="trend-area">
          {linhas.map((v) => (
            <div
              key={v}
              className={"trend-grid" + (v === 0 ? " trend-grid-base" : "")}
              style={{ bottom: altura(v, teto) }}
              aria-hidden="true"
            />
          ))}
          <div className="trend-cols">
            {pontos.map((p) => {
              const atual = p.mes === selected;
              return (
                <Link
                  key={p.mes}
                  className="trend-col"
                  href={hrefFor(p.mes)}
                  aria-current={atual ? "true" : undefined}
                  aria-label={
                    `${nomeDoMes(p.mes)}: receitas ${formatMoney(p.income)}, ` +
                    `despesas ${formatMoney(p.expense)}, resultado ${formatMoney(p.net)}`
                  }
                >
                  <span
                    className="trend-bar trend-bar-income"
                    style={{ height: altura(p.receita, teto) }}
                  />
                  <span
                    className="trend-bar trend-bar-expense"
                    style={{ height: altura(p.despesa, teto) }}
                  />
                  <div className="trend-tip" role="tooltip">
                    <strong>{capitalizar(nomeDoMes(p.mes))}</strong>
                    <dl>
                      <dt>
                        <span className="swatch swatch-income" />
                        Receitas
                      </dt>
                      <dd>{formatMoney(p.income)}</dd>
                      <dt>
                        <span className="swatch swatch-expense" />
                        Despesas
                      </dt>
                      <dd>{formatMoney(p.expense)}</dd>
                      <dt>Resultado</dt>
                      <dd>{formatMoney(p.net)}</dd>
                    </dl>
                    {p.undecided_count > 0 && (
                      <span className="muted">{p.undecided_count} ainda sem decisão</span>
                    )}
                  </div>
                </Link>
              );
            })}
          </div>
        </div>
      </div>
      <div className="trend-labels" aria-hidden="true">
        {pontos.map((p) => (
          <span key={p.mes} aria-current={p.mes === selected ? "true" : undefined}>
            {nomeCurtoDoMes(p.mes)}
          </span>
        ))}
      </div>

      <details>
        <summary>ver em tabela</summary>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Mês</th>
                <th className="num">Receitas</th>
                <th className="num">Despesas</th>
                <th className="num">Resultado</th>
                <th className="num">Sem decisão</th>
              </tr>
            </thead>
            <tbody>
              {pontos.map((p) => (
                <tr key={p.mes}>
                  <td>{capitalizar(nomeDoMes(p.mes))}</td>
                  <td className="num">{formatMoney(p.income)}</td>
                  <td className="num">{formatMoney(p.expense)}</td>
                  <td className="num">{formatMoney(p.net)}</td>
                  <td className="num">{p.undecided_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
