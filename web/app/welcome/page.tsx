import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { auth, AUTH_DISABLED, PROVIDERS, signIn } from "@/auth";
import IntroVideos from "@/components/IntroVideos";
import Avatar from "@/components/Avatar";
import EvidenceNote from "@/components/EvidenceNote";
import HowTrust from "@/components/HowTrust";
import LandingAssistant from "@/components/LandingAssistant";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "CodingICT - autonomous medical coding you can see inside",
  description: "Reads the clinical note and produces ICD-10-CM codes and the E/M level, with evidence for every code and a human whenever it is unsure.",
};

const TICKER = ["E11.22", "N18.30", "I10", "E78.5", "J20.9", "M54.50", "F41.1", "Z23", "99213", "99214", "R05.9", "K21.9", "E03.9", "G47.00", "99203", "M17.11", "J45.909", "99215", "N39.0", "Z00.00"];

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

      <header className="land-hero two-up">
        <div className="land-copy">
          <h1>Medical coding you can see inside.</h1>
          <div className="land-say">
            <div className="hero-ira"><Avatar mood="happy" size={84} label="Ira, the CodingICT guide, waving hello" /></div>
            <p className="lede">
              CodingICT reads the clinical note and produces the claim. Every code shows its evidence, and a person
              decides whenever the system is unsure. Watch it at work in India and in the United States.
            </p>
            {sp.error && <p className="err">Sign-in failed ({sp.error}). Try again or contact the administrator.</p>}
            {buttons}
            <p className="muted small">Access is by approval. Your first sign-in sends a request to the administrator.</p>
          </div>
        </div>
        <div className="hero-film"><IntroVideos /></div>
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
        <div className="wrap film-grid">
          <div className="film-head">
            <h2>Every code points to its evidence</h2>
            <p>The note is read, each code is linked to the words that support it, and anything uncertain goes to a person.</p>
          </div>
          <EvidenceNote />
        </div>
      </section>

      <section id="how" className="land-how">
        <div className="wrap">
          <h2>How a note becomes a claim</h2>
          <HowTrust />
        </div>
      </section>

      {!signedIn && <LandingAssistant />}

      <footer className="wrap muted small">
        Demo models are trained on synthetic notes; reported accuracy on real data depends on your data. Do not paste
        real patient information into a deployment that is not covered by your compliance program.
      </footer>
    </div>
  );
}
