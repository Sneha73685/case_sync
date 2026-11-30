"""
Cluster-safe Hindi layout and text extraction for ReportLab 4.5.0 (CaseSync D4).

Why this module exists
----------------------
ReportLab shapes Devanagari with HarfBuzz, but three private parts of
ReportLab 4.5.0 then lose what shaping produced:

1. ToUnicode: each drawn glyph is written with the first character the font
   maps to it, or with a private-use (PUA) character for a glyph the font does
   not map (conjuncts, reph). Copying text out of the PDF then gives PUA
   characters and pre-base vowel signs in visual order.
2. Re-shaping: a paragraph split across pages re-enters line breaking with the
   already-shaped glyph strings, which ReportLab shapes a second time.
3. Long-word splitting: ``paragraph._splitFragWord`` cuts a word that is wider
   than a line character by character, with natural (unshaped) widths, into
   plain strings. It can cut inside a HarfBuzz cluster (a pre-base ``ि`` and
   its consonant) and it discards glyph offsets and advances.

The hooks
---------
A  ``ttfonts.makeToUnicodeCMap`` plus a post-processing step in the shaping
   wrapper. Every drawn glyph whose source text is not simply the character
   the font maps to it gets a private code allocated for the pair
   (glyph, source text of that glyph). The ToUnicode CMap maps the code to its
   source text as UTF-16BE (multi-codepoint where needed), in ``bfchar``
   blocks of at most 100 entries. Codes live only for one document (see
   ``document_context``).
B  The shaping wrapper restores the logical source text from those codes
   before anything is shaped again, and hands HarfBuzz a plain ``str``
   (``uharfbuzz.Buffer.add_str`` rejects ``str`` subclasses such as
   ``ShapedStr``). No ActualText is written.
C1 ``paragraph._splitFragWord`` is replaced by a splitter whose indivisible
   unit is a complete HarfBuzz cluster, measured with shaped advances. A break
   is also refused before a combining mark or ZWJ/ZWNJ, and after a virama or
   ZWJ. Pieces are ``ShapedStr`` slices, so every glyph keeps the advances and
   offsets of the whole-word shaping. A cluster wider than a line is refused.
C2 Inside the shaping wrapper: a page or line continuation that ReportLab
   hands back as rejoined, still-shaped pieces is kept exactly as shaped
   (wrapped with ReportLab's own ``makeShapedFragWord``), never re-shaped.

Fail-closed rules
-----------------
* ``install`` checks every assumption (exact library versions, 19 pinned
  source digests and signatures, call patterns, the CaseSync shaping binding,
  HarfBuzz flags) before it patches anything, and patches all three
  attributes or none. A failed check raises ``HookAssumptionError``; the PDF
  service then refuses generation (HTTP 503). There is no fallback to stock
  ReportLab and no switch that bypasses the hooks.
* ``verify_installed`` confirms before each document that the patched
  attributes are still this module's objects (``HookIntegrityError``).
* Text the hooks cannot lay out safely (a single cluster wider than a line,
  inline images/anchors or RTL/non-ascending clusters in a split word, mixed
  fonts within one word, unsupported characters) raises
  ``LayoutContentError``, mapped to HTTP 422.
* A broken internal expectation at run time raises ``HookIntegrityError``
  (generic HTTP 500).

Every exception carries only a stable reason code. Its message never contains
document text: the constructor keeps only a recognised ``D4[<reason>]`` token,
because ReportLab's ``annotateException`` rebuilds exceptions as
``type(exc)(text)`` with flowable contents appended.

Upgrading ReportLab or uharfbuzz makes ``install`` refuse (by design). The
hooks must be re-validated against the new internals before the pins move.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import inspect
import logging
import re
import sys
import threading
import unicodedata
from typing import Callable, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------- pins

SUPPORTED_REPORTLAB_VERSION = "4.5.0"
SUPPORTED_UHARFBUZZ_VERSION = "0.57.0"
MINIMUM_PYTHON = (3, 11)

# The OpenType features CaseSync shapes with (services/pdf_service.py). The
# shaping binding handed to install() must carry exactly these.
EXPECTED_SHAPING_FEATURES = {"kern": True, "liga": True, "dlig": False}

# sha256(inspect.getsource(obj))[:16] and str(inspect.signature(obj)) of the
# ReportLab 4.5.0 internals the hooks replace or depend on (D4 report §1).
PINNED_INTERNALS: Tuple[Tuple[str, str, Optional[str]], ...] = (
    ("ttfonts.shapeFragWord", "f8998a5c442279ba",
     "(w, features={'kern': True, 'liga': True, 'dlig': True}, force=False)"),
    ("ttfonts.makeToUnicodeCMap", "71783731cbe452d8", "(fontname, subset)"),
    ("ttfonts.TTFont.addObjects", "33ac8d69ad7fe232", "(self, doc)"),
    ("ttfonts.TTFont.splitString", "95205a99dcbbf1ed", "(self, text, doc, encoding='utf-8')"),
    ("ttfonts.ShapedStr", "d56e00f6c714d7d1", None),
    ("paragraph._split_blParaHard", "d9901b7052067231", "(blPara, start, stop)"),
    ("paragraph._splitFragWord", "62773dbd0b34038f", "(w, maxWidth, maxWidths, lineno)"),
    ("paragraph._fragWordIter", "2b6048f96a5417ef", "(w)"),
    ("textobject.PDFTextObject._formatText", "052d9614c6e61545", "(self, text)"),
    ("paragraph.Paragraph.breakLines", "bc2f126627c91e90", "(self, width)"),
    ("paragraph.Paragraph.split", "4b80e7e382d591f1", "(self, availWidth, availHeight)"),
    ("paragraph.Paragraph._get_split_blParaFunc", "1ccf88135373b7fb", "(self)"),
    ("paragraph._getFragWords", "120aa6872a88b7b5", "(frags, maxWidth=None)"),
    ("paragraph.split", "776780897b0af2d2", "(text, delim=None)"),
    ("paragraph._putFragLine", "1239a52aa7696552", "(cur_x, tx, line, last, pKind)"),
    ("textobject.PDFTextObject._textOut", "e9fb074dc754db5a", "(self, text, TStar=0)"),
    ("paragraph._SplitFrag", "b959b1cb4b281a38", None),
    ("paragraph._SplitFragH", "1b9567aa5434c964", None),
    ("paragraph._SplitFragHS", "977021a8307c5cde", None),
)

# Source fragments whose presence the hooks rely on, beyond the digests: how
# breakLines calls the two replaced functions, how addObjects calls the CMap
# writer, and how _formatText draws a ShapedStr.
REQUIRED_CALL_PATTERNS: Tuple[Tuple[str, str], ...] = (
    ("paragraph.Paragraph.breakLines", "_words = [shapeFragWord(_) for _ in _words]"),
    ("paragraph.Paragraph.breakLines", "bidiIndexListWrap(shapeFragWord(_),BidiIndex(VX[i],i))"),
    ("paragraph.Paragraph.breakLines",
     "_splitFragWord(w,maxWidth-spaceWidth-currentWidth,maxWidths,lineno)"),
    ("ttfonts.TTFont.addObjects", "makeToUnicodeCMap(baseFontName, subset)"),
    ("textobject.PDFTextObject._formatText", "font.shapable and isinstance(text,ShapedStr)"),
    ("textobject.PDFTextObject._formatText", "shapeData = text.__shapeData__"),
)

# Private codes for Hook A: Supplementary Private Use Area-A. Never in the
# bundled font's cmap (checked per face), never in accepted source text.
PRIVATE_CODE_FIRST = 0xF0000
PRIVATE_CODE_LAST = 0xFFFFD

# ToUnicode limits: at most 100 entries per bfchar block (PDF/CMap
# implementation limit) and at most 512 bytes per destination string.
CMAP_BLOCK_LIMIT = 100
CMAP_DST_MAX_BYTES = 512

_CLUSTER_SIMPLE = 0x7FFFFFFF        # ttfonts._sdSimple.cluster (added plain chars)
_ZWJ = "‍"
_ZWNJ = "‌"
_SOFT_HYPHEN = "­"
_MARK_CATEGORIES = frozenset({"Mn", "Mc", "Me"})

# ---------------------------------------------------------------- errors

REASONS: Dict[str, str] = {
    # HookAssumptionError: installation guards
    "python_version": "Python is older than the supported minimum",
    "reportlab_version": "ReportLab is not the pinned version",
    "uharfbuzz_version": "uharfbuzz is not the pinned version",
    "uharfbuzz_unavailable": "uharfbuzz cannot be imported by ReportLab",
    "internal_missing": "a pinned ReportLab internal is missing",
    "internal_digest": "a pinned ReportLab internal has different source",
    "internal_signature": "a pinned ReportLab internal has a different signature",
    "source_unavailable": "the source of a pinned internal cannot be inspected",
    "call_pattern": "a required ReportLab call pattern is missing",
    "binding_mismatch": "the shaping binding is not the CaseSync partial",
    "features_mismatch": "the shaping binding does not carry the CaseSync features",
    "glyph_flags_unavailable": "uharfbuzz GlyphFlags are unavailable",
    "cluster_level_unavailable": "uharfbuzz cluster levels are unavailable",
    "attribute_not_original": "an attribute to patch is not the original ReportLab object",
    "reinstall_mismatch": "already installed with a different shaping binding",
    "patch_failed": "patching failed and was rolled back",
    "inspection_failed": "an unexpected error occurred while checking assumptions",
    "unsupported_style_setting": "a paragraph style enables an unvalidated layout setting",
    # HookIntegrityError: run time
    "not_installed": "the hooks are not installed",
    "attribute_replaced": "a patched attribute was replaced after installation",
    "no_document_context": "shaping or ToUnicode ran outside a document context",
    "nested_document_context": "a document context was opened inside another",
    "unknown_private_code": "a private code is not allocated in this document",
    "stock_private_code": "a ReportLab private-use code reached text restoration",
    "private_code_collision": "a private code is already present in the font",
    "unmapped_glyph_char": "a shaped glyph character is not in the font",
    "shape_result_type": "shaping returned an unexpected structure",
    "shape_data_length": "shape data does not match the shaped text",
    "cluster_coverage": "HarfBuzz clusters do not cover the source text",
    "cluster_spans_parts": "a HarfBuzz cluster spans two frag parts",
    "unreal_cluster": "a split word carries placeholder cluster values",
    "reshape_mismatch": "re-shaping the restored source differs from ReportLab's glyphs",
    "unshaped_word_mismatch": "an unshaped word does not shape one glyph per character",
    "mixed_part_types": "a word mixes shaped and unshaped parts",
    "continuation_invalid": "a continuation word is internally inconsistent",
    "piece_reconstruction": "split pieces do not reproduce the word",
    "empty_long_word": "a long word without text was passed to the splitter",
    "cmap_pua": "a private-use character would be written to ToUnicode",
    "cmap_invalid_text": "a ToUnicode destination is empty or not valid UTF-16",
    "width_mismatch": "a private code was reused with a different width",
    "unexpected_call": "a hook was called with unexpected arguments",
    # LayoutContentError: content the hooks refuse to lay out (HTTP 422)
    "oversized_cluster": "a single cluster is wider than the available line",
    "unsupported_inline_object": "a split word contains an inline image or anchor",
    "non_ascending_clusters": "right-to-left or non-ascending cluster order",
    "glyph_without_source": "a cluster has more glyphs than source characters",
    "mixed_font_word": "one word uses more than one font",
    "unsupported_text_type": "a word part is not plain or shaped text",
    "unsupported_character": "the text contains a character the layout does not support",
    "private_code_space_exhausted": "the document needs more private codes than available",
    "cluster_text_too_long": "one cluster's source text exceeds the ToUnicode limit",
}

_REASON_TOKEN = re.compile(r"D4\[([a-z0-9_]+)\]")


class PDFLayoutCompatError(Exception):
    """
    Base class. Constructed with one string (ReportLab's annotateException
    re-creates exceptions as ``type(exc)(single_string)``).

    The reason code is a CLASS attribute: each reason has its own cached
    subclass with the same public name, chosen from a recognised
    ``D4[<reason>]`` token when the exception is created. Callers read it as
    ``type(exc).reason``, so no instance data (and none of the document text
    ReportLab may append to the message) is ever needed; the message itself
    is reduced to ``D4[<reason>]``.
    """

    reason = "unrecognised"
    _reason_classes: Dict[tuple, type] = {}

    def __new__(cls, message: str = ""):
        if cls.__dict__.get("_is_reason_class"):
            return super().__new__(cls)
        found = _REASON_TOKEN.search(message) if isinstance(message, str) else None
        reason = found.group(1) if found and found.group(1) in REASONS else "unrecognised"
        return super().__new__(cls._class_for(reason))

    def __init__(self, message: str = "") -> None:
        super().__init__(f"D4[{type(self).reason}]")

    def __str__(self) -> str:
        return self.args[0]

    def __reduce__(self):
        return (type(self), (self.args[0],))

    @classmethod
    def _class_for(cls, reason: str) -> type:
        key = (cls, reason)
        klass = PDFLayoutCompatError._reason_classes.get(key)
        if klass is None:
            klass = type(cls.__name__, (cls,), {
                "reason": reason, "_is_reason_class": True,
                "__module__": cls.__module__, "__qualname__": cls.__qualname__,
                "__doc__": cls.__doc__,
            })
            PDFLayoutCompatError._reason_classes[key] = klass
        return klass

    @classmethod
    def of(cls, reason: str) -> "PDFLayoutCompatError":
        if reason not in REASONS:
            raise ValueError("unknown D4 reason code")
        return cls(f"D4[{reason}]")


class HookAssumptionError(PDFLayoutCompatError):
    """An installation guard failed: the environment is not the validated one."""


class HookIntegrityError(PDFLayoutCompatError):
    """A run-time expectation of the hooks failed (an internal error)."""


class LayoutContentError(PDFLayoutCompatError):
    """The text cannot be laid out safely by the hooks (refused, HTTP 422)."""


# ---------------------------------------------------------------- module state

class _Installation:
    """What install() patched. One per process; replaced only by uninstall."""

    def __init__(self, partial, originals, patched, features):
        self.partial = partial
        self.originals = originals      # attribute key -> original object
        self.patched = patched          # attribute key -> our object
        self.features = features        # the CaseSync feature dict (a copy)


_installation: Optional[_Installation] = None
_install_lock = threading.Lock()
_install_count = 0                       # successful first installs (tests)

# The private codes of a document are registered on the shared font faces for
# the duration of that document, so documents are generated one at a time.
# This holds whether callers run on the event loop or in worker threads.
_generation_lock = threading.Lock()
_active_context: contextvars.ContextVar[Optional["_DocumentContext"]] = contextvars.ContextVar(
    "casesync_d4_document_context", default=None
)

# Attribute keys patched by install()
_ATTR_SHAPE = "paragraph.shapeFragWord"
_ATTR_SPLIT = "paragraph._splitFragWord"
_ATTR_CMAP = "ttfonts.makeToUnicodeCMap"


def _modules():
    from reportlab.pdfbase import ttfonts
    from reportlab.pdfgen import textobject
    from reportlab.platypus import paragraph
    return ttfonts, paragraph, textobject


def _attr_targets():
    ttfonts, paragraph, _ = _modules()
    return {
        _ATTR_SHAPE: (paragraph, "shapeFragWord"),
        _ATTR_SPLIT: (paragraph, "_splitFragWord"),
        _ATTR_CMAP: (ttfonts, "makeToUnicodeCMap"),
    }


def _resolve_internal(name: str):
    """The object a PINNED_INTERNALS name refers to (originals when patched)."""
    ttfonts, paragraph, textobject = _modules()
    inst = _installation
    if inst is not None:
        if name == "paragraph._splitFragWord":
            return inst.originals[_ATTR_SPLIT]
        if name == "ttfonts.makeToUnicodeCMap":
            return inst.originals[_ATTR_CMAP]
    roots = {"ttfonts": ttfonts, "paragraph": paragraph, "textobject": textobject}
    head, *rest = name.split(".")
    obj = roots[head]
    for part in rest:
        obj = getattr(obj, part)        # AttributeError -> internal_missing
    return obj


# ---------------------------------------------------------------- guards

def _source(obj) -> str:
    try:
        return inspect.getsource(obj)
    except (OSError, TypeError):
        raise HookAssumptionError.of("source_unavailable") from None


def _check_versions() -> None:
    if sys.version_info[:2] < MINIMUM_PYTHON:
        raise HookAssumptionError.of("python_version")
    try:
        import reportlab
    except Exception:
        raise HookAssumptionError.of("reportlab_version") from None
    if getattr(reportlab, "Version", None) != SUPPORTED_REPORTLAB_VERSION:
        raise HookAssumptionError.of("reportlab_version")
    try:
        import uharfbuzz
    except Exception:
        raise HookAssumptionError.of("uharfbuzz_unavailable") from None
    if getattr(uharfbuzz, "__version__", None) != SUPPORTED_UHARFBUZZ_VERSION:
        raise HookAssumptionError.of("uharfbuzz_version")
    ttfonts, _, _ = _modules()
    if ttfonts.uharfbuzz is None or ttfonts.uharfbuzz is not uharfbuzz:
        raise HookAssumptionError.of("uharfbuzz_unavailable")
    flags = getattr(uharfbuzz, "GlyphFlags", None)
    if flags is None or not hasattr(flags, "UNSAFE_TO_BREAK"):
        raise HookAssumptionError.of("glyph_flags_unavailable")
    levels = getattr(uharfbuzz, "BufferClusterLevel", None)
    if levels is None or not hasattr(levels, "MONOTONE_CHARACTERS"):
        raise HookAssumptionError.of("cluster_level_unavailable")


def _check_internals() -> None:
    for name, digest, signature in PINNED_INTERNALS:
        try:
            obj = _resolve_internal(name)
        except AttributeError:
            raise HookAssumptionError.of("internal_missing") from None
        if hashlib.sha256(_source(obj).encode("utf-8")).hexdigest()[:16] != digest:
            raise HookAssumptionError.of("internal_digest")
        if signature is not None:
            try:
                actual = str(inspect.signature(obj))
            except (TypeError, ValueError):
                raise HookAssumptionError.of("internal_signature") from None
            if actual != signature:
                raise HookAssumptionError.of("internal_signature")
    for name, pattern in REQUIRED_CALL_PATTERNS:
        try:
            obj = _resolve_internal(name)
        except AttributeError:
            raise HookAssumptionError.of("internal_missing") from None
        if pattern not in _source(obj):
            raise HookAssumptionError.of("call_pattern")


def _check_binding(casesync_partial) -> dict:
    ttfonts, _, _ = _modules()
    if not isinstance(casesync_partial, functools.partial):
        raise HookAssumptionError.of("binding_mismatch")
    if casesync_partial.func is not ttfonts.shapeFragWord or casesync_partial.args != ():
        raise HookAssumptionError.of("binding_mismatch")
    if set(casesync_partial.keywords) != {"features"}:
        raise HookAssumptionError.of("binding_mismatch")
    features = casesync_partial.keywords["features"]
    if not isinstance(features, dict) or features != EXPECTED_SHAPING_FEATURES:
        raise HookAssumptionError.of("features_mismatch")
    return dict(features)


def _same_binding(a, b) -> bool:
    return (
        isinstance(a, functools.partial) and isinstance(b, functools.partial)
        and a.func is b.func and a.args == b.args and a.keywords == b.keywords
    )


def check_paragraph_styles(styles) -> None:
    """
    Refuse settings under which the hooks were not validated: hyphenation
    (by language, embedded or URI splitting), CJK/RTL/LTR word wrapping, end
    dots, unshaped text, and disabled long-word splitting (which would let
    long words run past the margin). Raises HookAssumptionError.
    """
    for style in styles:
        checks = (
            bool(getattr(style, "shaping", 0)),
            bool(getattr(style, "splitLongWords", 0)),
            not getattr(style, "hyphenationLang", ""),
            not getattr(style, "embeddedHyphenation", 0),
            not getattr(style, "uriWasteReduce", 0),
            getattr(style, "wordWrap", None) is None,
            not getattr(style, "endDots", None),
        )
        if not all(checks):
            raise HookAssumptionError.of("unsupported_style_setting")


# ---------------------------------------------------------------- install

def install(casesync_partial) -> None:
    """
    Install the three hooks, bound to CaseSync's shaping partial.

    Every assumption is checked first; then all three attributes are patched,
    or none (rolled back on any failure). Calling it again with an equal
    binding is a no-op once verified. Raises HookAssumptionError.
    """
    global _installation, _install_count
    with _install_lock:
        try:
            _check_versions()
            features = _check_binding(casesync_partial)
            if _installation is not None:
                if not _same_binding(_installation.partial, casesync_partial):
                    raise HookAssumptionError.of("reinstall_mismatch")
                _check_internals()
                try:
                    verify_installed()
                except HookIntegrityError:
                    raise HookAssumptionError.of("attribute_not_original") from None
                return
            _check_internals()
            ttfonts, paragraph, _ = _modules()
            targets = _attr_targets()
            originals = {}
            expected_originals = {
                _ATTR_SHAPE: ttfonts.shapeFragWord,
                _ATTR_SPLIT: _resolve_internal("paragraph._splitFragWord"),
                _ATTR_CMAP: _resolve_internal("ttfonts.makeToUnicodeCMap"),
            }
            for key, (module, attr) in targets.items():
                current = getattr(module, attr, None)
                if current is not expected_originals[key]:
                    raise HookAssumptionError.of("attribute_not_original")
                originals[key] = current
            patched = {
                _ATTR_SHAPE: _make_shape_hook(casesync_partial, features),
                _ATTR_SPLIT: _make_split_hook(features),
                _ATTR_CMAP: _make_cmap_hook(),
            }
            done = []
            try:
                for key, (module, attr) in targets.items():
                    setattr(module, attr, patched[key])
                    done.append(key)
            except BaseException:
                for key in done:
                    module, attr = targets[key]
                    setattr(module, attr, originals[key])
                raise HookAssumptionError.of("patch_failed") from None
            _installation = _Installation(casesync_partial, originals, patched, features)
            _install_count += 1
        except HookAssumptionError:
            raise
        except Exception:
            raise HookAssumptionError.of("inspection_failed") from None


def is_installed() -> bool:
    return _installation is not None


def install_count() -> int:
    """How many times the hooks were newly installed in this process."""
    return _install_count


def installed_binding():
    """The CaseSync partial the shaping hook wraps (None if not installed)."""
    return _installation.partial if _installation is not None else None


def verify_installed() -> None:
    """Raise HookIntegrityError unless every patched attribute is still ours."""
    inst = _installation
    if inst is None:
        raise HookIntegrityError.of("not_installed")
    for key, (module, attr) in _attr_targets().items():
        if getattr(module, attr, None) is not inst.patched[key]:
            raise HookIntegrityError.of("attribute_replaced")
    ttfonts, _, _ = _modules()
    if ttfonts.uharfbuzz is None:
        raise HookIntegrityError.of("attribute_replaced")


def uninstall_for_tests() -> Tuple[List[str], List[str]]:
    """
    TEST USE ONLY. Restore the originals of attributes this module still
    owns; an attribute replaced by someone else is left alone. Returns
    (restored keys, keys left alone).
    """
    global _installation
    with _install_lock:
        inst = _installation
        if inst is None:
            return [], []
        restored, left = [], []
        for key, (module, attr) in _attr_targets().items():
            if getattr(module, attr, None) is inst.patched[key]:
                setattr(module, attr, inst.originals[key])
                restored.append(key)
            else:
                left.append(key)
        _installation = None
        return restored, left


# ---------------------------------------------------------------- source text

def _is_private_code(cp: int) -> bool:
    return PRIVATE_CODE_FIRST <= cp <= PRIVATE_CODE_LAST


def _is_any_pua(cp: int) -> bool:
    return 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD or 0x100000 <= cp <= 0x10FFFD


def _is_noncharacter(cp: int) -> bool:
    return 0xFDD0 <= cp <= 0xFDEF or (cp & 0xFFFE) == 0xFFFE


def validate_source_text(text: Optional[str]) -> None:
    """
    Refuse source text the hooks cannot represent faithfully: private-use
    characters (they would be indistinguishable from Hook A codes or from
    ReportLab's own private glyph codes), surrogates, noncharacters, and the
    soft hyphen (it enables ReportLab's unvalidated soft-hyphenation path).
    Raises LayoutContentError without saying which character it was.
    """
    if not text:
        return
    for ch in text:
        cp = ord(ch)
        if (
            _is_any_pua(cp) or 0xD800 <= cp <= 0xDFFF or _is_noncharacter(cp)
            or ch == _SOFT_HYPHEN
        ):
            raise LayoutContentError.of("unsupported_character")


# ---------------------------------------------------------------- document context

class _DocumentContext:
    """
    Hook A allocation state of one PDF document: private code <-> (font face,
    glyph id, source text). Codes are registered on the font faces only while
    the document is generated and removed afterwards, success or failure.
    """

    __slots__ = ("_by_key", "_text", "_width", "_next", "_last", "_registered",
                 "closed", "stats", "__weakref__")

    def __init__(self, capacity: Optional[int] = None) -> None:
        self._by_key: Dict[tuple, int] = {}
        self._text: Dict[int, str] = {}
        self._width: Dict[int, float] = {}
        self._next = PRIVATE_CODE_FIRST
        last = PRIVATE_CODE_LAST if capacity is None else PRIVATE_CODE_FIRST + capacity - 1
        self._last = min(last, PRIVATE_CODE_LAST)
        self._registered: List[tuple] = []
        self.closed = False
        self.stats: Dict[str, int] = {
            "shaped_words": 0, "codes": 0, "continuations": 0, "restored_reshapes": 0,
            "split_words": 0, "split_breaks": 0, "continuation_splits": 0,
            "unsafe_breaks": 0, "safe_breaks": 0,
        }

    @property
    def allocated(self) -> int:
        return len(self._text)

    def code_for(self, face, gid: int, chunk: str, width) -> int:
        if self.closed:
            raise HookIntegrityError.of("no_document_context")
        key = (face, gid, chunk)
        code = self._by_key.get(key)
        if code is not None:
            if self._width[code] != width:
                raise HookIntegrityError.of("width_mismatch")
            return code
        if self._next > self._last:
            raise LayoutContentError.of("private_code_space_exhausted")
        code = self._next
        if code in face.charToGlyph or code in face.charWidths:
            raise HookIntegrityError.of("private_code_collision")
        self._next += 1
        face.charToGlyph[code] = gid
        face.charWidths[code] = width
        self._registered.append((face, code, gid, width))
        self._by_key[key] = code
        self._text[code] = chunk
        self._width[code] = width
        self.stats["codes"] += 1
        return code

    def text_for(self, code: int) -> str:
        try:
            return self._text[code]
        except KeyError:
            raise HookIntegrityError.of("unknown_private_code") from None

    def close(self) -> None:
        """Remove this document's codes from the font faces and drop all state."""
        for face, code, gid, width in self._registered:
            if face.charToGlyph.get(code) == gid:
                del face.charToGlyph[code]
            if face.charWidths.get(code) == width:
                del face.charWidths[code]
        self._registered.clear()
        self._by_key.clear()
        self._text.clear()
        self._width.clear()
        self.closed = True


@contextlib.contextmanager
def document_context(capacity: Optional[int] = None) -> Iterator[_DocumentContext]:
    """
    Scope for generating ONE PDF document. All shaping, splitting and
    ToUnicode writing of the document must happen inside it. Documents are
    serialised by a process lock (the codes are registered on shared font
    faces); the context is discarded on exit, including on exceptions.
    """
    if _active_context.get() is not None:
        raise HookIntegrityError.of("nested_document_context")
    verify_installed()
    with _generation_lock:
        ctx = _DocumentContext(capacity)
        token = _active_context.set(ctx)
        try:
            yield ctx
        finally:
            _active_context.reset(token)
            ctx.close()


def _require_context() -> _DocumentContext:
    ctx = _active_context.get()
    if ctx is None or ctx.closed:
        raise HookIntegrityError.of("no_document_context")
    return ctx


def _restore_char(ctx: _DocumentContext, ch: str) -> str:
    """Hook B for one character: the source text a drawn character stands for."""
    cp = ord(ch)
    if _is_private_code(cp):
        return ctx.text_for(cp)
    if 0xE000 <= cp <= 0xF8FF:
        # ReportLab's own private glyph codes (source PUA is refused up front)
        raise HookIntegrityError.of("stock_private_code")
    return ch


def _restore(ctx: _DocumentContext, s: str) -> str:
    """Hook B: the logical source text of a (possibly shaped) string, as plain str."""
    return "".join(_restore_char(ctx, ch) for ch in str(s))


# ---------------------------------------------------------------- shaping helpers

def _font(f):
    from reportlab.pdfbase import pdfmetrics
    return pdfmetrics.getFont(f.fontName)


def _shape_data(s) -> list:
    sd = getattr(s, "__shapeData__", None)
    if not isinstance(sd, list) or len(sd) != len(s):
        raise HookIntegrityError.of("shape_data_length")
    return sd


def _text_parts(w) -> List[tuple]:
    """(index, frag, text) of the text parts of a frag word; refuses odd types."""
    ttfonts, _, _ = _modules()
    out = []
    for i, item in enumerate(w[1:], start=1):
        f, s = item
        if hasattr(f, "cbDefn"):
            continue
        if type(s) not in (str, ttfonts.ShapedStr):
            raise LayoutContentError.of("unsupported_text_type")
        out.append((i, f, s))
    return out


def _single_font(parts) -> None:
    names = {f.fontName for _, f, s in parts if s}
    if len(names) > 1:
        raise LayoutContentError.of("mixed_font_word")


def _is_genuine_shaped(s) -> bool:
    """A ShapedStr whose shape data is complete and carries real clusters."""
    ttfonts, _, _ = _modules()
    if type(s) is not ttfonts.ShapedStr:
        return False
    sd = getattr(s, "__shapeData__", None)
    if not isinstance(sd, list) or len(sd) != len(s):
        return False
    return all(0 <= d.cluster < _CLUSTER_SIMPLE for d in sd)


def _hb_shape(ttf, text: str, features: dict):
    """Fresh HarfBuzz shaping exactly as ReportLab does it (plain str only)."""
    import uharfbuzz
    if type(text) is not str:
        raise HookIntegrityError.of("shape_result_type")
    font = uharfbuzz.Font(ttf.hbFace)
    buf = uharfbuzz.Buffer()
    buf.cluster_level = uharfbuzz.BufferClusterLevel.MONOTONE_CHARACTERS
    buf.add_str(text)
    buf.guess_segment_properties()
    uharfbuzz.shape(font, buf, features)
    return buf.glyph_infos, buf.glyph_positions


# ---------------------------------------------------------------- hook A + B + C2: shaping

def _make_shape_hook(casesync_partial, features) -> Callable:
    def shapeFragWord(w, *args, **kwargs):
        if args or kwargs:
            raise HookIntegrityError.of("unexpected_call")
        return _shape_frag_word(w, casesync_partial)

    shapeFragWord.casesync_d4_hook = "shape"
    shapeFragWord.casesync_partial = casesync_partial
    shapeFragWord.casesync_features = dict(features)
    return shapeFragWord


def _shape_frag_word(w, casesync_partial):
    ttfonts, _, _ = _modules()
    if isinstance(w, ttfonts.ShapedFragWord):
        return w
    ctx = _require_context()
    parts = _text_parts(w)
    nonempty = [(i, f, s) for i, f, s in parts if s]
    if not nonempty:
        return casesync_partial(w)       # nothing to shape; ReportLab returns w
    if len(parts) != len(w) - 1:
        # An inline image or anchor inside shaped text. ReportLab 4.5.0
        # re-inserts such frags into a shaped word in a form its own line
        # breaker cannot read, so the word is refused rather than delegated.
        raise LayoutContentError.of("unsupported_inline_object")
    _single_font(nonempty)

    # C2: a continuation handed back as rejoined, still-shaped pieces
    shaped_flags = [type(s) is ttfonts.ShapedStr for _, _, s in nonempty]
    if all(shaped_flags):
        if not all(_is_genuine_shaped(s) for _, _, s in nonempty):
            raise HookIntegrityError.of("continuation_invalid")
        if any(hasattr(item[0], "cbDefn") for item in w[1:]):
            raise LayoutContentError.of("unsupported_inline_object")
        last = -1
        for _, _, s in nonempty:
            for ch, d in zip(s, s.__shapeData__):
                _restore_char(ctx, ch)              # every code must be known here
                if d.cluster < last:
                    raise LayoutContentError.of("non_ascending_clusters")
                last = d.cluster
        kept = ttfonts.makeShapedFragWord(w)(w)
        kept.casesync_d4_continuation = True
        ctx.stats["continuations"] += 1
        return kept
    if any(shaped_flags):
        raise HookIntegrityError.of("mixed_part_types")

    # B: restore the source text, as plain str, before (re-)shaping
    restored_any = False
    items = [w[0]]
    for item in w[1:]:
        f, s = item
        if hasattr(f, "cbDefn") or not s:
            items.append(item)
            continue
        r = _restore(ctx, s)
        restored_any = restored_any or r != s
        items.append((f, r))
    w2 = w.__class__(items)
    if restored_any:
        # The restored text replaces drawn codes: its width is its own.
        from reportlab.pdfbase.pdfmetrics import stringWidth
        w2[0] = sum(stringWidth(s, f.fontName, f.fontSize)
                    for f, s in items[1:] if not hasattr(f, "cbDefn"))
        ctx.stats["restored_reshapes"] += 1
    result = casesync_partial(w2)
    if result is w2:
        return w2                         # unchanged by shaping: plain source text
    ctx.stats["shaped_words"] += 1
    source = "".join(s for f, s in items[1:] if not hasattr(f, "cbDefn"))
    return _assign_private_codes(ctx, result, source)


def _assign_private_codes(ctx: _DocumentContext, result, source: str):
    """
    Hook A. Give every glyph a code whose ToUnicode text is its share of the
    source text of its HarfBuzz cluster. Within a cluster of n glyphs and m
    characters (n <= m), glyphs in drawing order take one character each and
    the last takes the rest, so the codes of a cluster read back as exactly
    its source text, in order. A glyph whose share is the character the font
    maps to it keeps that character (no private code needed).
    """
    ttfonts, _, _ = _modules()
    glyphs = []                       # (item index, position, char, data, face)
    for idx in range(1, len(result)):
        f, s = result[idx]
        if hasattr(f, "cbDefn"):
            continue
        if type(s) is not ttfonts.ShapedStr:
            raise HookIntegrityError.of("shape_result_type")
        sd = _shape_data(s)
        face = _font(f).face
        for pos, (ch, d) in enumerate(zip(s, sd)):
            glyphs.append((idx, pos, ch, d, face))
    if not glyphs:
        return result
    clusters = [g[3].cluster for g in glyphs]
    if any(b < a for a, b in zip(clusters, clusters[1:])):
        raise LayoutContentError.of("non_ascending_clusters")
    if clusters[0] != 0 or clusters[-1] >= len(source):
        raise HookIntegrityError.of("cluster_coverage")

    new_chars: Dict[Tuple[int, int], str] = {}
    start = 0
    while start < len(glyphs):
        c = clusters[start]
        end = start
        while end < len(glyphs) and clusters[end] == c:
            end += 1
        c_next = clusters[end] if end < len(glyphs) else len(source)
        text = source[c:c_next]
        n = end - start
        if n > len(text):
            raise LayoutContentError.of("glyph_without_source")
        for k in range(n):
            idx, pos, ch, d, face = glyphs[start + k]
            chunk = text[k] if k < n - 1 else text[k:]
            gid = face.charToGlyph.get(ord(ch))
            if gid is None:
                raise HookIntegrityError.of("unmapped_glyph_char")
            if chunk == ch and not _is_any_pua(ord(ch)):
                new_chars[(idx, pos)] = ch
            else:
                new_chars[(idx, pos)] = chr(ctx.code_for(face, gid, chunk, d.width))
        start = end

    items = [result[0]]
    for idx in range(1, len(result)):
        item = result[idx]
        f, s = item
        if hasattr(f, "cbDefn"):
            items.append(item)
            continue
        chars = "".join(new_chars[(idx, pos)] for pos in range(len(s)))
        items.append((f, ttfonts.ShapedStr(chars, shapeData=s.__shapeData__)))
    return result.__class__(items)


# ---------------------------------------------------------------- hook C1: splitting

class _Unit:
    __slots__ = ("part", "frag", "start", "stop", "width", "text")

    def __init__(self, part, frag, start, stop, width, text):
        self.part, self.frag, self.start, self.stop = part, frag, start, stop
        self.width, self.text = width, text


def _boundary_allowed(prev_text: str, next_text: str) -> bool:
    """The independent Unicode rule: no break before a mark/ZWJ/ZWNJ or after a virama/ZWJ."""
    nxt, prv = next_text[0], prev_text[-1]
    if unicodedata.category(nxt) in _MARK_CATEGORIES or nxt in (_ZWJ, _ZWNJ):
        return False
    if unicodedata.combining(prv) == 9 or prv == _ZWJ:     # ccc 9 = virama
        return False
    return True


def _make_split_hook(features) -> Callable:
    def _splitFragWord(w, maxWidth, maxWidths, lineno, *args, **kwargs):
        if args or kwargs:
            raise HookIntegrityError.of("unexpected_call")
        return _split_frag_word(w, maxWidth, maxWidths, lineno, features)

    _splitFragWord.casesync_d4_hook = "split"
    return _splitFragWord


def _word_units(ctx, w, features) -> Tuple[List[_Unit], bool, Optional[set]]:
    """Cluster units of a long word, after checking it may be split at all."""
    ttfonts, _, _ = _modules()
    from reportlab.pdfbase.pdfmetrics import stringWidth
    if any(hasattr(item[0], "cbDefn") for item in w[1:]):
        raise LayoutContentError.of("unsupported_inline_object")
    parts = [(i, f, s) for i, f, s in _text_parts(w) if s]
    if not parts:
        raise HookIntegrityError.of("empty_long_word")
    _single_font(parts)
    shaped = [type(s) is ttfonts.ShapedStr for _, _, s in parts]
    if any(shaped) and not all(shaped):
        raise HookIntegrityError.of("mixed_part_types")
    shaped = all(shaped)
    continuation = bool(getattr(w, "casesync_d4_continuation", False))

    units: List[_Unit] = []
    if shaped:
        last_cluster = -1
        for i, f, s in parts:
            sd = _shape_data(s)
            scale = f.fontSize / 1000.0
            pos = 0
            while pos < len(s):
                c = sd[pos].cluster
                if not 0 <= c < _CLUSTER_SIMPLE:
                    raise HookIntegrityError.of("unreal_cluster")
                if c < last_cluster:
                    raise LayoutContentError.of("non_ascending_clusters")
                if c == last_cluster:
                    raise HookIntegrityError.of("cluster_spans_parts")
                end = pos
                while end < len(s) and sd[end].cluster == c:
                    end += 1
                width = sum(d.x_advance for d in sd[pos:end]) * scale
                text = "".join(_restore_char(ctx, ch) for ch in s[pos:end])
                units.append(_Unit(i, f, pos, end, width, text))
                last_cluster = c
                pos = end
    else:
        for i, f, s in parts:
            for pos, ch in enumerate(s):
                text = _restore_char(ctx, ch)
                if text != ch:
                    raise HookIntegrityError.of("unshaped_word_mismatch")
                units.append(_Unit(i, f, pos, pos + 1,
                                   stringWidth(ch, f.fontName, f.fontSize), ch))
    if any(not u.text for u in units):
        raise HookIntegrityError.of("cluster_coverage")

    # The restored source must re-shape to exactly ReportLab's glyphs (a kept
    # continuation was shaped as part of its whole word and is exempt).
    if continuation:
        ctx.stats["continuation_splits"] += 1
        return units, shaped, None
    f0 = parts[0][1]
    ttf = _font(f0)
    source = "".join(u.text for u in units)
    infos, positions = _hb_shape(ttf, source, features)
    face = ttf.face
    if shaped:
        drawn = [(ch, d) for _, _, s in parts for ch, d in zip(s, s.__shapeData__)]
        if len(drawn) != len(infos):
            raise HookIntegrityError.of("reshape_mismatch")
        for (ch, d), info in zip(drawn, infos):
            if face.charToGlyph.get(ord(ch)) != info.codepoint or d.cluster != info.cluster:
                raise HookIntegrityError.of("reshape_mismatch")
    else:
        if len(infos) != len(source):
            raise HookIntegrityError.of("unshaped_word_mismatch")
        for k, (ch, info, p) in enumerate(zip(source, infos, positions)):
            if (
                info.cluster != k or face.charToGlyph.get(ord(ch)) != info.codepoint
                or p.x_offset or p.y_offset
                or ttf.pdfScale(p.x_advance) != face.charWidths.get(ord(ch))
            ):
                raise HookIntegrityError.of("unshaped_word_mismatch")
    import uharfbuzz
    unsafe = {info.cluster for info in infos
              if info.flags & uharfbuzz.GlyphFlags.UNSAFE_TO_BREAK}
    return units, shaped, unsafe


def _split_frag_word(w, maxWidth, maxWidths, lineno, features):
    """
    Cluster-safe replacement for paragraph._splitFragWord, with the same
    greedy line filling: the head piece uses the remaining width of the
    current line (empty when the word should start on the next line), each
    following piece takes the last legal boundary that fits.
    """
    from reportlab.platypus.paragraph import _HSFrag, _SplitFrag, _SplitFragH, _SplitFragHS
    ctx = _require_context()
    units, shaped, unsafe = _word_units(ctx, w, features)

    # Atoms: units joined across boundaries the Unicode rule forbids
    atoms: List[List[_Unit]] = [[units[0]]]
    for prev, unit in zip(units, units[1:]):
        if _boundary_allowed(prev.text, unit.text):
            atoms.append([unit])
        else:
            atoms[-1].append(unit)

    parts = {i: s for i, f, s in _text_parts(w)}
    R = []
    maxlineno = len(maxWidths) - 1
    maxWidthNext = maxWidths[min(maxlineno, lineno + 1)]
    W = []
    lineWidth = 0
    wordWidth = 0
    fragText = ""
    f = units[0].frag
    breaks = 0
    for atom in atoms:
        aw = sum(u.width for u in atom)
        newLineWidth = lineWidth + aw
        tooLong = newLineWidth > maxWidth and bool(wordWidth or (not wordWidth and aw <= maxWidthNext))
        if tooLong:
            g = f.clone()
            if hasattr(g, "text"):
                g.text = fragText
            W.append((g, fragText))
            R.append(_SplitFrag([wordWidth] + W))
            lineno += 1
            maxWidth = maxWidthNext
            maxWidthNext = maxWidths[min(maxlineno, lineno + 1)]
            W = []
            newLineWidth = aw
            wordWidth = 0
            fragText = ""
            breaks += 1
            if unsafe is not None:
                key = "unsafe_breaks" if _cluster_of(parts, atom[0]) in unsafe else "safe_breaks"
                ctx.stats[key] += 1
        # consecutive units of one part become one slice
        segments = []
        for u in atom:
            if segments and segments[-1][0] is u.frag and segments[-1][2] == u.start \
                    and segments[-1][3] == u.part:
                segments[-1][2] = u.stop
            else:
                segments.append([u.frag, u.start, u.stop, u.part])
        for g, start, stop, part in segments:
            if g is not f:
                h = f.clone()
                if hasattr(h, "text"):
                    h.text = fragText
                W.append((h, fragText))
                fragText = ""
                f = g
            fragText += parts[part][start:stop]
        wordWidth += aw
        lineWidth = newLineWidth
        if lineWidth > maxWidth:
            raise LayoutContentError.of("oversized_cluster")
    W.append((f, fragText))
    R.append((_SplitFragHS if isinstance(w, _HSFrag) else _SplitFragH)([wordWidth] + W))

    _check_pieces(w, R, shaped)
    ctx.stats["split_words"] += 1
    ctx.stats["split_breaks"] += breaks
    return R


def _cluster_of(parts, unit: _Unit) -> int:
    return parts[unit.part].__shapeData__[unit.start].cluster


def _check_pieces(w, pieces, shaped: bool) -> None:
    """Integrity: the pieces reproduce the word's text and shaping exactly."""
    original = [s for _, _, s in _text_parts(w) if s]
    produced = [s for piece in pieces for f, s in piece[1:] if s]
    if "".join(map(str, original)) != "".join(map(str, produced)):
        raise HookIntegrityError.of("piece_reconstruction")
    if shaped:
        sd_orig = [d for s in original for d in s.__shapeData__]
        sd_new = []
        for s in produced:
            if not _is_genuine_shaped(s):
                raise HookIntegrityError.of("piece_reconstruction")
            sd_new.extend(s.__shapeData__)
        if len(sd_orig) != len(sd_new) or any(a is not b for a, b in zip(sd_orig, sd_new)):
            raise HookIntegrityError.of("piece_reconstruction")


# ---------------------------------------------------------------- hook A: ToUnicode

def _make_cmap_hook() -> Callable:
    def makeToUnicodeCMap(fontname, subset, *args, **kwargs):
        if args or kwargs:
            raise HookIntegrityError.of("unexpected_call")
        return _make_to_unicode_cmap(fontname, subset)

    makeToUnicodeCMap.casesync_d4_hook = "cmap"
    return makeToUnicodeCMap


def _dst_hex(text: str) -> str:
    if not text:
        raise HookIntegrityError.of("cmap_invalid_text")
    for ch in text:
        if _is_any_pua(ord(ch)):
            raise HookIntegrityError.of("cmap_pua")
    try:
        data = text.encode("utf-16-be")
    except UnicodeEncodeError:
        raise HookIntegrityError.of("cmap_invalid_text") from None
    if len(data) > CMAP_DST_MAX_BYTES:
        raise LayoutContentError.of("cluster_text_too_long")
    return data.hex().upper()


def _make_to_unicode_cmap(fontname, subset) -> str:
    """ReportLab's CMap layout, with Hook A destinations and <=100-entry blocks."""
    ctx = _require_context()
    entries = []
    for i, v in enumerate(subset):
        text = ctx.text_for(v) if _is_private_code(v) else chr(v)
        entries.append("<%02X> <%s>" % (i, _dst_hex(text)))
    cmap = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo",
        "<< /Registry (%s)" % fontname,
        "/Ordering (%s)" % fontname,
        "/Supplement 0",
        ">> def",
        "/CMapName /%s def" % fontname,
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<00> <%02X>" % (len(subset) - 1),
        "endcodespacerange",
    ]
    for k in range(0, len(entries), CMAP_BLOCK_LIMIT):
        block = entries[k:k + CMAP_BLOCK_LIMIT]
        cmap.append("%d beginbfchar" % len(block))
        cmap.extend(block)
        cmap.append("endbfchar")
    cmap += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    return "\n".join(cmap)


# ---------------------------------------------------------------- diagnostics

def library_versions() -> str:
    """'reportlab X, uharfbuzz Y' for diagnostics (no document data)."""
    try:
        import reportlab
        rl = getattr(reportlab, "Version", "unknown")
    except Exception:
        rl = "not installed"
    try:
        import uharfbuzz
        hb = getattr(uharfbuzz, "__version__", "unknown")
    except Exception:
        hb = "not installed"
    return f"reportlab {rl}, uharfbuzz {hb}"
