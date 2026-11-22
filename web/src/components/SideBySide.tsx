/**
 * A file's text in two columns, line for line (web W38): the whole text, in one scroll, a line
 * of the left column level with the same line of the right one, so a long document can be read
 * across without either side drifting. Used by Detection Review (web W33) and the redaction
 * job's side by side (web W34).
 *
 * Each column is its own region (read through as a whole by a screen reader); the two are laid
 * out on one grid, row by row, so the taller of two cells sets the row's height. On a phone the
 * columns stack, each whole, as before. Nothing here changes what text is shown: the pages
 * pass what the API sent (shapes, or the original a reviewer asked for).
 */
import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";

export type SideRow = {
  key: string; kind: "title" | "line"; left: ReactNode; right: ReactNode;
  /** The right cell spans this many rows (from this one); the rows it covers set `covered`. */
  rightRows?: number; covered?: boolean;
};

type Column = { id: string; title: string; sub: ReactNode; action?: ReactNode; note?: ReactNode };

const at = (row: string) => ({ "--r": row }) as CSSProperties;
const FIRST = 3;  // row 1: the heads; row 2: the notes

export function SideBySide({ level = "h2", left, right, rows, cover, selection }: {
  level?: "h2" | "h3"; left: Column; right: Column; rows: SideRow[];
  /** Shown in place of the left column's lines (the original, hidden). */
  cover?: ReactNode;
  /** When it changes, the selected detection is scrolled into view. */
  selection?: string | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  // A detection chosen in the table (or anywhere out of sight) is brought to the middle;
  // one already in sight, as when it is clicked in the text, stays where it is.
  useEffect(() => {
    const scroller = box.current;
    const hit = selection ? scroller?.querySelector(".dv-hit--on") : null;
    if (!scroller || !hit) return;
    const outer = scroller.getBoundingClientRect();
    const inner = hit.getBoundingClientRect();
    const head = scroller.querySelector(".sbs-head")?.getBoundingClientRect().height ?? 0;
    const hidden = inner.top < Math.max(outer.top + head, 0) || inner.bottom > Math.min(outer.bottom, window.innerHeight);
    if (hidden) hit.scrollIntoView?.({ block: "center" });
  }, [selection]);
  const Heading = level;
  // Both notes' cells are drawn when either has one, so the line between the columns is whole.
  const notes = Boolean(left.note || right.note);
  const head = (column: Column) => (
    <>
      <div className="sbs-head" style={at("1")}>
        <div>
          <Heading id={column.id} className="section-title">{column.title}</Heading>
          <span className="muted dv-sub">{column.sub}</span>
        </div>
        {column.action}
      </div>
      {notes && <div className="sbs-note" style={at("2")}>{column.note}</div>}
    </>
  );
  return (
    <div ref={box} className="card sbs">
      <section aria-labelledby={left.id} className="sbs-col">
        {head(left)}
        {cover ? <div className="sbs-cover" style={at(`${FIRST} / span ${Math.max(rows.length, 1)}`)}>{cover}</div>
          : rows.map((row, index) => (
            <div key={row.key} className={`sbs-cell sbs-${row.kind}`} style={at(String(FIRST + index))}>{row.left}</div>
          ))}
      </section>
      <section aria-labelledby={right.id} className="sbs-col sbs-col--right">
        {head(right)}
        {rows.map((row, index) => row.covered ? null : (
          <div key={row.key} className={`sbs-cell sbs-${row.kind}`}
               style={at(row.rightRows ? `${FIRST + index} / span ${row.rightRows}` : String(FIRST + index))}>{row.right}</div>
        ))}
      </section>
    </div>
  );
}
