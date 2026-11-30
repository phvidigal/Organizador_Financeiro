// Página de diagnóstico da Fase 0.
//
// Não é a UI do produto — por isso saiu de `/`, que agora abre o painel. O que ela
// prova é que as três pontas conversam: o container do frontend alcança o backend
// pela rede do compose, o backend alcança o Postgres, e o backend alcança o Ollama
// que roda fora do Docker. É a peça mais frágil do setup e a mais barata de
// verificar aqui.

import type { Metadata } from "next";
import Link from "next/link";

import { PageHead } from "@/components/page-head";

export const metadata: Metadata = { title: "Diagnóstico" };

// `INTERNAL_API_URL` e não `NEXT_PUBLIC_API_URL`: este componente roda no servidor,
// dentro da rede do compose, onde `localhost` seria o próprio container do frontend.
const API_URL = process.env.INTERNAL_API_URL ?? "http://backend:8000";

type HealthResponse = { status: string; db: string };
type OllamaResponse = {
  status: string;
  base_url: string;
  expected_model?: string;
  model_available?: boolean;
  error?: string;
};

// A falha de chamada tem chave própria, `unreachable`, e não `error`: o
// `/health/ollama` responde 200 com um campo `error` quando quem caiu foi o Ollama,
// e com a mesma chave a tela culpava o backend pelo que era do Ollama.
type Unreachable = { unreachable: string };

async function fetchJson<T>(path: string): Promise<T | Unreachable> {
  try {
    // `no-store`: sem isso o Next cacheia a resposta no build e o painel passa a
    // mostrar um status congelado em vez do estado atual.
    const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
    if (!res.ok) return { unreachable: `HTTP ${res.status}` };
    return (await res.json()) as T;
  } catch (err) {
    return { unreachable: err instanceof Error ? err.message : String(err) };
  }
}

function StatusLine({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return <span className={ok ? "status-ok" : "status-fail"}>{children}</span>;
}

export default async function Diagnostico() {
  const [health, ollama] = await Promise.all([
    fetchJson<HealthResponse>("/health"),
    fetchJson<OllamaResponse>("/health/ollama"),
  ]);

  const backendOk = !("unreachable" in health);
  const dbOk = backendOk && health.db === "ok";
  const ollamaOk = !("unreachable" in ollama) && ollama.status === "ok";

  return (
    <main className="narrow">
      <PageHead
        title="Diagnóstico"
        subtitle="As três pontas do setup: backend, banco e o Ollama que roda fora do Docker."
      />

      <div className="card">
        <h2>Backend</h2>
        {backendOk ? (
          <StatusLine ok>conectado</StatusLine>
        ) : (
          <StatusLine ok={false}>inacessível — {health.unreachable}</StatusLine>
        )}{" "}
        <code>{API_URL}</code>
      </div>

      <div className="card">
        <h2>PostgreSQL</h2>
        {dbOk ? (
          <StatusLine ok>conectado</StatusLine>
        ) : (
          <StatusLine ok={false}>
            {backendOk ? health.db : "sem resposta do backend"}
          </StatusLine>
        )}
      </div>

      <div className="card">
        <h2>Ollama (host)</h2>
        {"unreachable" in ollama ? (
          <StatusLine ok={false}>sem resposta do backend — {ollama.unreachable}</StatusLine>
        ) : ollamaOk ? (
          <>
            <StatusLine ok>conectado</StatusLine>{" "}
            <code>{ollama.expected_model}</code>{" "}
            {ollama.model_available ? (
              <StatusLine ok>disponível</StatusLine>
            ) : (
              <StatusLine ok={false}>modelo não encontrado</StatusLine>
            )}
          </>
        ) : (
          <>
            <StatusLine ok={false}>inacessível</StatusLine> <code>{ollama.base_url}</code>
            {ollama.error && <p className="muted" style={{ marginBottom: 0 }}>{ollama.error}</p>}
          </>
        )}
      </div>

      <p className="hint">
        Tudo verde? O <Link href="/painel">painel</Link> soma o mês por natureza, e a{" "}
        <Link href="/revisao">fila de revisão</Link> responde às perguntas do modelo.
      </p>
    </main>
  );
}
