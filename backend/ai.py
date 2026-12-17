"""Gemini client: cheap models first, fallback on errors, IPv4-first connect, token + cost log (no resume text)."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from errors import AIError

PRICES = {"gemini-3.1-flash-lite": (0.25, 1.50), "gemini-2.5-flash-lite": (0.10, 0.40), "gemini-flash-lite-latest": (0.25, 1.50)}
_log_lock = threading.Lock()


def _connect_ipv4_first(address, timeout=None, source_address=None, *a, **kw):
    """Some home networks have broken IPv6, which makes every call hang. Try IPv4 first, 8 s per address."""
    host, port = address
    infos = sorted(socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM), key=lambda i: i[0] != socket.AF_INET)
    last = None
    for family, kind, proto, _, addr in infos:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(8)
            sock.connect(addr)
            sock.settimeout(None if timeout is socket._GLOBAL_DEFAULT_TIMEOUT else timeout)
            return sock
        except OSError as e:
            last = e
            sock.close()
    raise last or OSError(f"could not connect to {host}")


class _Conn(http.client.HTTPSConnection):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._create_connection = _connect_ipv4_first


class _Handler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Conn, req, context=getattr(self, "_context", None))


_OPENER = urllib.request.build_opener(_Handler)


class Usage:
    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()

    def add(self, model: str, purpose: str, raw: dict) -> None:
        m = raw.get("usageMetadata") or {}
        with self._lock:
            self.calls.append({"purpose": purpose, "model": model, "in": int(m.get("promptTokenCount") or 0),
                               "out": int(m.get("candidatesTokenCount") or 0) + int(m.get("thoughtsTokenCount") or 0)})

    def cost(self, usd_inr: float) -> dict:
        with self._lock:
            calls = list(self.calls)
        usd = sum(c["in"] / 1e6 * PRICES.get(c["model"], (0.25, 1.5))[0] + c["out"] / 1e6 * PRICES.get(c["model"], (0.25, 1.5))[1]
                  for c in calls)
        return {"calls": len(calls), "in": sum(c["in"] for c in calls), "out": sum(c["out"] for c in calls),
                "usd": round(usd, 5), "inr": round(usd * usd_inr, 2)}

    def write(self, log_dir: Path, status: str, usd_inr: float) -> dict:
        c = self.cost(usd_inr)
        if not c["calls"]:
            return c
        try:
            with _log_lock:
                log_dir.mkdir(parents=True, exist_ok=True)
                with open(log_dir / "usage.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "status": status, **c}) + "\n")
        except OSError:
            pass
        return c


class Gemini:
    def __init__(self, settings):
        self.s = settings

    def _post(self, model: str, payload: dict, timeout: float) -> dict:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent"
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.s.api_key})
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    @staticmethod
    def _text(raw: dict) -> str:
        cand = (raw.get("candidates") or [{}])[0]
        return "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))

    def generate(self, purpose: str, parts: list, config: dict, usage: Usage, deadline: float, *, system: str = "",
                 tools=None, want_json: bool = False, timeout_cap: float = 150):
        """Returns (model, text_or_dict, raw). Tries every fallback model, with and without thinking. Raises AIError."""
        if not self.s.api_key:
            raise AIError("GEMINI_API_KEY is missing")
        levels = (None,) if self.s.thinking in ("off", "none", "") or tools else (self.s.thinking, None)
        last, code = "no attempt", 0
        for model in self.s.fallback_models:
            for level in levels:
                remaining = deadline - time.time()
                if remaining < 10:
                    raise AIError(f"time limit reached ({last})", code)
                cfg = dict(config)
                if level:
                    cfg["thinkingConfig"] = {"thinkingLevel": level}
                payload = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
                if system:
                    payload["systemInstruction"] = {"parts": [{"text": system}]}
                if tools:
                    payload["tools"] = tools
                try:
                    raw = self._post(model, payload, min(timeout_cap, remaining))
                except urllib.error.HTTPError as e:
                    body = e.read().decode("utf-8", "ignore")[:300]
                    last, code = f"{purpose} {model} HTTP {e.code}: {body}", e.code
                    if e.code == 400 and level and "think" in body.lower():
                        continue
                    if e.code in (404, 408, 429, 500, 502, 503, 504):
                        break
                    raise AIError(last, e.code)
                except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as e:
                    last, code = f"{purpose} {model} network: {e}", 0
                    break
                usage.add(model, purpose, raw)
                finish = str((raw.get("candidates") or [{}])[0].get("finishReason") or "")
                text = self._text(raw)
                if not text.strip() or finish not in ("", "STOP"):
                    last = f"{purpose} {model} finish={finish or 'EMPTY'}"
                    if level:
                        continue
                    break
                if not want_json:
                    return model, text, raw
                try:
                    data = json.loads(text)
                    if isinstance(data, dict):
                        return model, data, raw
                    last = f"{purpose} {model} answer is not an object"
                except ValueError as e:
                    last = f"{purpose} {model} bad JSON: {e}"
                if level:
                    continue
                break
        raise AIError(last, code)
