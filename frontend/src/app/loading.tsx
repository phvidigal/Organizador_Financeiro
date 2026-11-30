// Enquanto o Server Component busca no backend, a barra de topo já está na tela
// (vem do layout) e o conteúdo mostra a forma do que vem.

export default function Loading() {
  return (
    <main aria-busy="true" aria-label="Carregando">
      <div className="skeleton" style={{ height: "2rem", width: "12rem", marginBottom: "0.5rem" }} />
      <div className="skeleton" style={{ height: "1rem", width: "20rem", marginBottom: "1.5rem" }} />
      <div className="cards">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="skeleton" style={{ height: "6.5rem" }} />
        ))}
      </div>
      <div className="skeleton" style={{ height: "16rem" }} />
    </main>
  );
}
