"use client";

// The five steps of using CodingICT, shown at the top of each screen with the current one marked and the next one a click
// away, so the screens read as one tool rather than a list of pages. It can be folded away; the choice is remembered.
// Claims pages (cashless, billing, US claims) are a different job and show no coding steps.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const STEPS = [
  { n: 1, href: "/flows", title: "Build a flow", tip: "Pick or build the coding policy: which models run, which checks apply, and when a person must look.", paths: ["/flows", "/data"] },
  { n: 2, href: "/", title: "Run notes", tip: "Run a note, a scan or a batch through that flow. It is coded on its own or paused for a coder.", paths: ["/", "/run"] },
  { n: 3, href: "/queue", title: "Review", tip: "Coders approve, correct, or send a query to the provider. Every decision is recorded.", paths: ["/queue"] },
  { n: 4, href: "/metrics", title: "Measure", tip: "See how much is automated, and how safely, per risk tier with confidence intervals.", paths: ["/metrics"] },
  { n: 5, href: "/learning", title: "Improve", tip: "Corrections become training data; a gate blocks any new model that does worse.", paths: ["/learning"] },
];

function stepOf(path: string) {
  return STEPS.find((s) => s.paths.some((p) => (p === "/" ? path === "/" : path.startsWith(p))));
}

export default function Journey() {
  const path = usePathname();
  const [hidden, setHidden] = useState(false);
  useEffect(() => { try { setHidden(localStorage.getItem("journey-hidden") === "1"); } catch { /* storage may be blocked */ } }, []);
  const cur = stepOf(path);
  if (!cur) return null;
  const toggle = (h: boolean) => { setHidden(h); try { localStorage.setItem("journey-hidden", h ? "1" : "0"); } catch { /* ignore */ } };
  if (hidden) return <button className="journey-show ghost small" onClick={() => toggle(false)}>Show the steps</button>;
  const next = STEPS.find((s) => s.n === cur.n + 1);
  return (
    <nav className="journey" aria-label="How to use CodingICT">
      <ol>
        {STEPS.map((s) => (
          <li key={s.n} className={s.n === cur.n ? "now" : s.n < cur.n ? "done" : ""}>
            <Link href={s.href} aria-current={s.n === cur.n ? "step" : undefined}><span className="num">{s.n}</span>{s.title}</Link>
          </li>
        ))}
      </ol>
      <p className="journey-tip"><strong>Step {cur.n}: {cur.title}.</strong> {cur.tip}{next && <> <Link href={next.href}>Next: {next.title}</Link></>}</p>
      <button className="journey-hide ghost small" onClick={() => toggle(true)} title="Hide this guide on every page; bring it back with Show the steps">Hide steps</button>
    </nav>
  );
}
