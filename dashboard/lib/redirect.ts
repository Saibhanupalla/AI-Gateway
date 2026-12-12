/**
 * Where to go after sign-in. Only same-origin paths are allowed: browsers treat `/\host` like `//host`,
 * so a prefix check is not enough; resolve the value and compare origins instead.
 */
export function safeNext(next: string | null | undefined, origin: string, fallback = "/overview"): string {
  if (!next || !next.startsWith("/") || /[\\\u0000-\u001f\u007f]/.test(next)) return fallback;
  try {
    const url = new URL(next, origin);
    if (url.origin !== origin) return fallback;
    return url.pathname + url.search + url.hash;
  } catch {
    return fallback;
  }
}
