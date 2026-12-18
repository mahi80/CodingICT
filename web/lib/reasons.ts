// A reason that lists many codes ("Borderline confidence for: A04.72, B00.9, B02.9 ...") is cut to the first few so a
// panel stays readable. Only a list of codes is cut: a sentence with commas in it is left as it was written.
const CODE = /^[A-Z][0-9][0-9A-Z]{0,2}(\.[0-9A-Z]{1,4})?$/;

export function shortReason(r: string, keep = 8): string {
  const m = r.match(/^([^:]+:\s*)(.+)$/);
  if (!m) return r;
  const items = m[2].split(/,\s*/);
  if (items.length <= keep || !items.every((x) => CODE.test(x.trim()))) return r;
  return `${m[1]}${items.slice(0, keep).join(", ")} and ${items.length - keep} more`;
}
