import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { auth, AUTH_DISABLED, PROVIDERS, signIn } from "@/auth";
import IntroVideo from "@/components/IntroVideo";
import EvidenceNote from "@/components/EvidenceNote";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "CodingICT - autonomous medical coding you can see inside",
  description: "Reads the clinical note and produces ICD-10-CM codes and the E/M level, with evidence for every code and a human whenever it is unsure.",
};

const STEPS = [
  ["Read", "A transformer trained on your own labeled notes finds the clinical concepts and marks the words behind each one."],
  ["Apply the guidelines", "ICD-10-CM guideline rules turn concepts into final codes. Medical decision-making rules set the E/M level."],
  ["Decide", "It auto-codes only where it can meet your precision target. Anything it is unsure about goes to a coder."],
  ["Learn", "Each approval or correction is a reward. A new model goes live only if it beats the current one on held-out data."],
];

const TICKER = ["E11.22", "N18.30", "I10", "E78.5", "J20.9", "M54.50", "F41.1", "Z23", "99213", "99214", "R05.9", "K21.9", "E03.9", "G47.00", "99203", "M17.11", "J45.909", "99215", "N39.0", "Z00.00"];

const SHOTS = [
  ["/shots/result.jpg", "Codes with evidence", "Every code, its confidence, and the words in the note behind it."],
  ["/shots/flow.jpg", "A flow you can watch", "A test run lights each step green, amber or red as it goes."],
  ["/shots/review.jpg", "A person decides when unsure", "Approve or correct. The decision is recorded and feeds learning."],
  ["/shots/nuclei.jpg", "Nuclei, the assistant", "Looks up codes and answers from live data. Asks before it changes anything."],
];

const TRUST = [
  ["Evidence for every code", "Each code links to the sentence that supports it, so coders and auditors see why it was chosen."],
  ["Fails safe", "Unsure, conflicting or flagged claims go to a person, never straight to the payer."],
  ["Clean claims, not just codes", "Versioned pre-bill edits check each claim against the payer's rules on the date of service. Any past decision can be replayed."],
  ["Private by design", "Run the LLM locally with Ollama. Sign in with Google or Microsoft; only approved people get in."],
];

const CONTROL = [
  ["Autonomy you earn", "Start in shadow mode: coders confirm every claim while the system's would-be decisions are measured. Turn automation on only where agreement is proven."],
  ["Learns from your coders", "Reviews feed reinforcement learning, behind a promotion gate that blocks regressions."],
  ["Your data, no code", "Upload labeled notes as CSV or JSON and train. AutoML picks the models and thresholds."],
  ["Your workflow", "Drag and drop flows: specialty queues, rule checks, an LLM second opinion, webhooks, all on LangGraph."],
];

export default async function Welcome({ searchParams }: { searchParams: Promise<{ callbackUrl?: string; error?: string }> }) {
  const sp = await searchParams;
  const session = AUTH_DISABLED ? null : await auth();
  const signedIn = AUTH_DISABLED || !!session?.user;
  const to = sp.callbackUrl?.startsWith("/") ? sp.callbackUrl : "/";
  if (session?.user && session.access !== "approved" && sp.callbackUrl) redirect("/pending");

  const buttons = signedIn ? (
    <a className="cta" href="/">Open CodingICT</a>
  ) : (
    <div className="cta-row">
      {PROVIDERS.map((p) => (
        <form
          key={p.id}
          action={async () => {
            "use server";
            await signIn(p.id, { redirectTo: to });
          }}
        >
          <button className="primary cta" type="submit">
            Sign in with {p.id === "microsoft-entra-id" ? "Microsoft" : p.name}
          </button>
        </form>
      ))}
      {PROVIDERS.length === 0 && <p className="err">No sign-in provider is configured on this server.</p>}
    </div>
  );

  const list = (items: string[][]) => (
    <dl className="rules">
      {items.map(([t, d]) => (
        <div key={t}><dt>{t}</dt><dd>{d}</dd></div>
      ))}
    </dl>
  );

  return (
    <div className="landing">
      <div className="land-top">
      <nav className="land-bar">
        <span className="land-brand">
          <span className="brand-mark" aria-hidden>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
          </span>
          CodingICT
        </span>
        <a href="#how">How it works</a>
      </nav>

      <header className="land-hero">
        <div className="land-copy">
          <h1>Medical coding you can see inside.</h1>
          <p className="lede">
            CodingICT reads the clinical note and produces the claim: ICD-10-CM diagnoses and the E/M visit level.
            Every code shows its evidence, and a person decides whenever the system is unsure.
          </p>
          {sp.error && <p className="err">Sign-in failed ({sp.error}). Try again or contact the administrator.</p>}
          {buttons}
          <p className="muted small">Access is by approval. Your first sign-in sends a request to the administrator.</p>
        </div>
        <EvidenceNote />
      </header>
      </div>

      <div className="ticker" aria-hidden>
        <div className="ticker-track">
          {[0, 1].map((k) => (
            <div className="ticker-set" key={k}>
              {TICKER.map((c) => <span key={c}>{c}</span>)}
            </div>
          ))}
        </div>
      </div>

      <section className="land-film" aria-label="Walkthrough video">
        <div className="wrap">
          <div className="film-head">
            <h2>From any document to a reviewed claim</h2>
            <p>A 72-second screen recording of the live app: upload, read, code, flow health, human review, assistant.</p>
          </div>
          <IntroVideo />
        </div>
      </section>

      <section className="wrap land-shots" aria-label="The product">
        <h2>The real tool, not a mock-up</h2>
        <div className="shots">
          {SHOTS.map(([src, t, d]) => (
            <figure key={src} className="shot">
              <div className="frame"><i /><i /><i /><img src={src} alt={t} loading="lazy" width={1000} height={620} /></div>
              <figcaption><b>{t}</b><span>{d}</span></figcaption>
            </figure>
          ))}
        </div>
      </section>

      <section id="how" className="wrap land-how">
        <h2>How a note becomes a claim</h2>
        <ol className="path">
          {STEPS.map(([t, d], i) => (
            <li key={t}>
              <span className="num">{i + 1}</span>
              <b>{t}</b>
              <p>{d}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="wrap land-why">
        <h2>Why teams trust it</h2>
        <div className="two">
          <div><h3>Trust</h3>{list(TRUST)}</div>
          <div><h3>Control</h3>{list(CONTROL)}</div>
        </div>
      </section>

      <section className="land-end">
        <div className="wrap">
          <h2>See a note turn into a claim.</h2>
          {buttons}
        </div>
      </section>

      <footer className="wrap muted small">
        Demo models are trained on synthetic notes; reported accuracy on real data depends on your data. Do not paste
        real patient information into a deployment that is not covered by your compliance program.
      </footer>
    </div>
  );
}
