"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const LINKS = [
  { href: "/", label: "Workbench" },
  { href: "/flows", label: "Flow builder" },
  { href: "/queue", label: "Review queue" },
  { href: "/data", label: "Data & training" },
  { href: "/metrics", label: "Model metrics" },
  { href: "/learning", label: "Learning (RL)" },
];

export default function Nav({ admin = false }: { admin?: boolean }) {
  const path = usePathname();
  const [pending, setPending] = useState(0);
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
  const links = admin
    ? [...LINKS, { href: "/admin", label: pending ? `Access approvals (${pending} waiting)` : "Access approvals" }]
    : LINKS;
  return (
    <nav className="nav">
      {links.map((l) => {
        const active = l.href === "/" ? path === "/" : path.startsWith(l.href);
        return (
          <Link key={l.href} href={l.href} className={active ? "active" : ""}>
            {l.label}
          </Link>
        );
      })}
    </nav>
  );
}
