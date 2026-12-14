/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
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
