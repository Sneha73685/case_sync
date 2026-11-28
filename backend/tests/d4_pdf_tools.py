"""
Independent PDF checks for the D4 layout hooks (services/pdf_layout_compat.py).

Nothing here uses ReportLab or the hooks. The checks read the generated PDF
bytes (pypdf only for object access and stream decompression) and compare
them with a fresh HarfBuzz shaping of the source text:

* ``interpret``: a minimal content-stream interpreter (own tokenizer;
  operators Tm Td TD T* TL Tf Ts Tc Tw Tz Tj TJ ' " cm q Q BT ET) that yields
  every drawn glyph with its painted origin, baseline and pen advance.
* ``MuktaGlyphs``: identifies each drawn glyph by matching the outline and
  advance of the embedded subset glyph against the original Mukta glyphs.
* ``parse_tounicode`` / ``check_tounicode``: structure of each ToUnicode CMap
  (UTF-16BE, block limits, PUA, duplicates, multi-codepoint entries).
* ``expected_tokens`` + ``check_glyphs``: every source token shaped afresh
  with HarfBuzz and compared with what was drawn: glyph identity, pen
  advances and offsets (0.02 pt), baselines, where words break across lines
  and pages (HarfBuzz cluster boundaries and the Unicode mark/virama/ZWJ
  rule), continuations starting at the margin, and the ToUnicode text of
  each cluster.
* extraction and pixel-comparison helpers used by the tests and by the
  standalone validation script (tests/d4_validation.py).
"""

from __future__ import annotations

import hashlib
import html
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BACKEND_DIR = Path(__file__).resolve().parents[1]
FONT_DIR = BACKEND_DIR / "services" / "fonts"
FONT_FILES = {"regular": FONT_DIR / "Mukta-Regular.ttf", "bold": FONT_DIR / "Mukta-Bold.ttf"}
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "d4c_test_inputs.json"

CASESYNC_FEATURES = {"kern": True, "liga": True, "dlig": False}
TOLERANCE_PT = 0.02
# Text frames start at the 1 cm page margin plus ReportLab's 6 pt frame padding
LINE_START_X = 28.34646 + 6.0
# Style name -> (face, size) of the CaseSync paragraph styles
STYLE_FONTS = {
    "FIRTitle": ("bold", 16.0),
    "SectionHeader": ("bold", 12.0),
    "FIRBody": ("regular", 10.5),
    "Footer": ("regular", 8.0),
}
HEADER_FOOTER_PATTERNS = (
    r"CaseSync\s*-\s*AI-Powered\s*FIR\s*Generation\s*System",
    r"CONFIDENTIAL\s*-\s*For\s*Official\s*Use\s*Only",
    r"Page\s*\d+",
)
ZWJ, ZWNJ = "‍", "‌"


def is_pua(ch: str) -> bool:
    cp = ord(ch)
    return 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD or 0x100000 <= cp <= 0x10FFFD


def break_allowed(prev_char: str, next_char: str) -> bool:
    """No break before a combining mark or ZWJ/ZWNJ, none after a virama or ZWJ."""
    if unicodedata.category(next_char) in ("Mn", "Mc", "Me") or next_char in (ZWJ, ZWNJ):
        return False
    if unicodedata.combining(prev_char) == 9 or prev_char == ZWJ:
        return False
    return True


# ---------------------------------------------------------------- content streams

_DELIMS = b"()<>[]{}/%"
_WS = b" \t\r\n\x0c\x00"


def _tokens(data: bytes):
    """Tokens of a PDF content stream: numbers, names, strings, arrays, operators."""
    i, n = 0, len(data)
    while i < n:
        c = data[i:i + 1]
        if c in (b" ", b"\t", b"\r", b"\n", b"\x0c", b"\x00"):
            i += 1
        elif c == b"%":
            while i < n and data[i:i + 1] not in (b"\r", b"\n"):
                i += 1
        elif c == b"(":
            depth, i, out = 1, i + 1, bytearray()
            while depth:
                ch = data[i:i + 1]
                if ch == b"\\":
                    nxt = data[i + 1:i + 2]
                    esc = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                           b"(": b"(", b")": b")", b"\\": b"\\"}
                    if nxt in esc:
                        out += esc[nxt]
                        i += 2
                    elif nxt in (b"\r", b"\n"):
                        i += 2
                        if nxt == b"\r" and data[i:i + 1] == b"\n":
                            i += 1
                    elif nxt.isdigit():
                        j = i + 1
                        while j < i + 4 and data[j:j + 1].isdigit():
                            j += 1
                        out.append(int(data[i + 1:j], 8) & 0xFF)
                        i = j
                    else:
                        i += 1
                    continue
                if ch == b"(":
                    depth += 1
                elif ch == b")":
                    depth -= 1
                    if not depth:
                        i += 1
                        break
                out += ch
                i += 1
            yield ("str", bytes(out))
        elif c == b"<":
            j = data.index(b">", i)
            hexs = re.sub(rb"\s", b"", data[i + 1:j])
            if len(hexs) % 2:
                hexs += b"0"
            yield ("str", bytes.fromhex(hexs.decode()))
            i = j + 1
        elif c in (b"[", b"]"):
            yield (c.decode(), None)
            i += 1
        elif c == b"/":
            j = i + 1
            while j < n and data[j:j + 1] not in _WS and data[j:j + 1] not in _DELIMS:
                j += 1
            yield ("name", data[i:j].decode("latin1"))
            i = j
        else:
            j = i
            while j < n and data[j:j + 1] not in _WS and data[j:j + 1] not in _DELIMS:
                j += 1
            word = data[i:j].decode("latin1")
            i = j
            try:
                yield ("num", float(word))
            except ValueError:
                yield ("op", word)


def operations(data: bytes):
    """(operator, operands) pairs; arrays become Python lists."""
    stack: list = []
    arrays: List[list] = []
    for kind, value in _tokens(data):
        if kind == "[":
            arrays.append([])
        elif kind == "]":
            arr = arrays.pop()
            (arrays[-1] if arrays else stack).append(arr)
        elif kind == "op":
            if arrays:
                raise ValueError("operator inside array")
            yield value, stack
            stack = []
        else:
            (arrays[-1] if arrays else stack).append(value)


def _mul(m1, m2):
    a, b, c, d, e, f = m1
    A, B, C, D, E, F = m2
    return (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D,
            e * A + f * C + E, e * B + f * D + F)


@dataclass
class DrawnGlyph:
    page: int
    font: str            # resource name, e.g. /F3+0
    code: int
    x: float             # painted origin (pen + x offset), user space
    y: float             # painted origin including rise
    baseline: float      # origin without rise
    pen_advance: float = 0.0   # filled in: distance to the next pen position
    size: float = 0.0


@dataclass
class PdfFont:
    name: str
    base_font: str
    subtype: str
    first_char: int = 0
    widths: List[float] = field(default_factory=list)
    tounicode: Optional[bytes] = None
    fontfile: Optional[bytes] = None


def read_pdf(data: bytes):
    """(reader, pages) where pages = [(content bytes, {resource name: PdfFont})]."""
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(data), strict=True)
    pages = []
    for page in reader.pages:
        fonts = {}
        resources = page.get("/Resources") or {}
        for name, ref in (resources.get("/Font") or {}).items():
            fd = ref.get_object()
            f = PdfFont(name=name, base_font=str(fd.get("/BaseFont")), subtype=str(fd.get("/Subtype")))
            if f.subtype == "/TrueType":
                f.first_char = int(fd.get("/FirstChar", 0))
                f.widths = [float(w) for w in fd["/Widths"]]
                tu = fd.get("/ToUnicode")
                f.tounicode = tu.get_object().get_data() if tu is not None else None
                desc = fd["/FontDescriptor"].get_object()
                f.fontfile = desc["/FontFile2"].get_object().get_data()
            fonts[name] = f
        contents = page.get_contents()
        pages.append((contents.get_data() if contents is not None else b"", fonts))
    return reader, pages


def interpret(pages) -> Tuple[List[DrawnGlyph], Dict[str, int]]:
    """
    Every glyph drawn with a TrueType (Mukta subset) font, in drawing order.
    Also counts marked-content operators (BDC/BMC/EMC) for the ActualText check.
    """
    glyphs: List[DrawnGlyph] = []
    counts = {"BDC": 0, "BMC": 0, "EMC": 0, "unknown_ops": 0}
    for page_no, (data, fonts) in enumerate(pages, start=1):
        ctm = (1, 0, 0, 1, 0, 0)
        gstack = []
        tm = tlm = (1, 0, 0, 1, 0, 0)
        font = None
        size = tc = tw = rise = 0.0
        th, tl = 1.0, 0.0
        last: Optional[DrawnGlyph] = None
        last_pen = None

        def show(s: bytes):
            nonlocal tm, last, last_pen
            for code in s:
                trm0 = _mul((size * th, 0, 0, size, 0, 0), _mul(tm, ctm))
                trm = _mul((size * th, 0, 0, size, 0, rise), _mul(tm, ctm))
                w0 = 0.0
                if font is not None and font.subtype == "/TrueType":
                    k = code - font.first_char
                    w0 = font.widths[k] / 1000.0 if 0 <= k < len(font.widths) else 0.0
                    g = DrawnGlyph(page_no, font.name, code, trm[4], trm[5], trm0[5], size=size)
                    if last is not None and last.page == page_no:
                        last.pen_advance = trm0[4] - last_pen
                    glyphs.append(g)
                    last, last_pen = g, trm0[4]
                tx = (w0 * size + tc + (tw if code == 32 else 0.0)) * th
                tm = _mul((1, 0, 0, 1, tx, 0), tm)

        def adjust(n: float):
            nonlocal tm
            tm = _mul((1, 0, 0, 1, -n / 1000.0 * size * th, 0), tm)

        for op, args in operations(data):
            if op == "q":
                gstack.append(ctm)
            elif op == "Q":
                ctm = gstack.pop()
            elif op == "cm":
                ctm = _mul(tuple(args), ctm)
            elif op == "BT":
                tm = tlm = (1, 0, 0, 1, 0, 0)
            elif op == "ET":
                pass
            elif op == "Tf":
                font = fonts.get(args[0])
                size = args[1]
            elif op == "Tc":
                tc = args[0]
            elif op == "Tw":
                tw = args[0]
            elif op == "Tz":
                th = args[0] / 100.0
            elif op == "TL":
                tl = args[0]
            elif op == "Ts":
                rise = args[0]
            elif op == "Tm":
                tm = tlm = tuple(args)
            elif op in ("Td", "TD"):
                if op == "TD":
                    tl = -args[1]
                tlm = _mul((1, 0, 0, 1, args[0], args[1]), tlm)
                tm = tlm
            elif op == "T*":
                tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
                tm = tlm
            elif op == "Tj":
                show(args[0])
            elif op == "TJ":
                for item in args[0]:
                    if isinstance(item, bytes):
                        show(item)
                    else:
                        adjust(item)
            elif op == "'":
                tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
                tm = tlm
                show(args[0])
            elif op == '"':
                tw, tc = args[0], args[1]
                tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
                tm = tlm
                show(args[2])
            elif op in counts:
                counts[op] += 1
            elif op in ("rg", "RG", "g", "G", "k", "K", "re", "f", "S", "m", "l", "w", "n",
                        "W", "Do", "gs", "J", "j", "d", "h", "B", "b", "s", "F", "f*", "cs", "CS",
                        "sc", "scn", "SC", "SCN", "M", "ri", "i", "c", "v", "y", "Tr", "BX", "EX"):
                pass
            else:
                counts["unknown_ops"] += 1
    return glyphs, counts


# ---------------------------------------------------------------- glyph identity

def _outline_signature(glyphset, hmtx, name) -> str:
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    pen = DecomposingRecordingPen(glyphset)
    glyphset[name].draw(pen)
    return hashlib.sha256(repr((pen.value, hmtx[name][0])).encode()).hexdigest()[:20]


class MuktaGlyphs:
    """Outline+advance signatures of the original Mukta fonts."""

    def __init__(self):
        from fontTools.ttLib import TTFont
        import uharfbuzz as hb
        self.fonts = {}
        for face, path in FONT_FILES.items():
            tt = TTFont(str(path))
            gs = tt.getGlyphSet()
            order = tt.getGlyphOrder()
            sig_by_gid = [_outline_signature(gs, tt["hmtx"], n) for n in order]
            names_by_sig: Dict[str, set] = {}
            for n, s in zip(order, sig_by_gid):
                names_by_sig.setdefault(s, set()).add(n)
            hb_face = hb.Face(hb.Blob.from_file_path(str(path)))
            self.fonts[face] = {
                "order": order, "sig": sig_by_gid, "names_by_sig": names_by_sig,
                "hb_font": hb.Font(hb_face), "upem": tt["head"].unitsPerEm,
                "space": sig_by_gid[order.index("space")],
                "dotted": {sig_by_gid[i] for i, n in enumerate(order) if "otted" in n},
                "notdef": sig_by_gid[0],
            }

    def subset_signatures(self, fontfile: bytes) -> Dict[int, str]:
        """code -> signature for an embedded subset font (via its own cmap)."""
        from fontTools.ttLib import TTFont
        tt = TTFont(io.BytesIO(fontfile))
        gs = tt.getGlyphSet()
        cmap = {}
        for table in tt["cmap"].tables:
            cmap.update(table.cmap)
        return {code: _outline_signature(gs, tt["hmtx"], name) for code, name in cmap.items()}

    def shape(self, face: str, text: str):
        """Fresh HarfBuzz shaping: [(gid, cluster, x_adv, x_off, y_off)] in font units."""
        import uharfbuzz as hb
        buf = hb.Buffer()
        buf.cluster_level = hb.BufferClusterLevel.MONOTONE_CHARACTERS
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.fonts[face]["hb_font"], buf, CASESYNC_FEATURES)
        return [(i.codepoint, i.cluster, p.x_advance, p.x_offset, p.y_offset)
                for i, p in zip(buf.glyph_infos, buf.glyph_positions)]


def face_of(base_font: str) -> Optional[str]:
    if base_font.endswith("Mukta-Bold"):
        return "bold"
    if base_font.endswith("Mukta-Regular"):
        return "regular"
    return None


# ---------------------------------------------------------------- ToUnicode

@dataclass
class CMapReport:
    entries: Dict[int, str] = field(default_factory=dict)
    blocks: List[int] = field(default_factory=list)
    malformed: int = 0
    duplicates: int = 0
    pua: int = 0
    multi: int = 0
    over_limit_blocks: int = 0
    bfrange: int = 0
    dotted: int = 0


def parse_tounicode(data: bytes) -> CMapReport:
    """Parse a ToUnicode CMap strictly (bfchar blocks; bfrange is flagged)."""
    rep = CMapReport()
    text = data.decode("latin1")
    if "beginbfrange" in text:
        rep.bfrange += text.count("beginbfrange")
    for m in re.finditer(r"(\d+)\s+beginbfchar(.*?)endbfchar", text, re.S):
        declared = int(m.group(1))
        pairs = re.findall(r"<([^>]*)>\s*<([^>]*)>", m.group(2))
        rep.blocks.append(len(pairs))
        if declared != len(pairs):
            rep.malformed += 1
        if len(pairs) > 100:
            rep.over_limit_blocks += 1
        for src, dst in pairs:
            if len(src) != 2 or len(dst) == 0 or len(dst) % 4:
                rep.malformed += 1
                continue
            try:
                code = int(src, 16)
                value = bytes.fromhex(dst).decode("utf-16-be", errors="strict")
            except (ValueError, UnicodeDecodeError):
                rep.malformed += 1
                continue
            if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
                rep.malformed += 1
            if code in rep.entries:
                rep.duplicates += 1
            rep.entries[code] = value
            if any(is_pua(c) for c in value):
                rep.pua += 1
            if "◌" in value:
                rep.dotted += 1
            if len(value) > 1:
                rep.multi += 1
    return rep


# ---------------------------------------------------------------- expected tokens

@dataclass
class Token:
    text: str
    face: str
    size: float


_TAG = re.compile(r"(<b>|</b>|<br/>)")


def expected_tokens(paragraphs: List[Tuple[str, str]]) -> List[Token]:
    """
    Tokens of the CaseSync paragraphs ((markup, style name) pairs), in drawing
    order. The markup CaseSync writes uses only <b>, </b> and <br/>, plus the
    entities &amp; &lt; &gt; from escaping; anything else is an error.
    """
    out: List[Token] = []
    for markup, style in paragraphs:
        face, size = STYLE_FONTS[style]
        bold = face == "bold"
        current, cur_face = "", None
        for piece in _TAG.split(markup):
            if piece == "<b>":
                bold = True
            elif piece == "</b>":
                bold = STYLE_FONTS[style][0] == "bold"
            elif piece == "<br/>":
                piece = " "
            if piece in ("<b>", "</b>"):
                continue
            if "<" in piece or ">" in piece:
                raise ValueError("unexpected markup")
            text = html.unescape(piece)
            pface = "bold" if bold else "regular"
            for ch in text:
                if ch.isspace():
                    if current:
                        out.append(Token(current, cur_face, size))
                    current, cur_face = "", None
                else:
                    if cur_face is not None and cur_face != pface:
                        raise ValueError("token with two fonts")
                    current += ch
                    cur_face = pface
        if current:
            out.append(Token(current, cur_face, size))
    return out


def expected_text(paragraphs: List[Tuple[str, str]]) -> str:
    return "\n".join(" ".join(t.text for t in expected_tokens([p])) for p in paragraphs)


# ---------------------------------------------------------------- glyph check

@dataclass
class GlyphReport:
    tokens: int = 0
    glyphs: int = 0
    glyph_mismatch: int = 0
    count_mismatch: int = 0
    pairs: int = 0
    pairs_with_offsets: int = 0
    advance_errors: int = 0
    baseline_errors: int = 0
    breaks_in_tokens: int = 0
    tokens_with_breaks: int = 0
    page_breaks_in_tokens: int = 0
    cluster_split_breaks: int = 0
    rule_violation_breaks: int = 0
    continuation_not_at_margin: int = 0
    dotted_circles: int = 0
    notdef: int = 0
    not_in_mukta: int = 0
    unmapped_codes: int = 0
    codes_not_in_font: int = 0
    tounicode_cluster_mismatch: int = 0
    collisions: int = 0
    structure_errors: List[str] = field(default_factory=list)
    break_positions: List[Tuple[int, float]] = field(default_factory=list)  # (page, y)
    # (page, baseline, size) of the first glyph of every token broken across lines
    broken_token_starts: List[Tuple[int, float, float]] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return (self.glyph_mismatch + self.count_mismatch + self.advance_errors
                + self.baseline_errors + self.cluster_split_breaks + self.rule_violation_breaks
                + self.continuation_not_at_margin + self.dotted_circles + self.notdef
                + self.not_in_mukta + self.unmapped_codes + self.codes_not_in_font
                + self.tounicode_cluster_mismatch + self.collisions + len(self.structure_errors))


def check_glyphs(pdf_bytes: bytes, tokens: List[Token], mukta: MuktaGlyphs) -> Tuple[GlyphReport, dict]:
    """Compare the drawn glyphs of a PDF with fresh HarfBuzz shaping of its tokens."""
    rep = GlyphReport()
    _, pages = read_pdf(pdf_bytes)
    drawn, op_counts = interpret(pages)
    fonts = {}
    for _, page_fonts in pages:
        for f in page_fonts.values():
            if f.subtype == "/TrueType":
                fonts.setdefault((f.name, f.base_font), f)
    sigs, cmaps, faces = {}, {}, {}
    cmap_reports = {}
    for (name, base), f in fonts.items():
        sigs[name] = mukta.subset_signatures(f.fontfile)
        cmap_reports[name] = parse_tounicode(f.tounicode or b"")
        cmaps[name] = cmap_reports[name].entries
        faces[name] = face_of(base)

    # Per drawn glyph: signature and text
    seen_codes = set()
    for g in drawn:
        seen_codes.add((g.font, g.code))
    for font, code in seen_codes:
        if code not in cmaps[font]:
            rep.unmapped_codes += 1
        if code not in sigs[font]:
            rep.codes_not_in_font += 1
        elif sigs[font][code] not in mukta.fonts[faces[font]]["names_by_sig"]:
            rep.not_in_mukta += 1
    # true collisions: same glyph and same text under two codes of one font
    for font in sigs:
        pairs = {}
        for code, text in cmaps[font].items():
            if code in sigs[font] and (font, code) in seen_codes:
                key = (sigs[font][code], text)
                if key in pairs and pairs[key] != code:
                    rep.collisions += 1
                pairs[key] = code

    def sig_of(g):
        return sigs[g.font].get(g.code)

    space_sigs = {f["space"] for f in mukta.fonts.values()}

    i = 0
    n = len(drawn)
    for tok_no, tok in enumerate(tokens):
        fm = mukta.fonts[tok.face]
        shaped = mukta.shape(tok.face, tok.text)
        scale = tok.size / fm["upem"]
        exp_sigs = [fm["sig"][gid] for gid, *_ in shaped]
        # skip separating spaces
        while i < n and sig_of(drawn[i]) in space_sigs and (not exp_sigs or exp_sigs[0] != fm["space"]):
            i += 1
        if i + len(shaped) > n:
            rep.structure_errors.append("drawn glyph stream ended early")
            break
        run = drawn[i:i + len(shaped)]
        rep.tokens += 1
        rep.glyphs += len(run)
        # glyph identity
        for g, es in zip(run, exp_sigs):
            if sig_of(g) != es:
                rep.glyph_mismatch += 1
            s = sig_of(g)
            if s in fm["dotted"]:
                rep.dotted_circles += 1
            if s == fm["notdef"]:
                rep.notdef += 1
        # positions
        token_breaks = rep.breaks_in_tokens
        for k in range(1, len(run)):
            a, b = run[k - 1], run[k]
            _, ca, adv_a, xo_a, yo_a = shaped[k - 1]
            _, cb, adv_b, xo_b, yo_b = shaped[k]
            same_line = a.page == b.page and abs(a.baseline - b.baseline) < 1.0
            if same_line:
                rep.pairs += 1
                if xo_a or yo_a or xo_b or yo_b:
                    rep.pairs_with_offsets += 1
                want = (adv_a + xo_b - xo_a) * scale
                if abs((b.x - a.x) - want) > TOLERANCE_PT:
                    rep.advance_errors += 1
                if abs((a.y - yo_a * scale) - (b.y - yo_b * scale)) > TOLERANCE_PT:
                    rep.baseline_errors += 1
            else:
                rep.breaks_in_tokens += 1
                rep.break_positions.append((b.page, b.baseline))
                if a.page != b.page:
                    rep.page_breaks_in_tokens += 1
                if ca == cb:
                    rep.cluster_split_breaks += 1
                if not break_allowed(tok.text[cb - 1] if cb > 0 else " ", tok.text[cb]):
                    rep.rule_violation_breaks += 1
                if abs((b.x - xo_b * scale) - LINE_START_X) > TOLERANCE_PT:
                    rep.continuation_not_at_margin += 1
        if rep.breaks_in_tokens > token_breaks:
            rep.tokens_with_breaks += 1
            rep.broken_token_starts.append((run[0].page, run[0].baseline, tok.size))
        # ToUnicode: the codes of each cluster read back as its source text
        clusters = [c for _, c, *_ in shaped]
        k = 0
        while k < len(run):
            c = clusters[k]
            j = k
            while j < len(run) and clusters[j] == c:
                j += 1
            nxt = clusters[j] if j < len(run) else len(tok.text)
            got = "".join(cmaps[g.font].get(g.code, "�") for g in run[k:j])
            if got != tok.text[c:nxt]:
                rep.tounicode_cluster_mismatch += 1
            k = j
        # nothing glued to the token on its last line
        i += len(run)
        if i < n and drawn[i].page == run[-1].page and abs(drawn[i].baseline - run[-1].baseline) < 1.0 \
                and sig_of(drawn[i]) not in space_sigs:
            rep.structure_errors.append(f"token {tok_no} followed by a glyph without a space")
    leftover = [g for g in drawn[i:] if sig_of(g) not in space_sigs]
    if leftover:
        rep.structure_errors.append(f"{len(leftover)} drawn glyphs not matched to tokens")
    cmap_summary = {
        "fonts": len(cmap_reports),
        "entries": sum(len(r.entries) for r in cmap_reports.values()),
        "multi": sum(r.multi for r in cmap_reports.values()),
        "malformed": sum(r.malformed for r in cmap_reports.values()),
        "duplicates": sum(r.duplicates for r in cmap_reports.values()),
        "pua": sum(r.pua for r in cmap_reports.values()),
        "dotted": sum(r.dotted for r in cmap_reports.values()),
        "over_limit_blocks": sum(r.over_limit_blocks for r in cmap_reports.values()),
        "max_block": max((max(r.blocks) for r in cmap_reports.values() if r.blocks), default=0),
        "bfrange": sum(r.bfrange for r in cmap_reports.values()),
        "drawn_codes": len(seen_codes),
        "marked_content_ops": op_counts["BDC"] + op_counts["BMC"] + op_counts["EMC"],
        "unknown_ops": op_counts["unknown_ops"],
    }
    return rep, cmap_summary


def actual_text_count(pages) -> int:
    return sum(data.count(b"ActualText") for data, _ in pages)


# ---------------------------------------------------------------- extraction

def strip_header_footer(text: str) -> str:
    for pattern in HEADER_FOOTER_PATTERNS:
        text = re.sub(pattern, " ", text)
    return text


def align_counts(a: str, b: str, k: int = 3, window: int = 400):
    """
    Linear-time alignment of two character sequences that are mostly equal.
    Walks both; at a mismatch it finds the nearest point where the next k
    characters agree again (searching up to `window` characters ahead on
    each side), and classifies the two skipped spans: characters present in
    both spans are "reordered", the rest "missing" (only in a) or "extra"
    (only in b). A character skipped in one place and found skipped in the
    other text elsewhere (a long-distance move, e.g. a raised mark an
    extractor emits at the end of a line) is also "reordered": only
    characters absent from the other text as a whole are missing or extra.
    Returns (matched, missing, extra, reordered).
    """
    from collections import Counter
    i = j = matched = reordered = 0
    lost, added = Counter(), Counter()
    na, nb = len(a), len(b)
    while i < na and j < nb:
        if a[i] == b[j]:
            i += 1
            j += 1
            matched += 1
            continue
        best = None
        for d in range(1, 2 * window):
            for di in range(max(0, d - window), min(d, window) + 1):
                dj = d - di
                if i + di <= na and j + dj <= nb and a[i + di:i + di + k] == b[j + dj:j + dj + k] \
                        and (i + di < na or j + dj >= nb):
                    best = (di, dj)
                    break
            if best:
                break
        if best is None:
            best = (na - i, nb - j)
        di, dj = best
        da, db = Counter(a[i:i + di]), Counter(b[j:j + dj])
        both = da & db
        reordered += sum(both.values())
        lost.update(da - both)
        added.update(db - both)
        i += di
        j += dj
    lost.update(a[i:])
    added.update(b[j:])
    moved = lost & added
    reordered += sum(moved.values())
    return matched, sum((lost - moved).values()), sum((added - moved).values()), reordered


@dataclass
class ExtractionResult:
    exact: bool
    accuracy: float
    missing: int
    extra: int
    reordered: int
    pua: int
    dotted: int
    token_accuracy: float
    whitespace_diffs: int
    other_diffs: int


def compare_extraction(expected: str, extracted: str) -> ExtractionResult:
    """
    Code-point comparison of extracted text with the expected text.

    * exact: the non-whitespace character sequences are identical
    * accuracy: matched non-whitespace characters / expected ones
    * missing/extra: characters only in expected / only in extracted
    * reordered: characters present in both but in a different place (a
      local permutation, or a character moved elsewhere in the text)
    * whitespace_diffs: differences that vanish when whitespace is ignored
    * other_diffs: token differences that are not whitespace-only
    """
    import difflib
    extracted = strip_header_footer(extracted)
    exp_nw = "".join(expected.split())
    got_nw = "".join(extracted.split())
    matched, missing, extra, reordered = align_counts(exp_nw, got_nw)
    exp_tokens = expected.split()
    got_tokens = extracted.split()
    tm = difflib.SequenceMatcher(None, exp_tokens, got_tokens, autojunk=False)
    tok_matched = sum(b.size for b in tm.get_matching_blocks())
    ws = other = 0
    for tag, a0, a1, b0, b1 in tm.get_opcodes():
        if tag == "equal":
            continue
        if "".join(exp_tokens[a0:a1]) == "".join(got_tokens[b0:b1]):
            ws += 1
        else:
            other += 1
    return ExtractionResult(
        exact=exp_nw == got_nw,
        accuracy=matched / max(1, len(exp_nw)),
        missing=missing, extra=extra, reordered=reordered,
        pua=sum(1 for c in extracted if is_pua(c)),
        dotted=extracted.count("◌"),
        token_accuracy=tok_matched / max(1, len(exp_tokens)),
        whitespace_diffs=ws, other_diffs=other,
    )


# ---------------------------------------------------------------- pixels

def render_pdfium(pdf_bytes: bytes, dpi: int = 100):
    """Grey-level page images (numpy arrays) rendered with PDFium."""
    import numpy as np
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        return [np.asarray(page.render(scale=dpi / 72).to_pil().convert("L"))
                for page in doc]
    finally:
        doc.close()


def pixel_diff(img_a, img_b, threshold: int = 8) -> Tuple[int, Optional[int]]:
    """(number of differing pixels, first differing row) of two grey images."""
    import numpy as np
    if img_a.shape != img_b.shape:
        return -1, 0
    diff = np.abs(img_a.astype(int) - img_b.astype(int)) > threshold
    rows = np.where(diff.any(axis=1))[0]
    return int(diff.sum()), (int(rows[0]) if len(rows) else None)
