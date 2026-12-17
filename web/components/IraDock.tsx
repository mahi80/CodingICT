"use client";

// Ira in the corner of every signed-in page. She watches the app's own calls to /api: working while a request is
// out, a wave when something is saved, and angry with a short message when the server says something went wrong.
import { useEffect, useRef, useState } from "react";
import Avatar, { type Mood } from "@/components/Avatar";

type Say = { mood: Mood; text: string } | null;

const NAME: [RegExp, string][] = [
  [/\/encounters\/[^/]+\/review/, "review"], [/\/encounters$/, "coding run"], [/\/e2e\//, "end-to-end run"],
  [/\/ingest\//, "document upload"], [/\/showcase/, "showcase"], [/\/intake\//, "bill reading"], [/\/flows/, "flow"],
  [/\/train|\/autolearn|\/stp/, "training job"],
];
const named = (url: string) => NAME.find(([re]) => re.test(url))?.[1];
const what = (url: string) => named(url) ?? "request";

export default function IraDock() {
  const [busy, setBusy] = useState(0);
  const [say, setSay] = useState<Say>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => {
    const w = window as unknown as { __iraFetch?: boolean };
    if (w.__iraFetch) return;
    w.__iraFetch = true;
    const orig = window.fetch.bind(window);
    const flash = (s: Say, ms: number) => { clearTimeout(timer.current); setSay(s); timer.current = setTimeout(() => setSay(null), ms); };
    window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      const mine = url.includes("/api/") && !url.includes("/api/auth/");
      const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
      if (!mine) return orig(input, init);
      setBusy((n) => n + 1);
      try {
        const res = await orig(input, init);
        if (res.status >= 500) flash({ mood: "angry", text: `The ${what(url)} failed on the server (${res.status}).` }, 6000);
        else if (res.status >= 400 && method !== "GET") flash({ mood: "angry", text: `The ${what(url)} was refused (${res.status}).` }, 5000);
        else if (res.ok && method !== "GET" && named(url)) flash({ mood: "happy", text: `Done: ${what(url)}.` }, 2500);
        return res;
      } catch (e) {
        flash({ mood: "angry", text: "I could not reach the server." }, 6000);
        throw e;
      } finally {
        setBusy((n) => Math.max(0, n - 1));
      }
    };
  }, []);

  const mood: Mood = say?.mood ?? (busy > 0 ? "thinking" : "idle");
  return (
    <div className="ira-dock" aria-live="polite">
      {say && <div className={`ira-say ira-say-${say.mood}`}>{say.text}</div>}
      <Avatar mood={mood} size={64} />
    </div>
  );
}
