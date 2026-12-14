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
//
// Com o login ligado e sem sessão (a própria tela de login), mostra só a marca:
// nem links que levariam de volta ao login, nem contagens que o backend recusaria.
// Por isso as chamadas daqui não redirecionam no 401 — `/login` também tem barra.

import Link from "next/link";

import { LogoutButton } from "@/components/logout-button";
import { NavLinks } from "@/components/nav-links";
import {
  type BankConnection,
  type CategorizationStatusRead,
  CONSENT_WARNING_DAYS,
  daysUntil,
  formatDate,
} from "@/lib/api";
import { getSession, serverFetch } from "@/lib/server";

const BROKEN = new Set(["LOGIN_ERROR", "OUTDATED", "ERROR", "WAITING_USER_INPUT"]);

export async function Nav() {
  const session = await getSession();
  const locked = session !== null && session.auth_enabled && !session.authenticated;
  if (locked) {
    return (
      <header className="topbar">
        <div className="topbar-inner">
          <Brand />
        </div>
      </header>
    );
  }

  const [status, connections] = await Promise.all([
    serverFetch<CategorizationStatusRead>("/categorization/status", {
      onUnauthorized: "return",
    }),
    serverFetch<BankConnection[]>("/connections", { onUnauthorized: "return" }),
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
          <Brand />
          <NavLinks reviewCount={reviewCount} />
          {session?.auth_enabled && <LogoutButton />}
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

function Brand() {
  return (
    <Link className="brand" href="/painel" aria-label="Organizador Financeiro — painel">
      <span className="brand-mark" aria-hidden="true">
        R$
      </span>
      <span className="brand-name">Organizador</span>
    </Link>
  );
}
