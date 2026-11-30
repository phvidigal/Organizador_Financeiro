// A barra de topo: marca, navegação e o que precisa da atenção do titular.
//
// Mora no `layout.tsx`, e não em cada página, para o esqueleto de carregamento
// aparecer com a navegação em volta. O custo é que o layout não re-renderiza numa
// navegação comum — mas re-renderiza em todo `router.refresh()`, que é o que a
// revisão, o sync e a categorização chamam ao gravar. A contagem fica certa onde
// ela muda.
//
// Os avisos daqui são os que valem para qualquer tela: conexão com o
// consentimento perto de expirar (depois, a coleta só para — ninguém avisa) e
// conexão em erro.

import Link from "next/link";

import { NavLinks } from "@/components/nav-links";
import {
  type BankConnection,
  type CategorizationStatusRead,
  CONSENT_WARNING_DAYS,
  daysUntil,
  formatDate,
  serverFetch,
} from "@/lib/api";

const BROKEN = new Set(["LOGIN_ERROR", "OUTDATED", "ERROR", "WAITING_USER_INPUT"]);

export async function Nav() {
  const [status, connections] = await Promise.all([
    serverFetch<CategorizationStatusRead>("/categorization/status"),
    serverFetch<BankConnection[]>("/connections"),
  ]);
  const reviewCount = status.ok ? status.data.queue.needs_review : null;

  const avisos = connections.ok
    ? connections.data.flatMap((c) => {
        const nome = c.connector_name ?? "uma conexão";
        if (BROKEN.has(c.status)) {
          return [{ id: c.id, texto: `${nome} precisa de atenção (${c.status}).` }];
        }
        if (c.consent_expires_at) {
          const dias = daysUntil(c.consent_expires_at);
          if (dias <= CONSENT_WARNING_DAYS) {
            return [
              {
                id: c.id,
                texto:
                  dias <= 0
                    ? `O consentimento de ${nome} expirou em ${formatDate(c.consent_expires_at)} — a coleta parou.`
                    : `O consentimento de ${nome} expira em ${dias} dia(s), em ${formatDate(c.consent_expires_at)}. Renove em meu.pluggy.ai para a coleta não parar.`,
              },
            ];
          }
        }
        return [];
      })
    : [];

  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Link className="brand" href="/painel" aria-label="Organizador Financeiro — painel">
            <span className="brand-mark" aria-hidden="true">
              R$
            </span>
            <span className="brand-name">Organizador</span>
          </Link>
          <NavLinks reviewCount={reviewCount} />
        </div>
      </header>
      {avisos.length > 0 && (
        <div className="alerts">
          {avisos.map((aviso) => (
            <p key={aviso.id} className="notice notice-warn" role="status">
              <span className="notice-icon" aria-hidden="true">
                !
              </span>
              <span>
                {aviso.texto} <Link href="/conexoes">Ver conexões</Link>
              </span>
            </p>
          ))}
        </div>
      )}
    </>
  );
}
