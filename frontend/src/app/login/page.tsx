// Entrada no app quando o login está ligado (ver `app/core/auth.py` no backend).
//
// Com o login desligado — o app só local, como sempre foi —, a tela diz isso em
// vez de mostrar um formulário que não leva a lugar nenhum.

import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import { BackendDown, PageHead } from "@/components/page-head";
import { getSession } from "@/lib/server";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Entrar" };

export default async function Login() {
  const session = await getSession();
  if (session === null) return <BackendDown title="Entrar" error="o backend não respondeu" />;
  if (session.authenticated) redirect("/painel");

  return (
    <main className="narrow">
      <PageHead title="Entrar" subtitle="O extrato fica atrás desta senha." />
      {session.auth_enabled ? (
        <div className="card">
          <LoginForm />
        </div>
      ) : (
        <div className="card">
          <p>
            O login está desligado: o app só aceita acesso desta máquina, e não pede
            senha. Para publicá-lo, veja <code>docs/deploy.md</code>.
          </p>
          <p>
            <Link href="/painel">Abrir o painel</Link>
          </p>
        </div>
      )}
    </main>
  );
}
