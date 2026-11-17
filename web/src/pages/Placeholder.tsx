// Stand-in for screens still being built (ui T8 steps 2+). Removed when the
// last screen lands.
export function Placeholder({ title }: { title: string }) {
  return (
    <header>
      <h1 style={{ margin: 0, fontSize: 30, lineHeight: 1.1, fontWeight: 700 }}>{title}</h1>
      <p style={{ color: "var(--muted-foreground)" }}>This screen is being built.</p>
    </header>
  );
}
