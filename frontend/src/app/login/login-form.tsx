"use client";

// O formulário de senha. O backend grava o cookie (`HttpOnly`) na resposta do
// `POST /api/auth/login`; daqui só se navega para o painel.

import { useRouter } from "next/navigation";
import { useState } from "react";

import { BROWSER_API } from "@/lib/api";

export function LoginForm() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      const res = await fetch(`${BROWSER_API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (res.ok) {
        // `replace`: voltar no navegador não deve reabrir a tela de senha.
        router.replace("/painel");
        router.refresh();
        return;
      }
      const body = await res.json().catch(() => null);
      setError(body?.detail ?? `HTTP ${res.status}`);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack">
      <label className="field">
        <span>Senha</span>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          autoFocus
          required
        />
      </label>
      <div className="row">
        <button type="submit" disabled={sending || password === ""}>
          {sending ? "Conferindo…" : "Entrar"}
        </button>
      </div>
      {error && (
        <p className="status-fail" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
