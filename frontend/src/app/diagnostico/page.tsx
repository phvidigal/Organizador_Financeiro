// Página de diagnóstico da Fase 0.
//
// Não é a UI do produto — por isso saiu de `/`, que agora abre o painel. O que ela
// prova é que as pontas conversam: o container do frontend alcança o backend pela
// rede do compose, e o backend alcança o Postgres.

import type { Metadata } from "next";
import Link from "next/link";

import { PageHead } from "@/components/page-head";

export const metadata: Metadata = { title: "Diagnóstico" };

// `INTERNAL_API_URL` e não `NEXT_PUBLIC_API_URL`: este componente roda no servidor,
// dentro da rede do compose, onde `localhost` seria o próprio container do frontend.
const API_URL = process.env.INTERNAL_API_URL ?? "http://backend:8000";

type HealthResponse = { status: string; db: string };

// A falha de chamada tem chave própria, `unreachable`: é o backend que não
// respondeu, e não um campo de erro de dentro da resposta dele.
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
  const health = await fetchJson<HealthResponse>("/health");

  const backendOk = !("unreachable" in health);
  const dbOk = backendOk && health.db === "ok";

  return (
    <main className="narrow">
      <PageHead
        title="Diagnóstico"
        subtitle="As pontas do setup: o backend e o banco."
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

      <p className="hint">
        Tudo verde? O <Link href="/painel">painel</Link> soma o mês por natureza, e a{" "}
        <Link href="/revisao">fila de revisão</Link> responde ao que a Pluggy não soube categorizar.
      </p>
    </main>
  );
}
