"""Text cleaning and safe reading of uploaded files (PDF is only checked here; Gemini reads it)."""
from __future__ import annotations

import base64
import binascii
import functools
import html
import io
import re
import zipfile
import zlib

from errors import ApiError

MAX_FILE_BYTES = 8 * 1024 * 1024          # decoded upload
MAX_DOCX_XML = 6 * 1024 * 1024            # zip-bomb guard for word/document.xml
MAX_RESUME_CHARS = 40_000
MAX_JD_CHARS = 20_000

_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ud800-\udfff\ufeff\ufffe\uffff]")
_DELIMS = re.compile(r"<{3,}|>{3,}")


def clean(value, limit: int | None = None) -> str:
    """String without control characters (safe for JSON, XML and the prompt)."""
    if value is None:
        return ""
    s = value if isinstance(value, str) else str(value)
    s = _BAD.sub("", s).replace("\r\n", "\n").replace("\r", "\n")
    return s[:limit] if limit else s


def one_line(value, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", clean(value)).strip()[:limit]


def fence(text: str) -> str:
    """User text must not be able to close the <<< >>> data blocks in the prompt."""
    return _DELIMS.sub(" ", text or "")


_KEEP_SLASH = {"ci/cd", "a/b", "pl/sql", "ui/ux", "tcp/ip", "i/o", "o/s", "p&l", "r&d", "fp&a"}


def _norm_tokens(t) -> str:
    s = str(t or "").lower()
    # Protect .NET / ASP.NET so leading/embedded '.net' is never stripped to plain English 'net'
    s = re.sub(r"(?<![a-z0-9])\.net\b", " .net ", s)
    s = re.sub(r"\basp\.net\b", " asp.net ", s)
    # Protect known slash/ampersand technical compounds before general punctuation splitting
    protected = {}
    for idx, comp in enumerate(sorted(_KEEP_SLASH, key=len, reverse=True)):
        tok = f"__ slashcomp{idx} __".replace(" ", "")
        if comp in s:
            s = re.sub(rf"(?<![a-z0-9]){re.escape(comp)}(?![a-z0-9])", f" {tok} ", s)
            protected[tok] = comp
    # Strip punctuation except internal + and # (C++, C#) and protected .net / asp.net
    s = re.sub(r"[^a-z0-9#+._]+", " ", s)
    words = []
    for w in s.split():
        if w in protected:
            words.append(protected[w])
            continue
        if w in (".net", "asp.net"):
            words.append(w)
            continue
        w = w.strip(".")
        if "." in w:
            words.extend(p for p in w.split(".") if p)
        elif w:
            words.append(w)
    return " ".join(words).strip()


@functools.lru_cache(maxsize=8192)
def _norm_cached(s: str) -> str:
    return _norm_tokens(s)


def norm(t) -> str:
    if isinstance(t, str) and len(t) <= 512:
        return _norm_cached(t)
    return _norm_tokens(t)


def decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "ignore")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "ignore")


_PARA = re.compile(r"<w:p\b[^>]*?(?<!/)>(.*?)</w:p>", re.S)
_PPR = re.compile(r"<w:pPr\b.*?</w:pPr>", re.S)
_TOKEN = re.compile(r"<w:t(?:\s[^>]*)?(?<!/)>(.*?)</w:t>|<w:(tab|br|cr)\b[^>]*/>", re.S)


def docx_layout_flags(data: bytes) -> dict:
    """Inspects Word XML for layout constructs that scramble older ATS parsers (tables, multi-column sections, text boxes, headers/footers, images)."""
    empty = {"tables": False, "columns": False, "textBoxes": False, "headersFooters": False, "imagesGraphics": False, "formsOrAnnotations": False}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                return empty
            xml = z.read(info).decode("utf-8", "ignore")
            hf_text = []
            for name in z.namelist():
                if re.match(r"^word/(?:header|footer)\d*\.xml$", name, re.I):
                    hf_info = z.getinfo(name)
                    if hf_info.file_size <= 512 * 1024:
                        hf_xml = z.read(hf_info).decode("utf-8", "ignore")
                        hf_words = " ".join(t for t, _ in _TOKEN.findall(hf_xml) if t).strip()
                        if len(re.sub(r"\s+", "", hf_words)) >= 6:
                            hf_text.append(hf_words)
    except Exception:  # noqa: BLE001
        return empty
    has_tables = bool(re.search(r"<w:tbl\b", xml))
    cols_match = re.findall(r'<w:cols\b[^>]*w:num="(\d+)"', xml)
    has_columns = any(int(n) > 1 for n in cols_match if n.isdigit())
    has_textboxes = bool(re.search(r"<w:txbxContent\b|<v:textbox\b", xml))
    has_images = bool(re.search(r"<w:drawing\b|<v:imagedata\b|<w:pict\b", xml))
    return {
        "tables": has_tables,
        "columns": has_columns,
        "textBoxes": has_textboxes,
        "headersFooters": bool(hf_text),
        "imagesGraphics": has_images,
        "formsOrAnnotations": False,
    }


def _pdf_streams(sample: bytes, max_total: int = 2 * 1024 * 1024) -> list[bytes]:
    """Safely extracts uncompressed and Flate-compressed PDF content streams with strict memory caps."""
    out: list[bytes] = []
    total = 0
    for m in re.finditer(rb"(<<.{0,600}?>>)?\s*stream\r?\n(.*?)\r?\n?endstream", sample, re.S):
        if total >= max_total:
            break
        hdr, body = (m.group(1) or b""), m.group(2)
        if not body or len(body) > 512 * 1024:
            continue
        if b"/FlateDecode" in hdr or body[:1] == b"\x78":
            try:
                dec = zlib.decompress(body, bufsize=256 * 1024)
            except Exception:  # noqa: BLE001
                continue
        else:
            dec = body
        if len(dec) > 512 * 1024:
            dec = dec[:512 * 1024]
        out.append(dec)
        total += len(dec)
    return out


_PDF_TM_RE = re.compile(rb"[-+]?\d*\.?\d+\s+[-+]?\d*\.?\d+\s+[-+]?\d*\.?\d+\s+[-+]?\d*\.?\d+\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+Tm\b")
_PDF_TD_RE = re.compile(rb"([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+T[dD]\b")
_PDF_RECT_RE = re.compile(rb"[-+]?\d*\.?\d+\s+[-+]?\d*\.?\d+\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+re\b")
_PDF_LINE_RE = re.compile(rb"([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+m\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+l\b")


def pdf_layout_flags(data: bytes) -> dict:
    """Inspects raw PDF objects and decoded content streams for tables, multi-column text, text boxes, headers/footers, and images."""
    sample = bytes(data or b"")[:4 * 1024 * 1024]
    pages = len(re.findall(rb"/Type\s*/Page\b(?!s)", sample))
    has_tagged_tables = bool(re.search(rb"/S\s*/(?:Table|TR|TD)\b", sample))
    has_tagged_cols = bool(re.search(rb"/ColumnCount\s+[2-9]", sample))
    has_textboxes = bool(re.search(rb"/Subtype\s*/FreeText\b", sample)) or len(re.findall(rb"/Subtype\s*/Form\b", sample)) >= 4
    has_hf = bool(re.search(rb"/Subtype\s*/(?:Header|Footer)\b|/Artifact\b[^>\n]{0,100}/Pagination\b", sample))

    rect_cells = 0
    h_rules = 0
    v_rules = 0
    y_bands: dict[int, list[float]] = {}
    edge_band_hits = 0

    try:
        for st in _pdf_streams(sample):
            if b"BT" not in st and b"re" not in st and b" l" not in st and b" l\n" not in st:
                continue
            for rm in _PDF_RECT_RE.finditer(st):
                w, h_val = abs(float(rm.group(1))), abs(float(rm.group(2)))
                if 20.0 <= w <= 560.0 and 12.0 <= h_val <= 420.0 and not (w > 540.0 and h_val > 720.0):
                    rect_cells += 1
            for lm in _PDF_LINE_RE.finditer(st):
                x1, y1, x2, y2 = float(lm.group(1)), float(lm.group(2)), float(lm.group(3)), float(lm.group(4))
                if abs(y1 - y2) <= 1.5 and abs(x2 - x1) >= 40.0:
                    h_rules += 1
                elif abs(x1 - x2) <= 1.5 and abs(y2 - y1) >= 14.0:
                    v_rules += 1
            for tm in _PDF_TM_RE.finditer(st):
                x, y = float(tm.group(1)), float(tm.group(2))
                if 0.0 <= x <= 650.0 and 0.0 <= y <= 900.0:
                    y_bands.setdefault(round(y / 6.0) * 6, []).append(x)
                    if y > 765.0 or y < 42.0:
                        edge_band_hits += 1
            for bt_m in re.finditer(rb"\bBT\b(.*?)\bET\b", st, re.S):
                block = bt_m.group(1)
                cx = cy = 0.0
                for td_m in _PDF_TD_RE.finditer(block):
                    dx, dy = float(td_m.group(1)), float(td_m.group(2))
                    if 20.0 <= dx <= 650.0 and 20.0 <= dy <= 850.0 and (cx == 0.0 and cy == 0.0):
                        cx, cy = dx, dy
                    else:
                        cx += dx
                        cy += dy
                    if 0.0 <= cx <= 650.0 and 0.0 <= cy <= 900.0:
                        y_bands.setdefault(round(cy / 6.0) * 6, []).append(cx)
                        if cy > 765.0 or cy < 42.0:
                            edge_band_hits += 1
    except Exception:  # noqa: BLE001
        pass

    split_col_rows = sum(
        1 for xs in y_bands.values()
        if len(xs) >= 2 and min(xs) <= 230.0 and max(xs) >= 235.0 and (max(xs) - min(xs)) >= 140.0
    )
    has_tables = has_tagged_tables or rect_cells >= 6 or (v_rules >= 2 and h_rules >= 3)
    has_columns = has_tagged_cols or split_col_rows >= 10
    if pages >= 2 and edge_band_hits >= 2:
        has_hf = True

    return {
        "tables": has_tables,
        "columns": has_columns,
        "textBoxes": has_textboxes,
        "headersFooters": has_hf,
        "imagesGraphics": bool(re.search(rb"/Subtype\s*/Image\b", sample)),
        "formsOrAnnotations": bool(re.search(rb"/AcroForm\b", sample)),
        "pages": max(1, pages) if sample.startswith(b"%PDF") else 0,
    }


def _xml_paras(xml: str) -> list[str]:
    lines = []
    for para in _PARA.findall(xml):
        para = _PPR.sub("", para)
        out = []
        for text, ctrl in _TOKEN.findall(para):
            out.append(" " if ctrl == "tab" else "\n" if ctrl else html.unescape(text))
        for line in "".join(out).split("\n"):
            line = re.sub(r"\s+", " ", line).strip()
            if line:
                lines.append(line)
    return lines


def docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                raise ApiError(400, "This Word file is too large to read. Please save it as PDF and try again.")
            xml = z.read(info).decode("utf-8", "ignore")
            hdr_lines: list[str] = []
            for hname in sorted(n for n in z.namelist() if n.startswith("word/header") and n.endswith(".xml"))[:3]:
                hinfo = z.getinfo(hname)
                if hinfo.file_size <= 512 * 1024:
                    hdr_lines.extend(_xml_paras(z.read(hinfo).decode("utf-8", "ignore")))
    except ApiError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, KeyError, NotImplementedError, RuntimeError, EOFError, OSError, zlib.error):
        raise ApiError(400, "We could not read this Word file. Please save it as .docx or PDF and try again.")
    lines = _xml_paras(xml)
    if hdr_lines:
        existing = {ln.lower() for ln in lines}
        unique_hdr = [ln for ln in hdr_lines if ln.lower() not in existing]
        lines = unique_hdr + lines
    return clean("\n".join(lines))


def _decode_pdf_lit(raw: bytes) -> str:
    out = bytearray()
    i, n = 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # '\'
            nxt = raw[i + 1]
            esc = {110: 10, 114: 13, 116: 9, 98: 8, 102: 12, 40: 40, 41: 41, 92: 92}.get(nxt)
            if esc is not None:
                out.append(esc)
                i += 2
                continue
            if 48 <= nxt <= 55:
                oct_digits = bytes([nxt])
                j = i + 2
                while j < min(n, i + 4) and 48 <= raw[j] <= 55:
                    oct_digits += bytes([raw[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
                continue
            if nxt in (10, 13):
                i += 3 if (nxt == 13 and i + 2 < n and raw[i + 2] == 10) else 2
                continue
        out.append(ch)
        i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", "ignore")


def _extract_pdf_str_tokens(expr: bytes) -> list[str]:
    out = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch == 40:  # '('
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if expr[j] == 92:
                    j += 2
                    continue
                if expr[j] == 40:
                    depth += 1
                elif expr[j] == 41:
                    depth -= 1
                j += 1
            piece = _decode_pdf_lit(expr[i + 1:j - 1])
            if piece:
                out.append(piece)
            i = j
        elif ch == 60 and i + 1 < n and expr[i + 1] != 60:  # '<hex>'
            end = expr.find(b">", i + 1)
            if end > i + 1:
                hx = re.sub(rb"[^0-9A-Fa-f]", b"", expr[i + 1:end])
                if len(hx) % 2:
                    hx += b"0"
                try:
                    raw = bytes.fromhex(hx.decode("ascii"))
                    txt = raw.decode("utf-16-be") if raw.startswith(b"\xfe\xff") else raw.decode("latin-1", "ignore")
                    if txt:
                        out.append(txt)
                except ValueError:
                    pass
                i = end + 1
            else:
                i += 1
        else:
            i += 1
    return out


_PDF_TEXT_OP_RE = re.compile(
    rb"\[(?:[^\[\]]|\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)*\]\s*TJ\b"
    rb"|\((?:\\.|[^\\()])*\)\s*(?:Tj|'|\"|\b)"
    rb"|<[0-9A-Fa-f\s]+>\s*Tj\b"
    rb"|[-+]?\d*\.?\d+\s+[-+]?\d*\.?\d+\s+T[dD]\b"
    rb"|(?:[-+]?\d*\.?\d+\s+){5}[-+]?\d*\.?\d+\s+Tm\b"
    rb"|\bT\*\b"
)


def pdf_text(data: bytes) -> str:
    """Lightweight stdlib extractor for uncompressed/Flate text-based PDFs (used in local fallback and raw order check)."""
    sample = bytes(data or b"")[:4 * 1024 * 1024]
    lines: list[str] = []
    for st in _pdf_streams(sample):
        if b"BT" not in st:
            continue
        cur: list[str] = []
        last_y: float | None = None
        for bt in re.finditer(rb"\bBT\b(.*?)\bET\b", st, re.S):
            block = bt.group(1)
            for tok in _PDF_TEXT_OP_RE.finditer(block):
                raw = tok.group(0)
                if raw.endswith(b"Tm"):
                    nums = re.findall(rb"[-+]?\d*\.?\d+", raw)
                    y = float(nums[-1]) if nums else 0.0
                    if cur and (last_y is None or abs(y - last_y) > 2.5):
                        ln = re.sub(r"\s+", " ", "".join(cur)).strip()
                        if ln:
                            lines.append(ln)
                        cur = []
                    elif cur and cur[-1] and not cur[-1].endswith(" "):
                        cur.append(" ")
                    last_y = y
                elif raw.endswith((b"Td", b"TD")):
                    nums = re.findall(rb"[-+]?\d*\.?\d+", raw)
                    dy = float(nums[-1]) if nums else 0.0
                    if abs(dy) > 2.5 and cur:
                        ln = re.sub(r"\s+", " ", "".join(cur)).strip()
                        if ln:
                            lines.append(ln)
                        cur = []
                    elif cur and cur[-1] and not cur[-1].endswith(" "):
                        cur.append(" ")
                elif raw == b"T*":
                    if cur:
                        ln = re.sub(r"\s+", " ", "".join(cur)).strip()
                        if ln:
                            lines.append(ln)
                        cur = []
                else:
                    parts = _extract_pdf_str_tokens(raw)
                    if parts:
                        cur.extend(parts)
            if cur:
                ln = re.sub(r"\s+", " ", "".join(cur)).strip()
                if ln:
                    lines.append(ln)
                cur = []
    # Filter binary garbage while keeping readable lines
    good = [ln for ln in lines if sum(c.isprintable() and ord(c) < 0x10000 for c in ln) >= max(2, int(len(ln) * 0.85))]
    return clean("\n".join(good))[:MAX_RESUME_CHARS]


def read_upload(file_name: str, file_b64) -> tuple:
    """Returns (kind, value): ("pdf", base64 string) or ("text", resume text). Raises ApiError with a clear message."""
    name = one_line(file_name, 200).lower()
    if not isinstance(file_b64, str) or not file_b64:
        raise ApiError(400, "We could not read the uploaded file. Please choose it again.")
    if len(file_b64) > MAX_FILE_BYTES * 4 // 3 + 16:
        raise ApiError(413, "The file is larger than 8 MB. Please upload a smaller file.")
    try:
        data = base64.b64decode(file_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "We could not read the uploaded file. Please choose it again.")
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(413, "The file is larger than 8 MB. Please upload a smaller file.")
    if name.endswith(".pdf"):
        if not data.startswith(b"%PDF"):
            raise ApiError(400, "This file is not a valid PDF.")
        return "pdf", file_b64
    if name.endswith(".docx"):
        if not data.startswith(b"PK"):
            raise ApiError(400, "This file is not a valid Word (.docx) file.")
        text = docx_text(data)
    elif name.endswith(".txt"):
        text = clean(decode_text(data))
    else:
        raise ApiError(400, "Please upload a PDF, Word (.docx) or text (.txt) file.")
    text = text.strip()[:MAX_RESUME_CHARS]
    if len(text) < 80:
        raise ApiError(400, "We found almost no text in this file. Try a PDF, or paste your resume text.")
    return "text", text
