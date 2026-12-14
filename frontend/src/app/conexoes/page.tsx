// Conexões bancárias: cadastrar, ver estado, sincronizar.
//
// Server Component para a leitura — chama o backend pela rede do compose, sem
// passar por CORS. As duas partes interativas (formulário e botão) são client
// components próprios.

import type { Metadata } from "next";

import { BackendDown, PageHead } from "@/components/page-head";
import {
  type Account,
  type BankConnection,
  CONSENT_WARNING_DAYS,
  daysUntil,
  formatDate,
  formatMoney,
  type SyncStatus,
} from "@/lib/api";
import { serverFetch } from "@/lib/server";

import { AdoptItemForm } from "./adopt-item-form";
import { SyncButton } from "./sync-button";

export const metadata: Metadata = { title: "Conexões" };

// A Pluggy reporta mais estados do que o CHECK do banco aceita; estes são os seis
// que existem em `bank_connections.status`.
const STATUS_LABEL: Record<string, { texto: string; ok: boolean }> = {
  UPDATED: { texto: "atualizada", ok: true },
  UPDATING: { texto: "atualizando na Pluggy", ok: true },
  WAITING_USER_INPUT: { texto: "aguardando você (2º fator?)", ok: false },
  LOGIN_ERROR: { texto: "credenciais recusadas — reconecte", ok: false },
  OUTDATED: { texto: "desatualizada", ok: false },
  ERROR: { texto: "erro", ok: false },
};

function Consentimento({ expira }: { expira: string }) {
  const dias = daysUntil(expira);
  if (dias < 0) return <span className="status-fail">expirou em {formatDate(expira)}</span>;
  return (
    <>
      {formatDate(expira)}{" "}
      <span className={"badge" + (dias <= CONSENT_WARNING_DAYS ? " badge-strong" : "")}>
        {dias === 0 ? "hoje" : `em ${dias} dia(s)`}
      </span>
    </>
  );
}

export default async function ConexoesPage() {
  const [connections, accounts] = await Promise.all([
    serverFetch<BankConnection[]>("/connections"),
    serverFetch<Account[]>("/accounts"),
  ]);

  if (!connections.ok) return <BackendDown title="Conexões" error={connections.error} />;

  const contasPorConexao = new Map<string, Account[]>();
  if (accounts.ok) {
    for (const conta of accounts.data) {
      if (!conta.bank_connection_id) continue;
      const lista = contasPorConexao.get(conta.bank_connection_id) ?? [];
      lista.push(conta);
      contasPorConexao.set(conta.bank_connection_id, lista);
    }
  }

  // O estado "sincronizando agora" vive na memória do backend, então precisa de
  // uma chamada por conexão — a lista é curta e isso evita inventar um endpoint
  // agregador que só esta tela usaria.
  const statuses = await Promise.all(
    connections.data.map((c) => serverFetch<SyncStatus>(`/connections/${c.id}/sync`)),
  );

  const adicionar = (
    <section className="card" aria-labelledby="adicionar">
      <h2 id="adicionar">Adicionar conexão</h2>
      <AdoptItemForm />
      {connections.data.length === 0 && (
        <p className="muted" style={{ marginBottom: 0 }}>
          Conecte seu banco em <code>meu.pluggy.ai</code> e cole o <code>itemId</code> acima.
        </p>
      )}
    </section>
  );

  return (
    <main className="narrow">
      <PageHead
        title="Conexões"
        subtitle="Contas conectadas via Open Finance. A Pluggy coleta sozinha; aqui você lê o que ela já coletou."
      />

      {connections.data.length === 0 && adicionar}

      {connections.data.map((conexao, i) => {
        const status = STATUS_LABEL[conexao.status] ?? { texto: conexao.status, ok: false };
        const sync = statuses[i];
        const contas = contasPorConexao.get(conexao.id) ?? [];

        return (
          <section className="card" key={conexao.id} aria-label={conexao.connector_name ?? "Conexão"}>
            <div className="row spread">
              <h2 style={{ fontSize: "1.1rem", margin: 0 }}>
                {conexao.connector_name ?? "Conexão"}
              </h2>
              <span className={status.ok ? "status-ok" : "status-fail"}>
                {status.texto}
                {conexao.execution_status && (
                  <span className="muted" style={{ fontWeight: 400 }}>
                    {" "}
                    · <code>{conexao.execution_status}</code>
                  </span>
                )}
              </span>
            </div>

            <dl className="meta">
              <dt>Última leitura</dt>
              <dd>{formatDate(conexao.last_success_at)}</dd>
              <dt>Próxima coleta da Pluggy</dt>
              <dd>{formatDate(conexao.next_auto_sync_at)}</dd>
              {conexao.consent_expires_at && (
                <>
                  <dt>Consentimento</dt>
                  <dd>
                    <Consentimento expira={conexao.consent_expires_at} />
                  </dd>
                </>
              )}
            </dl>

            {conexao.error && (
              <p className="notice notice-warn">
                <span className="notice-icon" aria-hidden="true">
                  !
                </span>
                <span>{String(conexao.error.message ?? JSON.stringify(conexao.error))}</span>
              </p>
            )}

            {contas.length > 0 && (
              <div className="table-scroll" style={{ marginBottom: "0.75rem" }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>Conta</th>
                      <th>Tipo</th>
                      <th className="num">Saldo</th>
                    </tr>
                  </thead>
                  <tbody>
                    {contas.map((conta) => (
                      <tr key={conta.id}>
                        <td>
                          {conta.name}
                          {conta.number && (
                            <span className="desc-sub">
                              <code>{conta.number}</code>
                            </span>
                          )}
                        </td>
                        <td>{conta.type === "CREDIT" ? "cartão" : "conta"}</td>
                        <td className="num">{formatMoney(conta.balance)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <SyncButton
              connectionId={conexao.id}
              initiallyRunning={sync.ok ? sync.data.running : false}
            />
          </section>
        );
      })}

      {connections.data.length > 0 && adicionar}
    </main>
  );
}
