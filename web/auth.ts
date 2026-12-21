// Sign-in with Google or Microsoft (Auth.js). Signing in is not enough to use the tool:
// the backend keeps every new person as "pending" until an admin (ADMIN_EMAILS) approves them.
import NextAuth from "next-auth";
import Google from "next-auth/providers/google";
import MicrosoftEntraID from "next-auth/providers/microsoft-entra-id";
import { accessOf, recordLogin } from "@/lib/backend";

/** Local development only. Never set this on a deployed service. */
export const AUTH_DISABLED = process.env.AUTH_DISABLED === "1";
// Production (CODINGICT_ENV=production, or any Render service) must never run without sign-in.
const PRODUCTION = process.env.CODINGICT_ENV === "production" || ["true", "1", "yes"].includes((process.env.RENDER ?? "").toLowerCase());
if (AUTH_DISABLED && PRODUCTION) throw new Error("AUTH_DISABLED=1 is for local development only and cannot be used in production");

const providers = [];
if (process.env.AUTH_GOOGLE_ID) providers.push(Google);
if (process.env.AUTH_MICROSOFT_ENTRA_ID_ID) {
  providers.push(
    MicrosoftEntraID({
      clientId: process.env.AUTH_MICROSOFT_ENTRA_ID_ID,
      clientSecret: process.env.AUTH_MICROSOFT_ENTRA_ID_SECRET,
      // "common" accepts work/school and personal Microsoft accounts.
      issuer: process.env.AUTH_MICROSOFT_ENTRA_ID_ISSUER ?? "https://login.microsoftonline.com/common/v2.0",
    }),
  );
}
export const PROVIDERS = providers.map((p) => (typeof p === "function" ? p({}) : p)).map((p) => ({ id: p.id, name: p.name }));

const RECHECK_MS = 30_000;

declare module "next-auth" {
  interface Session {
    access: "pending" | "approved" | "denied";
    admin: boolean;
  }
}

export const { handlers, auth, signIn, signOut } = NextAuth({
  providers,
  trustHost: true,
  session: { strategy: "jwt", maxAge: 60 * 60 * 12 },
  pages: { signIn: "/welcome", error: "/welcome" },
  callbacks: {
    async signIn({ user, account, profile }) {
      if (!user.email) return false;
      // Only Google's email_verified is trusted for domain-based approval (see ml/codingict/users.py).
      const verified = account?.provider === "google" && profile?.email_verified === true;
      // Microsoft: the tenant that signed the token, sent only for its own members. A guest's token carries an
      // `idp` claim naming the guest's home directory, and its email is not one that tenant issued.
      const claims = (profile ?? {}) as { tid?: unknown; idp?: unknown };
      const msTenant = account?.provider === "microsoft-entra-id" && typeof claims.tid === "string" && claims.idp === undefined
        ? claims.tid : null;
      try {
        await recordLogin(user.email, user.name, account?.provider, verified, msTenant);
        return true; // pending people still get a session; the proxy keeps them on /pending
      } catch {
        return "/welcome?error=backend";
      }
    },
    async jwt({ token, user, account }) {
      const email = (user?.email ?? token.email) as string | undefined;
      const stale = !token.checkedAt || Date.now() - (token.checkedAt as number) > RECHECK_MS;
      if (email && (account || stale)) {
        // Re-read the decision so an approval (or a revocation) takes effect within seconds.
        const a = await accessOf(email).catch(() => null);
        token.access = a?.status ?? "pending";
        token.admin = a?.admin ?? false;
        token.checkedAt = Date.now();
      }
      return token;
    },
    async session({ session, token }) {
      session.access = (token.access as typeof session.access) ?? "pending";
      session.admin = !!token.admin;
      return session;
    },
  },
});
