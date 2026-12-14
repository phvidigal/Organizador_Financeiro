"use client";

// "Sair": apaga o cookie deste navegador (`POST /api/auth/logout`). Não revoga uma
// cópia do cookie — para isso, troca-se a senha (ver `app/core/auth.py`).

import { useRouter } from "next/navigation";
import { useState } from "react";

import { BROWSER_API } from "@/lib/api";

export function LogoutButton() {
  const router = useRouter();
  const [sending, setSending] = useState(false);

  async function sair() {
    setSending(true);
    try {
      await fetch(`${BROWSER_API}/auth/logout`, { method: "POST" });
    } finally {
      router.replace("/login");
      router.refresh();
    }
  }

  return (
    <button type="button" className="button-ghost nav-logout" onClick={sair} disabled={sending}>
      Sair
    </button>
  );
}
