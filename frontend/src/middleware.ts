// Duas defesas que valem para toda tela, e por isso moram aqui.
//
// 1. Recusa request cujo `Host` não é a própria máquina.
//
// É a mesma defesa do `TrustedHostMiddleware` do backend, e pelo mesmo motivo: DNS
// rebinding. Uma página maliciosa faz o próprio domínio resolver para 127.0.0.1 e
// lê as telas — que são renderizadas no servidor com o extrato dentro do HTML. Para
// o navegador é same-origin, então nada mais a impediria; o `Host`, porém, continua
// sendo o domínio dela.
//
// Lista fixa e não variável de ambiente, de propósito: não há login, e abrir o app
// para a rede tem de passar por uma mudança de código que traga a autenticação
// junto (ver `Settings._hosts_are_local` no backend).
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

/** "localhost:3000" → "localhost"; "[::1]:3000" → "[::1]". */
function semPorta(host: string): string {
  if (host.startsWith("[")) return host.slice(0, host.indexOf("]") + 1);
  return host.split(":")[0];
}

// O navegador fala direto com a API (`BROWSER_API` em `lib/api.ts`), noutra
// porta — outra origem para a CSP. Valor embutido no build, como o do bundle.
const ORIGEM_API = new URL(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
  .origin;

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
    `connect-src 'self' ${ORIGEM_API}`,
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

export function middleware(request: NextRequest) {
  const host = semPorta(request.headers.get("host") ?? "").toLowerCase();
  if (!HOSTS_LOCAIS.has(host)) {
    return new NextResponse("host não autorizado", { status: 403 });
  }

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
