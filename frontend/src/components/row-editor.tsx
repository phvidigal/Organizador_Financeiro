"use client";

// Uma linha do extrato com a correção de categoria, fechada até alguém pedir.
//
// Com o seletor aberto em toda linha, a página de 100 lançamentos carregava 5 mil
// `<option>` e 100 componentes com estado para corrigir, quando muito, um. Fechado,
// o extrato é só leitura; a taxonomia vem do backend na primeira vez que um editor
// abre, e fica em memória para os próximos.
//
// O editor aberto ocupa uma linha própria, de largura total, logo abaixo: dentro da
// última célula ele alargava a coluna e espremia a descrição de todas as linhas.
// As células do lançamento chegam prontas do Server Component, como `children`.

import { useState } from "react";

import { CategoryPicker } from "@/components/category-picker";
import { BROWSER_API, type Category, type Kind } from "@/lib/api";

let categoriesRequest: Promise<Category[]> | null = null;

function loadCategories(): Promise<Category[]> {
  categoriesRequest ??= fetch(`${BROWSER_API}/categories`)
    .then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json() as Promise<Category[]>;
    })
    .catch((err) => {
      // Falhou: a próxima abertura tenta de novo, em vez de herdar o erro.
      categoriesRequest = null;
      throw err;
    });
  return categoriesRequest;
}

export function EditableRow({
  children,
  columns,
  transactionId,
  currentCategoryId,
  currentKind,
  suggestedPattern,
}: {
  children: React.ReactNode;
  // Quantas colunas a tabela tem, contando a do botão — a linha do editor as ocupa.
  columns: number;
  transactionId: string;
  currentCategoryId: string | null;
  currentKind: Kind;
  suggestedPattern: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [categories, setCategories] = useState<Category[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    setError(null);
    if (!categories) {
      try {
        setCategories(await loadCategories());
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        return;
      }
    }
    setOpen(true);
  }

  const editorId = `editor-${transactionId}`;

  return (
    <>
      <tr className={open ? "row-editing" : undefined}>
        {children}
        <td className="row-action">
          <button
            className="button-small"
            aria-expanded={open}
            aria-controls={open ? editorId : undefined}
            onClick={toggle}
          >
            {open ? "Fechar" : "Corrigir"}
          </button>
          {error && <span className="status-fail desc-sub">{error}</span>}
        </td>
      </tr>
      {open && categories && (
        <tr className="row-editor-open" id={editorId}>
          <td colSpan={columns}>
            <CategoryPicker
              transactionId={transactionId}
              categories={categories}
              currentCategoryId={currentCategoryId}
              currentKind={currentKind}
              suggestedPattern={suggestedPattern}
              onSaved={() => setOpen(false)}
            />
          </td>
        </tr>
      )}
    </>
  );
}
