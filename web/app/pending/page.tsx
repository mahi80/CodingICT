import { auth, signOut } from "@/auth";

export const dynamic = "force-dynamic";

export default async function Pending() {
  const session = await auth();
  const denied = session?.access === "denied";
  return (
    <div className="gate">
      <h1>{denied ? "Access not granted" : "Waiting for approval"}</h1>
      <p className="muted">
        Signed in as <b>{session?.user?.email}</b>.{" "}
        {denied
          ? "An administrator declined this request."
          : "An administrator has been asked to approve your access. This page opens the tool as soon as you are approved; reload in a moment."}
      </p>
      <form
        action={async () => {
          "use server";
          await signOut({ redirectTo: "/welcome" });
        }}
      >
        <button className="btn" type="submit">Sign out</button>
      </form>
    </div>
  );
}
