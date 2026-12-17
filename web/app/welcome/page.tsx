import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { auth, AUTH_DISABLED, PROVIDERS, signIn } from "@/auth";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "CodingICT - autonomous medical coding you can see inside",
  description: "Reads the clinical note and produces ICD-10-CM codes and the E/M level, with evidence for every code and a human whenever it is unsure.",
};

const STEPS = [
  ["Read", "A transformer trained on your own labeled notes finds the clinical concepts and marks the words that support each one."],
  ["Apply the guidelines", "ICD-10-CM guideline rules turn concepts into final codes; medical decision-making rules set the E/M level."],
  ["Decide", "An AutoML router auto-codes only when it can meet your precision target. Any disagreement goes to a coder."],
  ["Learn", "Every approval or correction is a reward. Reinforcement learning (GRPO) improves the model, and a new version goes live only if it does better on held-out data."],
];

const WHY = [
  ["Evidence for every code", "Each code links to the sentence that supports it, so coders and auditors see why it was chosen."],
  ["Fails safe", "Unsure, conflicting or flagged claims go to a person, never straight to the payer."],
  ["Clean claims, not just codes", "Versioned pre-bill edits check each claim against the rules in force for the payer on the date of service, and any past decision can be replayed."],
  ["Autonomy you earn", "Start in shadow mode: coders confirm every claim while the system's would-be decisions are measured. Turn automation on only where agreement is proven."],
  ["Learns from your coders", "Reviews feed reinforcement learning, behind a promotion gate that blocks regressions."],
  ["Your data, no code", "Upload labeled notes as CSV or JSON and train. AutoML picks the models and thresholds."],
  ["Your workflow", "Drag and drop flows: specialty queues, rule checks, LLM second opinion, webhooks, on LangGraph."],
  ["Private by design", "Run the LLM locally with Ollama. Sign in with Google or Microsoft, and only approved people get in."],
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

  return (
    <div className="landing">
      <header className="hero">
        <div className="brand">CodingICT</div>
        <h1>Autonomous medical coding you can see inside.</h1>
        <p className="lede">
          CodingICT reads the clinical note and produces the claim: ICD-10-CM diagnoses and the E/M visit level.
          Every code shows its evidence, and a person decides whenever the system is unsure.
        </p>
        {sp.error && <p className="err">Sign-in failed ({sp.error}). Try again or contact the administrator.</p>}
        {buttons}
        <p className="muted small">Access is by approval. Your first sign-in sends a request to the administrator.</p>
      </header>

      <section className="video-wrap">
        <video controls preload="metadata" poster="/intro-poster.jpg" playsInline>
          <source src="/intro.mp4" type="video/mp4" />
          <track kind="captions" src="/intro.vtt" srcLang="en" label="English" default />
        </video>
      </section>

      <section>
        <h2>What it does</h2>
        <ol className="steps">
          {STEPS.map(([t, d], i) => (
            <li key={t}>
              <span className="num">{i + 1}</span>
              <div><b>{t}</b><p>{d}</p></div>
            </li>
          ))}
        </ol>
      </section>

      <section>
        <h2>What sets it apart</h2>
        <div className="why">
          {WHY.map(([t, d]) => (
            <div className="card" key={t}><b>{t}</b><p>{d}</p></div>
          ))}
        </div>
      </section>

      <footer className="muted small">
        Demo models are trained on synthetic notes; reported accuracy on real data depends on your data. Do not paste
        real patient information into a deployment that is not covered by your compliance program.
      </footer>
    </div>
  );
}
