"""Resume from a Google Drive share link. The file must be shared as "Anyone with the link".
Only Google Drive / Docs addresses are fetched (checked again on every redirect), so a link cannot make the server read
anything else. Google Docs are exported as DOCX. The file is read like an upload and never stored."""
from __future__ import annotations

import base64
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


def file_link(url: str) -> tuple:
    """(download URL, file name) for a Drive file link or a Google Docs document link."""
    u = urllib.parse.urlsplit((url or "").strip())
    if u.scheme != "https" or u.hostname not in ("drive.google.com", "docs.google.com"):
        raise ApiError(400, "Please paste a Google Drive link (it starts with https://drive.google.com or https://docs.google.com).")
    m = re.search(r"/document/d/([A-Za-z0-9_-]{10,})", u.path)
    if m and u.hostname == "docs.google.com":
        return f"https://docs.google.com/document/d/{m.group(1)}/export?format=docx", "resume.docx"
    m = re.search(r"/file/d/([A-Za-z0-9_-]{10,})", u.path)
    fid = m.group(1) if m else (urllib.parse.parse_qs(u.query).get("id") or [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,}", fid or ""):
        raise ApiError(400, "This does not look like a link to one Google Drive file. Open the file in Drive and copy its share link.")
    return f"https://drive.google.com/uc?export=download&id={fid}", ""


class _OnlyGoogle(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https" or not _allowed(urllib.parse.urlsplit(newurl).hostname):
            raise ApiError(400, NOT_SHARED)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_OnlyGoogle)


def fetch(url: str) -> tuple:
    """(file name, base64 data) ready for pipeline.validate_upload."""
    link, name = file_link(url)
    try:
        with _OPENER.open(urllib.request.Request(link, headers={"User-Agent": "Aligned/1.0"}), timeout=TIMEOUT) as r:
            raw = r.read(MAX_BYTES + 1)
            disp = r.headers.get("Content-Disposition") or ""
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
