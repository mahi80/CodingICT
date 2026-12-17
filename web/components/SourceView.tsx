"use client";

// The scanned page with a box around every line the reader used. Click a bill line (or a box) to see where the
// value came from. Amber boxes were read with low confidence and are worth a second look.
import { useState } from "react";

export type Page = { page: number; width: number; height: number; image: string };
export type Block = { page: number; start: number; end: number; bbox: number[] | null; confidence: number | null };
export type Item = { description: string; amount: number; category?: string; source?: { page: number | null; start: number; end: number } | null };

const money = (n: number) => n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export default function SourceView({ pages, blocks, text, items = [] }: { pages: Page[]; blocks: Block[]; text: string; items?: Item[] }) {
  const [sel, setSel] = useState<number | null>(null);
  const blockOf = (pos: number) => blocks.findIndex((b) => b.start <= pos && pos < b.end);
  const selItem = sel == null ? -1 : items.findIndex((it) => it.source && blockOf(it.source.start) === sel);
  if (!pages.length) return null;

  return (
    <div className="source-view">
      <div className="source-pages">
        {pages.map((pg) => (
          <figure key={pg.page} className="source-page">
            <div style={{ position: "relative" }}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={pg.image} alt={`Page ${pg.page} as read`} style={{ width: "100%", display: "block" }} />
              <svg viewBox={`0 0 ${pg.width} ${pg.height}`} preserveAspectRatio="none" style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}>
                {blocks.map((b, i) => b.page === pg.page && b.bbox && (
                  <rect key={i} x={b.bbox[0] - 6} y={b.bbox[1] - 4} width={b.bbox[2] - b.bbox[0] + 12} height={b.bbox[3] - b.bbox[1] + 8} rx={6}
                        className={`src-box ${sel === i ? "on" : ""} ${(b.confidence ?? 1) < 0.8 ? "low" : ""}`}
                        onClick={() => setSel(sel === i ? null : i)}>
                    <title>{text.slice(b.start, b.end)}{b.confidence != null ? ` (read with ${Math.round(b.confidence * 100)}% confidence)` : ""}</title>
                  </rect>
                ))}
              </svg>
            </div>
            <figcaption className="muted small">Page {pg.page}. Click a box or a line to match them. Amber boxes were read with low confidence.</figcaption>
          </figure>
        ))}
      </div>
      {items.length > 0 && (
        <table className="t source-items">
          <thead><tr><th>Bill line</th><th style={{ textAlign: "right" }}>Amount</th></tr></thead>
          <tbody>
            {items.map((it, k) => {
              const bi = it.source ? blockOf(it.source.start) : -1;
              return (
                <tr key={k} className={`click ${selItem === k ? "sel" : ""}`} onClick={() => setSel(bi >= 0 && sel !== bi ? bi : null)}>
                  <td>{it.description}{bi < 0 && <span className="muted small"> (not found on the page)</span>}</td>
                  <td style={{ textAlign: "right" }}>{money(it.amount)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
