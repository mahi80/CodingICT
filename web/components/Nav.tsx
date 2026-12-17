"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

const I = (d: ReactNode) => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    {d}
  </svg>
);

type L = { href: string; label: string; icon: ReactNode; group?: string };
const LINKS: L[] = [
  { href: "/flows", label: "Flow builder", icon: I(<><rect x="3" y="4" width="6" height="6" rx="1.5" /><rect x="15" y="14" width="6" height="6" rx="1.5" /><path d="M9 7h3a3 3 0 0 1 3 3v4" /></>), group: "Set up" },
  { href: "/data", label: "Data and training", icon: I(<><ellipse cx="12" cy="6" rx="8" ry="3" /><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" /></>) },
  { href: "/", label: "Workbench", icon: I(<><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></>), group: "Run" },
  { href: "/run", label: "End-to-end run", icon: I(<><path d="M4 12h12" /><path d="M12 6l6 6-6 6" /><path d="M20 5v14" /></>) },
  { href: "/billing", label: "Bill and policy", icon: I(<><path d="M6 3h12v18l-3-2-3 2-3-2-3 2z" /><path d="M9 8h6M9 12h6" /></>) },
  { href: "/tpa", label: "Cashless claims", icon: I(<><path d="M4 7h16v10H4z" /><path d="M4 11h16" /><path d="M8 15h3" /></>) },
  { href: "/queue", label: "Review queue", icon: I(<><path d="M5 12l4 4 10-10" /><rect x="3" y="3" width="18" height="18" rx="3" /></>), group: "Review" },
  { href: "/metrics", label: "Model metrics", icon: I(<><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></>), group: "Measure" },
  { href: "/learning", label: "Learning", icon: I(<><path d="M3 17l6-6 4 4 8-8" /><path d="M15 7h6v6" /></>) },
  { href: "/showcase", label: "Showcase", icon: I(<><path d="M5 4h14v16H5z" /><path d="M9 9l6 3-6 3z" /></>), group: "Demo" },
];

export default function Nav({ admin = false }: { admin?: boolean }) {
  const path = usePathname();
  const [pending, setPending] = useState(0);
  const [market, setMarket] = useState<{ market: string; screens: string[] | null } | null>(null);
  useEffect(() => {
    const load = () => fetch("/api/market", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then(setMarket).catch(() => null);
    load();
    window.addEventListener("codingict:market", load);
    return () => window.removeEventListener("codingict:market", load);
  }, []);
  useEffect(() => {
    if (!admin) return;
    const check = () =>
      fetch("/api/admin/pending-count", { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : { pending: 0 }))
        .then((d) => setPending(d.pending ?? 0))
        .catch(() => null);
    check();
    const t = setInterval(check, 30_000);
    return () => clearInterval(t);
  }, [admin, path]);
  const shown = market?.screens ? LINKS.filter((l) => market.screens!.includes(l.href)) : LINKS;
  // a group label stays with the first visible link of its group
  let lastGroup = "";
  const visible = shown.map((l) => {
    const g = l.group ?? LINKS.slice(0, LINKS.indexOf(l)).reverse().find((x) => x.group)?.group ?? "";
    const out = { ...l, group: g !== lastGroup ? g : undefined };
    lastGroup = g;
    return out;
  });
  const links = admin
    ? [...visible, { href: "/admin", label: "Access approvals", group: "Admin", icon: I(<><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20c.6-3.5 3.2-5.5 6.5-5.5s5.9 2 6.5 5.5M17 11l2 2 3-4" /></>) }]
    : visible;
  return (
    <nav className="nav" aria-label="Main">
      {market && market.market !== "ALL" && <div className="nav-group" title="Chosen by an admin under Access approvals">Market: {market.market === "IN" ? "India" : "United States"}</div>}
      {links.map((l) => {
        const active = l.href === "/" ? path === "/" : path.startsWith(l.href);
        return (
          <span key={l.href} style={{ display: "contents" }}>
          {l.group && <div className="nav-group">{l.group}</div>}
          <Link href={l.href} className={active ? "active" : ""} aria-current={active ? "page" : undefined}>
            {l.icon}
            <span className="lbl">{l.label}</span>
            {l.href === "/admin" && pending > 0 && <span className="count" title={`${pending} waiting for approval`}>{pending}</span>}
          </Link>
          </span>
        );
      })}
    </nav>
  );
}
