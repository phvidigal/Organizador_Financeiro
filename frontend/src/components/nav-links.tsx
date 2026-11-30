"use client";

// Os links da barra, com a página atual marcada. Cliente só por causa do
// `usePathname`: o layout não sabe em que rota está.
//
// No celular a barra rola de lado, e a aba atual podia ficar escondida fora da
// tela — o efeito a traz para a vista a cada troca de rota.

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

const LINKS = [
  { href: "/painel", label: "Painel" },
  { href: "/transacoes", label: "Transações" },
  { href: "/revisao", label: "Revisão" },
  { href: "/regras", label: "Regras" },
  { href: "/conexoes", label: "Conexões" },
  { href: "/diagnostico", label: "Diagnóstico" },
];

export function NavLinks({ reviewCount }: { reviewCount: number | null }) {
  const pathname = usePathname();
  const nav = useRef<HTMLElement>(null);

  useEffect(() => {
    const atual = nav.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!atual || !nav.current || nav.current.scrollWidth <= nav.current.clientWidth) return;
    atual.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [pathname]);

  return (
    <nav className="nav" aria-label="Principal" ref={nav}>
      {LINKS.map(({ href, label }) => (
        <Link
          key={href}
          href={href}
          aria-current={pathname === href || pathname.startsWith(`${href}/`) ? "page" : undefined}
        >
          {label}
          {href === "/revisao" && reviewCount !== null && reviewCount > 0 && (
            <span className="nav-count" aria-label={`${reviewCount} aguardando resposta`}>
              {reviewCount > 99 ? "99+" : reviewCount}
            </span>
          )}
        </Link>
      ))}
    </nav>
  );
}
