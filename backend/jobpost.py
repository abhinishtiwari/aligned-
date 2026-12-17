"""Reads a job post from a public web page. Only public internet addresses are allowed, so a link cannot make the
server read its own network or the AWS metadata service (SSRF). Every redirect is checked again. Pages behind a login,
CAPTCHA or paywall are not bypassed: the user is asked to paste the text instead."""
from __future__ import annotations

import html.parser
import http.client
import ipaddress
import socket
import ssl
import urllib.parse

from errors import ApiError
import re

from textutil import MAX_JD_CHARS as MAX_CHARS, clean as _clean


def clean(text: str) -> str:
    """Plain text with single spaces and at most one empty line in a row."""
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in _clean(text or "").replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 10
PASTE = "Please copy the job description from the page and paste it instead."


def _public_ip(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ApiError(400, "We could not find this website. Check the link.")
    ips = sorted({i[4][0] for i in infos}, key=lambda ip: ":" in ip)    # IPv4 first
    for ip in ips:
        if not ipaddress.ip_address(ip.split("%")[0]).is_global:
            raise ApiError(400, "This link points to a private address. Only public job pages can be read.")
    return ips[0]


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to the checked IP (so DNS cannot change in between), with the real name for the certificate."""
    def __init__(self, host, ip, port):
        super().__init__(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), TIMEOUT)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHttp(http.client.HTTPConnection):
    def __init__(self, host, ip, port):
        super().__init__(host, port, timeout=TIMEOUT)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), TIMEOUT)


class _Text(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "button", "select", "template", "iframe"}
    BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "ul", "ol", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.title = [], 0, ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag == "li" and not self.skip:
            self.out.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def fetch(url: str) -> dict:
    url = (url or "").strip()
    for _ in range(4):                                   # the first request plus at most 3 redirects
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
            raise ApiError(400, "Please enter a full web link that starts with https://")
        port = u.port or (443 if u.scheme == "https" else 80)
        if port not in (80, 443):
            raise ApiError(400, "Only normal web links can be read.")
        ip = _public_ip(u.hostname, port)
        conn = (_Pinned if u.scheme == "https" else _PinnedHttp)(u.hostname, ip, port)
        try:
            conn.request("GET", (u.path or "/") + (f"?{u.query}" if u.query else ""), headers={
                "User-Agent": "Aligned-CVStudio/1.0 (reads a job post the user asked for)", "Accept": "text/html,text/plain",
                "Accept-Encoding": "identity", "Connection": "close"})
            r = conn.getresponse()
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                url = urllib.parse.urljoin(url, r.getheader("Location"))
                continue
            if r.status in (401, 402, 403, 407, 429, 451):
                raise ApiError(400, f"This page needs a login or blocks automatic reading. {PASTE}")
            if r.status != 200:
                raise ApiError(400, f"The page answered with an error ({r.status}). {PASTE}")
            ctype = (r.getheader("Content-Type") or "").lower()
            if not (ctype.startswith("text/html") or ctype.startswith("text/plain") or ctype.startswith("application/xhtml")):
                raise ApiError(400, f"This link is not a web page. {PASTE}")
            body = r.read(MAX_BYTES + 1)
        except ApiError:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError):
            raise ApiError(400, f"We could not open this page. {PASTE}")
        finally:
            conn.close()
        if len(body) > MAX_BYTES:
            raise ApiError(400, f"This page is too large. {PASTE}")
        charset = "utf-8"
        if "charset=" in ctype:
            charset = ctype.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        try:
            page = body.decode(charset, "replace")
        except LookupError:
            page = body.decode("utf-8", "replace")
        if ctype.startswith("text/plain"):
            text, title = page, ""
        else:
            p = _Text()
            p.feed(page)
            text, title = "".join(p.out), clean(p.title)
        text = clean(text)
        low = text.lower()
        if len(text) < 300 or any(w in low[:600] for w in ("captcha", "verify you are human", "enable javascript", "sign in to continue")):
            raise ApiError(400, f"We could not read a job description on this page (it may need a login or JavaScript). {PASTE}")
        return {"text": text[:MAX_CHARS], "title": title[:200], "url": url}
    raise ApiError(400, f"This link redirects too many times. {PASTE}")
