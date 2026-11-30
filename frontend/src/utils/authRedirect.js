/**
 * Where to go after signing in.
 *
 * The page an officer was sent away from is carried to the sign-in page as
 * ?next=<path>. It is followed only when it is a path inside this
 * application: anything that could lead to another site (an absolute or
 * protocol-relative URL, backslashes, control characters) or back to the
 * sign-in page itself is replaced by the default.
 */

export const DEFAULT_AFTER_SIGN_IN = "/";
export const LOGIN_PATH = "/login";

// A placeholder origin to resolve a relative path against: never contacted.
const BASE = "http://casesync.invalid";
const MAX_LENGTH = 2048;

/**
 * The path to open after signing in, from an untrusted ?next= value.
 * @param {unknown} raw
 * @returns {string} A same-application path (pathname, search and hash)
 */
export function safeNextPath(raw) {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > MAX_LENGTH) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  // Only a path: no scheme, no "//host", no "/\host" (which browsers treat
  // like "//host"), no control or whitespace characters that browsers strip.
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f\s]/.test(raw)) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  let url;
  try {
    url = new URL(raw, BASE);
  } catch {
    return DEFAULT_AFTER_SIGN_IN;
  }
  if (url.origin !== BASE) return DEFAULT_AFTER_SIGN_IN;
  if (url.pathname === LOGIN_PATH || url.pathname.startsWith(`${LOGIN_PATH}/`)) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  return `${url.pathname}${url.search}${url.hash}`;
}

/**
 * The sign-in page, remembering ``location`` (a router location) as the
 * page to return to.
 */
export function loginPathFor(location) {
  const here = `${location?.pathname ?? ""}${location?.search ?? ""}${location?.hash ?? ""}`;
  const next = safeNextPath(here);
  return next === DEFAULT_AFTER_SIGN_IN
    ? LOGIN_PATH
    : `${LOGIN_PATH}?next=${encodeURIComponent(next)}`;
}
