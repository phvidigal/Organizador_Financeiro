"use client";

// Dispara a categorização da fila e acompanha até terminar.
//
// O sync já encadeia a categorização sozinho; este botão é para o que sobrou — o
// Ollama estava desligado na hora, ou uma regra desativada devolveu linhas à fila.
// O job roda em background no backend: aqui só se pergunta o status a cada poucos
// segundos e, ao fim, a tela é revalidada para as respostas novas aparecerem.

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { BROWSER_API, type CategorizationStatusRead } from "@/lib/api";

const POLL_MS = 3000;

export function CategorizeButton({
  pending,
  running: runningAtLoad,
}: {
  pending: number;
  running: boolean;
}) {
  const router = useRouter();
  const [running, setRunning] = useState(runningAtLoad);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!running) return;
    let cancelado = false;

    async function poll() {
      try {
        const res = await fetch(`${BROWSER_API}/categorization/status`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const status = (await res.json()) as CategorizationStatusRead;
        if (cancelado) return;
        if (status.running) {
          timer.current = setTimeout(poll, POLL_MS);
          return;
        }
        setRunning(false);
        const fim = status.last_outcome;
        if (fim?.error?.type === "OllamaUnavailableError") {
          // O caso comum, e inofensivo: nada foi marcado como falha, a fila espera.
          setError("o Ollama não respondeu — os lançamentos continuam na fila. Confira em Diagnóstico.");
        } else if (fim?.error) {
          setError(`a execução parou: ${String(fim.error.message ?? fim.error.type ?? "erro")}`);
        } else if (fim) {
          const partes = [`${fim.categorized} decidida(s)`, `${fim.needs_review} para revisar`];
          if (fim.by_rule > 0) partes.push(`${fim.by_rule} por regra`);
          if (fim.failed > 0) partes.push(`${fim.failed} com falha`);
          setResult(partes.join(" · ") + (fim.warnings.length ? ` — ${fim.warnings[0]}` : ""));
        }
        router.refresh();
      } catch (err) {
        if (!cancelado) {
          setRunning(false);
          setError(err instanceof Error ? err.message : String(err));
        }
      }
    }

    timer.current = setTimeout(poll, POLL_MS);
    return () => {
      cancelado = true;
      if (timer.current) clearTimeout(timer.current);
    };
  }, [running, router]);

  async function start() {
    setError(null);
    setResult(null);
    try {
      const res = await fetch(`${BROWSER_API}/categorization/run`, { method: "POST" });
      // 409: já havia uma execução — acompanhar a que está em curso dá no mesmo.
      if (!res.ok && res.status !== 409) {
        const body = await res.json().catch(() => ({}));
        setError(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
        return;
      }
      setRunning(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  if (pending === 0 && !running && !result && !error) return null;

  return (
    <span className="row">
      {/* Fila vazia depois de uma execução: fica só o resumo dela, sem um
          "Categorizar 0" que dispararia um job à toa. */}
      {(running || pending > 0) && (
        <button className="button-primary" onClick={start} disabled={running}>
          {running ? "Categorizando…" : `Categorizar ${pending} na fila`}
        </button>
      )}
      <span role="status">
        {result && <span className="muted">{result}</span>}
        {error && <span className="status-fail">{error}</span>}
      </span>
    </span>
  );
}
