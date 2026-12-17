// JSON API client. The login lives in an HttpOnly cookie, so JavaScript never touches the token.
export class ApiError extends Error {
  constructor(status, message, code = '') { super(message); this.status = status; this.code = code; }
}

let onLoggedOut = () => {};
export const setLoggedOutHandler = fn => { onLoggedOut = fn; };

// keepalive: the request may finish after the page is gone (used when saving edits on pagehide).
export async function api(method, path, body, { raw = false, quietAuth = false, keepalive = false } = {}) {
  const opts = { method, headers: {}, credentials: 'same-origin', keepalive };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(path, opts); } catch { throw new ApiError(0, 'Cannot reach the server. Check your connection and try again.'); }
  if (raw && res.ok) return res;
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    if (res.status === 401 && !quietAuth) onLoggedOut();
    throw new ApiError(res.status, data.error || 'Something went wrong. Please try again.', data.code || '');
  }
  return data;
}

export const get = (p, o) => api('GET', p, undefined, o);
export const post = (p, b = {}, o) => api('POST', p, b, o);
export const put = (p, b = {}, o) => api('PUT', p, b, o);
export const del = (p, o) => api('DELETE', p, {}, o);
