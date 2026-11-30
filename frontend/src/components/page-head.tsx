// Título da página, com o resumo embaixo e as ações à direita.

import Link from "next/link";

export function PageHead({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: React.ReactNode;
  // Ações (botões, navegação de mês) alinhadas à direita do título.
  children?: React.ReactNode;
}) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="subtitle">{subtitle}</p>}
      </div>
      {children && <div className="row">{children}</div>}
    </div>
  );
}

/** A tela inteira quando o backend não responde: sem ele não há o que mostrar. */
export function BackendDown({ title, error }: { title: string; error: string }) {
  return (
    <main className="narrow">
      <PageHead title={title} />
      <p className="notice notice-warn" role="alert">
        <span className="notice-icon" aria-hidden="true">
          !
        </span>
        <span>
          Backend inacessível — {error}. Confira em <Link href="/diagnostico">Diagnóstico</Link>.
        </span>
      </p>
    </main>
  );
}
