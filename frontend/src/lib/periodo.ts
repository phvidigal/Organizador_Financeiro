// Meses de calendário, sem `new Date("2026-08-01")`.
//
// Data pura não tem fuso, e o JS a interpreta como UTC: no Brasil, isso cai no dia
// anterior. Tudo aqui é aritmética de calendário em UTC, e só o "mês corrente" olha
// o relógio — no fuso do titular, porque o container do Next roda em UTC.

import { FUSO } from "@/lib/api";

export type Periodo = { mes: string; from: string; to: string };

const MES = /^\d{4}-(0[1-9]|1[0-2])$/;

export function mesValido(valor: string | undefined): valor is string {
  return Boolean(valor && MES.test(valor));
}

export function mesCorrente(agora: Date = new Date()): string {
  const partes = new Intl.DateTimeFormat("en-CA", {
    timeZone: FUSO,
    year: "numeric",
    month: "2-digit",
  }).formatToParts(agora);
  const ano = partes.find((p) => p.type === "year")?.value;
  const mes = partes.find((p) => p.type === "month")?.value;
  return `${ano}-${mes}`;
}

/** O mês pedido, ou o corrente; com o primeiro e o último dia. */
export function periodo(param: string | undefined): Periodo {
  const mes = mesValido(param) ? param : mesCorrente();
  const [ano, m] = mes.split("-").map(Number);
  // Dia 0 do mês seguinte é o último deste.
  const ultimo = new Date(Date.UTC(ano, m, 0)).getUTCDate();
  return { mes, from: `${mes}-01`, to: `${mes}-${String(ultimo).padStart(2, "0")}` };
}

export function deslocar(mes: string, delta: number): string {
  const [ano, m] = mes.split("-").map(Number);
  const alvo = new Date(Date.UTC(ano, m - 1 + delta, 1));
  return `${alvo.getUTCFullYear()}-${String(alvo.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** "agosto de 2026". Minúsculo, como o pt-BR escreve. */
export function nomeDoMes(mes: string): string {
  const [ano, m] = mes.split("-").map(Number);
  return new Intl.DateTimeFormat("pt-BR", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(ano, m - 1, 1)));
}

/** "ago" — o rótulo do eixo do gráfico. */
export function nomeCurtoDoMes(mes: string): string {
  const [ano, m] = mes.split("-").map(Number);
  return new Intl.DateTimeFormat("pt-BR", { month: "short", timeZone: "UTC" })
    .format(new Date(Date.UTC(ano, m - 1, 1)))
    .replace(".", "");
}

/** "qui., 27 de nov." — cabeçalho de dia no extrato. */
export function nomeDoDia(data: string): string {
  const [ano, m, d] = data.split("-").map(Number);
  return new Intl.DateTimeFormat("pt-BR", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(ano, m - 1, d)));
}

// Não é `text-transform: capitalize`: ele poria maiúscula em toda palavra, e o
// "de" de "agosto de 2026" viraria "De".
export function capitalizar(texto: string): string {
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}
