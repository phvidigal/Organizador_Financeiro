// Para onde `/api/*` é repassado. Lido **no build** (vai para o manifesto de rotas
// do standalone), por isso é `ARG` no Dockerfile; o padrão é o nome do serviço no
// compose, o mesmo em casa e hospedado.
const INTERNAL_API_URL = process.env.INTERNAL_API_URL ?? "http://backend:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // O navegador fala só com o Next: `/api/x` vira `INTERNAL_API_URL/x`. O backend
  // não precisa ser alcançável de fora, e o cookie de sessão vale para as telas e
  // para a API no mesmo endereço. `Cookie` e `Origin` seguem como vieram (o backend
  // confere os dois); o `Host` vira o do backend — o nome público é conferido antes,
  // no `middleware.ts`.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${INTERNAL_API_URL}/:path*` }];
  },
  // Servidor autocontido em `.next/standalone`: é o que a imagem `prod` do
  // Dockerfile copia, sem o `node_modules` inteiro.
  output: "standalone",
  // Só no `next dev`: o código chega por bind mount vindo do Windows, onde o Docker
  // não propaga eventos de filesystem. Sem polling, o hot reload não dispara. No
  // build de produção não há o que vigiar.
  webpack: (config, { dev }) => {
    if (dev) config.watchOptions = { poll: 1000, aggregateTimeout: 300 };
    return config;
  },
  // A CSP não está aqui: ela leva um nonce novo a cada request, e por isso é
  // montada no `middleware.ts`.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          // A revisão grava com um clique: dentro de um iframe de outro site, esse
          // clique poderia ser induzido (clickjacking).
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          // As URLs carregam ids de conta e categoria; não há por que mandá-las
          // adiante num link externo.
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
