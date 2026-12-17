import { redirect } from "next/navigation";

export default async function SignIn({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const sp = new URLSearchParams(await searchParams);
  redirect(`/welcome${sp.size ? `?${sp}` : ""}`);
}
