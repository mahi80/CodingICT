// A reason that lists many codes ("Borderline confidence for: A, B, C ...") is cut to the first few so a panel stays readable.
export function shortReason(r: string, keep = 8): string {
  const m = r.match(/^([^:]+:\s*)(.+)$/);
  if (!m) return r;
  const items = m[2].split(/,\s*/);
  return items.length > keep ? `${m[1]}${items.slice(0, keep).join(", ")} and ${items.length - keep} more` : r;
}
