// HTTP Basic auth check for the single user. Any username, password = DASHBOARD_PASSWORD.

function safeEqual(a: string, b: string): boolean {
  // constant-time comparison (length is not secret here)
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export function isAuthorized(header: string | null, password: string | undefined): boolean {
  if (!password) return false; // no password configured -> locked
  if (!header?.startsWith("Basic ")) return false;
  let decoded: string;
  try {
    decoded = atob(header.slice(6).trim());
  } catch {
    return false;
  }
  const colon = decoded.indexOf(":");
  if (colon < 0) return false;
  return safeEqual(decoded.slice(colon + 1), password);
}
