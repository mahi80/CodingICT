"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";

// Collapses the left menu to an icon rail. The choice is remembered; with no choice yet the flow
// editor opens with the rail so the canvas gets the room.
export default function SideToggle() {
  const path = usePathname();
  const [rail, setRail] = useState(false);

  useEffect(() => {
    let pref: string | null = null;
    try { pref = localStorage.getItem("codingict.side"); } catch { /* storage unavailable */ }
    const r = pref ? pref === "rail" : /^\/flows\/[^/]+/.test(path);
    setRail(r);
    document.documentElement.dataset.side = r ? "rail" : "full";
  }, [path]);

  function flip() {
    const r = !rail;
    setRail(r);
    document.documentElement.dataset.side = r ? "rail" : "full";
    try { localStorage.setItem("codingict.side", r ? "rail" : "full"); } catch { /* storage unavailable */ }
  }

  return (
    <button className="side-toggle" onClick={flip} aria-label={rail ? "Expand menu" : "Collapse menu"} title={rail ? "Expand menu" : "Collapse menu"}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <rect x="3" y="4" width="18" height="16" rx="3" /><path d={rail ? "M9 4v16M13 10l2 2-2 2" : "M9 4v16M15 10l-2 2 2 2"} />
      </svg>
    </button>
  );
}
