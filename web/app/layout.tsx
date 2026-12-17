import type { Metadata } from "next";
import "@xyflow/react/dist/style.css";
import "./globals.css";
import Nav from "@/components/Nav";
import Assistant from "@/components/Assistant";
import SideToggle from "@/components/SideToggle";
import IraDock from "@/components/IraDock";
import Journey from "@/components/Journey";
import { auth, AUTH_DISABLED, signOut } from "@/auth";

export const metadata: Metadata = {
  title: "CodingICT - autonomous medical coding flows",
  description: "Build, run and review autonomous ICD-10-CM / E/M coding flows.",
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const session = AUTH_DISABLED ? null : await auth();
  const inside = AUTH_DISABLED || session?.access === "approved";
  return (
    <html lang="en" suppressHydrationWarning>
      <body>
        {inside ? (
          <div className="shell">
            <aside className="side">
              <div className="brand">
                <span className="brand-mark" aria-hidden>
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12.5l4.5 4.5L19 7" /></svg>
                </span>
                CodingICT
              </div>
              <div className="brand-sub">Autonomous medical coding</div>
              <Nav admin={!!session?.admin} />
              <SideToggle />
              {session?.user && (
                <div className="who">
                  {session.user.email}
                  <form
                    action={async () => {
                      "use server";
                      await signOut({ redirectTo: "/welcome" });
                    }}
                  >
                    <button type="submit">Sign out</button>
                  </form>
                </div>
              )}
            </aside>
            <main className="main"><Journey />{children}</main>
            <Assistant />
            <IraDock />
          </div>
        ) : (
          <main className="main">{children}</main>
        )}
      </body>
    </html>
  );
}
