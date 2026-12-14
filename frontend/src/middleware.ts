// Duas defesas que valem para toda tela, e por isso moram aqui.
//
// 1. Recusa request cujo `Host` não é conhecido.
//
// É a mesma defesa do `TrustedHostMiddleware` do backend, e pelo mesmo motivo: DNS
// rebinding. Uma página maliciosa faz o próprio domínio resolver para 127.0.0.1 e
// lê as telas — que são renderizadas no servidor com o extrato dentro do HTML. Para
// o navegador é same-origin, então nada mais a impediria; o `Host`, porém, continua
// sendo o domínio dela.
//
// Conhecidos são os nomes locais e os de `PUBLIC_HOSTS` — a mesma variável do
// backend, que só a aceita com login. Aqui a regra se repete por conta própria: um
// nome público só é atendido se o backend disser que o login está ligado. Sem
// isso, `PUBLIC_HOSTS` posto só no frontend abriria as telas (que o servidor
// renderiza com dado do backend) a quem chegasse pela rede.
//
// 2. Content-Security-Policy com nonce por request.
//
// A hidratação do App Router injeta scripts inline. O Next lê o nonce do cabeçalho
// `Content-Security-Policy` *do request* e o põe em cada `<script>` que gera; com
// `'strict-dynamic'`, só o que esses scripts carregarem roda. Um script injetado
// por uma descrição de transação mal escapada não teria o nonce e não executaria.
//
// Só funciona com renderização dinâmica — HTML estático não tem como carregar um
// nonce que só existe no request. O `layout.tsx` força `dynamic` em toda tela.

import { type NextRequest, NextResponse } from "next/server";

const HOSTS_LOCAIS = new Set(["localhost", "127.0.0.1", "[::1]"]);

// Lida em runtime, a cada request: o standalone não a congela no build.
function hostsPublicos(): Set<string> {
  return new Set(
    (process.env.PUBLIC_HOSTS ?? "")
      .split(",")
      .map((h) => h.trim().toLowerCase())
      .filter(Boolean),
  );
}

const API_INTERNA = process.env.INTERNAL_API_URL ?? "http://backend:8000";

// Só o "sim" fica guardado: desligar o login exige reiniciar o backend, e um
// "não" guardado deixaria o app recusando o nome público depois de o login ser
// ligado. Enquanto for "não", cada request pergunta de novo — e é recusado.
let loginConfirmado = false;

async function loginLigado(): Promise<boolean> {
  if (loginConfirmado) return true;
  try {
    const res = await fetch(`${API_INTERNA}/auth/session`, { cache: "no-store" });
    loginConfirmado = res.ok && (await res.json()).auth_enabled === true;
  } catch {
    // Backend fora do ar: recusa. Não há tela para mostrar de qualquer forma.
  }
  return loginConfirmado;
}

/** "localhost:3000" → "localhost"; "[::1]:3000" → "[::1]". */
function semPorta(host: string): string {
  if (host.startsWith("[")) return host.slice(0, host.indexOf("]") + 1);
  return host.split(":")[0];
}

const DEV = process.env.NODE_ENV === "development";

function nonceNovo(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

function csp(nonce: string): string {
  return [
    "default-src 'self'",
    // `unsafe-eval` só no `next dev`: o React o usa para reconstruir pilhas de
    // erro. O build de produção não precisa.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${DEV ? " 'unsafe-eval'" : ""}`,
    // `unsafe-inline` em estilo, não em script: as barras do painel e do gráfico
    // têm a altura em `style=""`, e nonce não se aplica a atributo. CSS injetado
    // não executa código; o risco que sobra é bem menor que o de script.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    // A API está no mesmo endereço (`/api`, ver `next.config.mjs`).
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

export async function middleware(request: NextRequest) {
  const host = semPorta(request.headers.get("host") ?? "").toLowerCase();
  if (!HOSTS_LOCAIS.has(host)) {
    if (!hostsPublicos().has(host)) {
      return new NextResponse("host não autorizado", { status: 403 });
    }
    if (!(await loginLigado())) {
      return new NextResponse(
        "acesso pela rede exige o login ligado no backend (AUTH_PASSWORD_HASH)",
        { status: 403 },
      );
    }
  }

  // `/api` é repassado ao backend, que responde JSON e CSV: a CSP é das telas.
  if (request.nextUrl.pathname.startsWith("/api/")) return NextResponse.next();

  const politica = csp(nonceNovo());
  const headers = new Headers(request.headers);
  headers.set("Content-Security-Policy", politica);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", politica);
  return response;
}

export const config = {
  // Os chunks estáticos não carregam dado do titular, e passar cada um pelo
  // middleware só custaria tempo no `next dev`.
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
