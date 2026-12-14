// As regras do titular — o que a revisão aprendeu.
//
// Uma regra nasce de uma resposta, com "sempre assim com [trecho]" na revisão ou no
// extrato, e não aqui: é ali que o trecho foi conferido contra um lançamento de
// verdade. Esta tela só mostra e desfaz.
//
// A ordem de quem decide é fixa, e a tela a lembra: o que você respondeu à mão
// nunca muda; a transferência entre contas suas é reconhecida pelo CPF antes de
// qualquer regra; e só o que nenhuma regra pega fica com o palpite da Pluggy.

import type { Metadata } from "next";
import Link from "next/link";

import { BackendDown, PageHead } from "@/components/page-head";
import { RuleToggle } from "@/components/rule-toggle";
import { formatDate, type Rule } from "@/lib/api";
import { serverFetch } from "@/lib/server";

export const metadata: Metadata = { title: "Regras" };

export default async function RegrasPage() {
  const rules = await serverFetch<Rule[]>("/rules");

  if (!rules.ok) return <BackendDown title="Regras" error={rules.error} />;

  const ativas = rules.data.filter((r) => r.is_active).length;
  const aplicadas = rules.data.reduce((soma, r) => soma + (r.is_active ? r.applied_count : 0), 0);

  return (
    <main>
      <PageHead
        title="Regras"
        subtitle={
          rules.data.length === 0
            ? "Nenhuma regra ainda"
            : `${ativas} ativa(s) de ${rules.data.length} · ${aplicadas} lançamento(s) decididos por elas`
        }
      />

      {rules.data.length === 0 ? (
        <div className="card">
          Na <Link href="/revisao">revisão</Link> ou no <Link href="/transacoes">extrato</Link>,
          marque “sempre assim com [trecho]” ao responder: o próximo lançamento com o mesmo
          trecho recebe a mesma categoria, por cima do que a Pluggy disser.
        </div>
      ) : (
        <div className="card card-flush">
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Quando a descrição contém</th>
                <th>Categoria</th>
                <th className="num">Lançamentos</th>
                <th>Criada</th>
                <th>
                  <span className="sr-only">Ação</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rules.data.map((r) => (
                <tr key={r.id} className={r.is_active ? undefined : "muted"}>
                  <td>
                    <code>{r.pattern}</code>
                    {!r.is_active && <span className="badge">desativada</span>}
                  </td>
                  <td>
                    {r.category_label ? (
                      <Link href={`/transacoes?category_id=${r.category_id}`}>
                        {r.category_label}
                      </Link>
                    ) : (
                      <span className="status-fail">categoria inativa — a regra não vale</span>
                    )}
                  </td>
                  <td className="num">{r.applied_count}</td>
                  <td className="nowrap muted">{formatDate(r.created_at)}</td>
                  <td>
                    <RuleToggle ruleId={r.id} active={r.is_active} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        </div>
      )}

      <p className="hint">
        Quem decide, nesta ordem: o que você respondeu à mão (nada sobrescreve), a
        transferência entre contas suas (reconhecida pelo CPF de quem pagou ou
        recebeu), estas regras e, por último, a categoria da Pluggy. Desativar uma regra devolve à fila
        só os lançamentos que ela categorizou.
      </p>
    </main>
  );
}
