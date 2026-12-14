// Chamadas ao backend feitas **no servidor** (Server Components).
//
// Separado de `lib/api.ts` porque usa `next/headers`, que não pode ir para o
// bundle do navegador — e `lib/api.ts` é importado por componentes de cliente.
//
// Vai direto ao backend pela rede do compose (`INTERNAL_API_URL`), sem passar pelo
// proxy `/api`, levando o cookie de sessão de quem pediu a página. Sem ele, com o
// login ligado, toda tela renderizaria vazia.

import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import type { Fetched } from "@/lib/api";

const SERVER_API = process.env.INTERNAL_API_URL ?? "http://backend:8000";

// O nome que o backend dá ao cookie (`app/core/auth.py`, `SESSION_COOKIE`).
const SESSION_COOKIE = "of_session";

export type SessionInfo = {
  auth_enabled: boolean;
  authenticated: boolean;
  expires_at: string | null;
};

async function sessionHeaders(): Promise<HeadersInit> {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  // Só o cookie da sessão: os demais do domínio não são da conta do backend.
  return token ? { cookie: `${SESSION_COOKIE}=${token}` } : {};
}

/**
 * GET no backend com a sessão de quem pediu a página.
 *
 * 401 manda para `/login` — sessão expirada no meio do uso cai na tela certa em
 * vez de mostrar "HTTP 401" em cada card. `redirect` lança, por isso fica fora do
 * `try`: capturado ali, viraria um erro comum.
 *
 * `onUnauthorized: "return"` é para a barra de topo, que também renderiza na
 * própria tela de login e não pode redirecionar para onde já está.
 */
export async function serverFetch<T>(
  path: string,
  { onUnauthorized = "redirect" }: { onUnauthorized?: "redirect" | "return" } = {},
): Promise<Fetched<T>> {
  let res: Response;
  try {
    // `no-store`: sem isso o Next cacheia no build e a tela mostra um estado
    // congelado em vez do atual.
    res = await fetch(`${SERVER_API}${path}`, {
      cache: "no-store",
      headers: await sessionHeaders(),
    });
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }

  if (res.status === 401 && onUnauthorized === "redirect") redirect("/login");

  try {
    if (!res.ok) {
      const detail = await res.text();
      return { ok: false, error: `HTTP ${res.status} — ${detail.slice(0, 300)}` };
    }
    return { ok: true, data: (await res.json()) as T };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}

/** Login ligado? Há sessão? `null` se o backend não respondeu. */
export async function getSession(): Promise<SessionInfo | null> {
  const res = await serverFetch<SessionInfo>("/auth/session", { onUnauthorized: "return" });
  return res.ok ? res.data : null;
}
