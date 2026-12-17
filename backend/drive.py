"""Resume from a Google Drive share link. The file must be shared as "Anyone with the link".
Only Google Drive / Docs addresses are fetched (checked again on every redirect), so a link cannot make the server read
anything else. Google Docs are exported as DOCX. The file is read like an upload and never stored."""
from __future__ import annotations

import base64
import html as html_lib
import re
import urllib.error
import urllib.parse
import urllib.request

from errors import ApiError

MAX_BYTES = 8 * 1024 * 1024
TIMEOUT = 15
ALLOWED = ("drive.google.com", "docs.google.com", "drive.usercontent.google.com")
NOT_SHARED = ("We could not download this file. In Google Drive, choose Share → General access → "
              "\"Anyone with the link\", then paste the link again.")


def _allowed(host: str) -> bool:
    host = (host or "").lower()
    return host in ALLOWED or host.endswith(".googleusercontent.com")


def _safe_google_url(url: str) -> urllib.parse.SplitResult:
    u = urllib.parse.urlsplit((url or "").strip())
    if u.scheme != "https" or u.username or u.password or (u.port not in (None, 443)):
        raise ApiError(400, NOT_SHARED)
    if not _allowed(u.hostname or ""):
        raise ApiError(400, NOT_SHARED)
    return u


def file_link(url: str) -> tuple:
    """(download URL, file name) for a Drive file link or a Google Docs document link."""
    raw = (url or "").strip()
    u = urllib.parse.urlsplit(raw)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or (u.port not in (None, 443)) or host not in ALLOWED:
        raise ApiError(400, "Please paste a Google Drive link (it starts with https://drive.google.com or https://docs.google.com).")
    m = re.search(r"/document/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", u.path)
    if m and host == "docs.google.com":
        return f"https://docs.google.com/document/d/{m.group(1)}/export?format=docx", "resume.docx"
    m = re.search(r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]{10,})", u.path)
    fid = m.group(1) if m else (urllib.parse.parse_qs(u.query).get("id") or [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}", fid or ""):
        raise ApiError(400, "This does not look like a link to one Google Drive file. Open the file in Drive and copy its share link.")
    return f"https://drive.google.com/uc?export=download&id={fid}", ""


def _confirm_url(html_bytes: bytes, fid_url: str) -> str:
    """If Google Drive returned a virus-scan/download confirmation HTML page, build its confirm URL cleanly."""
    text = html_bytes[:65536].decode("utf-8", "ignore")
    if re.search(r"ServiceLogin|accounts\.google\.com|You need access|Request access|Sign in", text, re.I):
        return ""
    form_m = re.search(r'<form[^>]+action="([^"]+)"[^>]*>(.*?)</form>', text, re.I | re.S)
    if form_m:
        action = html_lib.unescape(form_m.group(1)).strip()
        full = urllib.parse.urljoin(fid_url, action)
        try:
            _safe_google_url(full)
        except ApiError:
            full = ""
        if full:
            params = {
                html_lib.unescape(k): html_lib.unescape(v)
                for k, v in re.findall(r'<input[^>]+type=["\']?hidden["\']?[^>]+name=["\']([^"\']+)["\'][^>]+value=["\']([^"\']*)["\']', form_m.group(2), re.I)
            }
            if params:
                sep = "&" if "?" in full else "?"
                return f"{full}{sep}{urllib.parse.urlencode(params)}"
    link_m = re.search(r'href="([^"]*confirm=[^"]+)"', text, re.I)
    if link_m:
        full = urllib.parse.urljoin(fid_url, html_lib.unescape(link_m.group(1)))
        try:
            _safe_google_url(full)
            return full
        except ApiError:
            return ""
    return ""


class _OnlyGoogle(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _safe_google_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_OnlyGoogle)


def _download(url: str) -> tuple[bytes, str]:
    with _OPENER.open(urllib.request.Request(url, headers={"User-Agent": "Aligned/1.0"}), timeout=TIMEOUT) as r:
        return r.read(MAX_BYTES + 1), (r.headers.get("Content-Disposition") or "")


def fetch(url: str) -> tuple:
    """(file name, base64 data) ready for pipeline.validate_upload."""
    link, name = file_link(url)
    try:
        raw, disp = _download(link)
        if raw.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
            confirm = _confirm_url(raw, link)
            if confirm:
                raw, disp2 = _download(confirm)
                disp = disp2 or disp
    except ApiError:
        raise
    except urllib.error.HTTPError as e:
        raise ApiError(400, NOT_SHARED if e.code in (401, 403, 404) else "Google Drive did not send the file. Please try again.")
    except (urllib.error.URLError, OSError, ValueError):
        raise ApiError(400, "We could not reach Google Drive. Please try again, or upload the file.")
    if len(raw) > MAX_BYTES:
        raise ApiError(400, "This file is larger than 8 MB.")
    if raw.startswith(b"%PDF-"):
        ext = "pdf"
    elif raw.startswith(b"PK"):
        ext = "docx"
    elif raw.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        raise ApiError(400, NOT_SHARED)          # Google sent a sign-in or "request access" page
    else:
        ext = "txt"
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disp)
    given = urllib.parse.unquote(m.group(1)).strip() if m else name
    base = re.sub(r"[^\w .()-]+", "", given.rsplit(".", 1)[0] if "." in given else given).strip()[:80] or "resume"
    return f"{base}.{ext}", base64.b64encode(raw).decode("ascii")
