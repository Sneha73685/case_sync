"""
D4 layout hooks (services/pdf_layout_compat.py): unit, guard, installation
and document-lifecycle tests.

The corpus-level checks (independent glyph positions, ToUnicode structure,
extraction, pixels, page breaks) are in test_pdf_layout_corpus.py.
"""

import functools
import gc
import inspect
import json
import os
import subprocess
import sys
import threading
import weakref
from pathlib import Path

import pytest
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics, ttfonts
from reportlab.platypus import Paragraph
from reportlab.platypus import paragraph as rl_paragraph

from services import pdf_layout_compat as compat
from services.pdf_layout_compat import (
    HookAssumptionError, HookIntegrityError, LayoutContentError,
)
from services.pdf_service import (
    CASESYNC_SHAPE_FRAG_WORD, FONT_BOLD, FONT_REGULAR, SHAPING_FEATURES,
    PDFRenderingUnavailableError, pdf_service,
)

# (tests.conftest is not imported here: importing it as a second module would
# re-run its environment setup. The same paths are derived instead.)
BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(os.environ["PDF_OUTPUT_DIR"]).parent

CASE_ID = "11111111-2222-3333-4444-555555555555"
pdf_service_module = sys.modules["services.pdf_service"]


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    """Footer time fixed, so documents with equal input have equal content."""
    from datetime import datetime
    monkeypatch.setattr(pdf_service_module, "utc_now", lambda: datetime(2026, 1, 15, 9, 30, 0))


def body_style(**overrides):
    return ParagraphStyle("t", fontName=FONT_REGULAR, fontSize=10.5, leading=16, shaping=1,
                          **overrides)


def wrap(text, width=200, style=None):
    """Lay out one paragraph inside a document context; return it."""
    p = Paragraph(text, style or body_style())
    p.wrap(width, 10_000)
    return p


def private_registrations():
    """Hook A codes currently registered on the bundled font faces."""
    out = 0
    for name in (FONT_REGULAR, FONT_BOLD):
        face = pdfmetrics.getFont(name).face
        out += sum(1 for k in face.charToGlyph if k >= compat.PRIVATE_CODE_FIRST)
        out += sum(1 for k in face.charWidths if k >= compat.PRIVATE_CODE_FIRST)
    return out


def face_sizes():
    return tuple(
        (len(pdfmetrics.getFont(n).face.charToGlyph), len(pdfmetrics.getFont(n).face.charWidths))
        for n in (FONT_REGULAR, FONT_BOLD)
    )


def generate(content, language="hi", **kwargs):
    path = Path(pdf_service.generate_pdf(content, CASE_ID, language, **kwargs))
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def pdf_files():
    out = Path(os.environ["PDF_OUTPUT_DIR"])
    return set(out.glob("*")) if out.exists() else set()


# The original ReportLab objects, captured from the installation made at import
ORIGINALS = dict(compat._installation.originals)


def _restore_originals():
    rl_paragraph.shapeFragWord = ORIGINALS[compat._ATTR_SHAPE]
    rl_paragraph._splitFragWord = ORIGINALS[compat._ATTR_SPLIT]
    ttfonts.makeToUnicodeCMap = ORIGINALS[compat._ATTR_CMAP]


@pytest.fixture()
def uninstalled():
    """
    Run a test with the hooks uninstalled. Yields a MonkeyPatch whose changes
    are undone BEFORE the original installation is restored (the conftest's
    own monkeypatch is torn down too late for that).
    """
    restored, left = compat.uninstall_for_tests()
    assert sorted(restored) == sorted([compat._ATTR_SHAPE, compat._ATTR_SPLIT, compat._ATTR_CMAP])
    assert left == []
    mp = pytest.MonkeyPatch()
    try:
        yield mp
    finally:
        mp.undo()
        compat.uninstall_for_tests()
        _restore_originals()
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
        compat.verify_installed()


LONG_HI = "किस्थिर्किक्षिति" * 12          # pre-base, reph, conjuncts; wider than 200 pt
MARKY = "कोंकौंकुंकूँकृकेंकैं" * 10            # mark-heavy syllables


# ================================================================ A. hooks

def test_exceptions_take_one_string_and_drop_appended_text():
    err = LayoutContentError("D4[oversized_cluster]")
    assert err.reason == "oversized_cluster" and str(err) == "D4[oversized_cluster]"
    # ReportLab's annotateException: type(exc)(msg + ' ' + str(exc)) with flowable text
    annotated = type(err)("\nhandle_flowable args=[Paragraph('गोपनीय शिकायत')] " + str(err))
    assert annotated.reason == "oversized_cluster"
    assert "गोपनीय" not in str(annotated) and "गोपनीय" not in repr(annotated.args)
    assert HookIntegrityError("free text only").reason == "unrecognised"
    for cls in (HookAssumptionError, HookIntegrityError, LayoutContentError):
        assert inspect.signature(cls).parameters.keys() == {"message"}


def test_cmap_matches_stock_layout_for_plain_subsets():
    subset = [0] + [32] * 32 + [0x915, 0x93F, 0x41]
    with compat.document_context():
        ours = ttfonts.makeToUnicodeCMap("AAAAAA+Mukta-Regular", subset)
    stock = compat._installation.originals[compat._ATTR_CMAP]("AAAAAA+Mukta-Regular", subset)
    assert ours == stock


def test_cmap_blocks_utf16_and_multi_codepoint_entries():
    face = pdfmetrics.getFont(FONT_REGULAR).face
    with compat.document_context() as ctx:
        multi = ctx.code_for(face, 5, "क्षि", 500)
        astral = ctx.code_for(face, 6, "\U0001D400", 500)
        subset = [0x41] * 230 + [multi, astral]
        cmap = ttfonts.makeToUnicodeCMap("X", subset)
    blocks = [int(line.split()[0]) for line in cmap.splitlines() if line.endswith("beginbfchar")]
    assert blocks == [100, 100, 32]
    assert "<E6> <0915094D0937093F>" in cmap
    assert "<E7> <D835DC00>" in cmap            # surrogate pair, valid UTF-16BE
    assert "<00> <0041>" in cmap and "<E5> <0041>" in cmap


def test_cmap_refuses_pua_and_unknown_codes():
    with compat.document_context():
        with pytest.raises(HookIntegrityError) as raised:
            ttfonts.makeToUnicodeCMap("X", [0xE000])       # ReportLab's private glyph code
        assert raised.value.reason == "cmap_pua"
        with pytest.raises(HookIntegrityError) as raised:
            ttfonts.makeToUnicodeCMap("X", [compat.PRIVATE_CODE_FIRST + 7])
        assert raised.value.reason == "unknown_private_code"


def test_hooks_refuse_to_run_outside_a_document_context():
    with pytest.raises(HookIntegrityError) as raised:
        ttfonts.makeToUnicodeCMap("X", [0x41])
    assert raised.value.reason == "no_document_context"
    with pytest.raises(HookIntegrityError):
        wrap("कि")


def test_shaped_text_uses_private_codes_that_restore_exactly():
    with compat.document_context() as ctx:
        word = rl_paragraph.shapeFragWord([0, (Paragraph("x", body_style()).frags[0], "किस्थिर्")])
        (_, shaped), = word[1:]
        assert isinstance(shaped, ttfonts.ShapedStr)
        assert any(ord(c) >= compat.PRIVATE_CODE_FIRST for c in shaped)
        restored = compat._restore(ctx, shaped)
        assert restored == "किस्थिर्" and type(restored) is str


def test_harfbuzz_only_ever_receives_plain_str(monkeypatch):
    seen = []
    import uharfbuzz
    original_buffer = uharfbuzz.Buffer

    class SpyBuffer:
        def __init__(self):
            self._b = original_buffer()

        def add_str(self, text, *a, **k):
            seen.append(type(text))
            return self._b.add_str(text, *a, **k)

        def __getattr__(self, name):
            return getattr(self._b, name)

        def __setattr__(self, name, value):
            if name == "_b":
                object.__setattr__(self, name, value)
            else:
                setattr(self._b, name, value)

    monkeypatch.setattr(uharfbuzz, "Buffer", SpyBuffer)
    real_shape = uharfbuzz.shape
    monkeypatch.setattr(uharfbuzz, "shape", lambda font, buf, feats: real_shape(font, buf._b, feats))
    with compat.document_context():
        p = wrap(LONG_HI + " " + LONG_HI, width=150)
        p.split(150, 40)            # continuation re-enters line breaking
    assert seen and set(seen) == {str}


def test_long_word_pieces_are_cluster_safe_shaped_slices():
    import uharfbuzz as hb
    with compat.document_context() as ctx:
        p = wrap(LONG_HI, width=150)
        words = [w for w in p.frags if isinstance(w, rl_paragraph._SplitFrag)]
        assert len(words) >= 3
        pieces = [s for w in words for f, s in w[1:] if s]
        assert all(compat._is_genuine_shaped(s) for s in pieces)
        assert "".join(compat._restore(ctx, s) for s in pieces) == LONG_HI
        # every piece boundary falls between HarfBuzz clusters of the whole word
        clusters = [d.cluster for s in pieces for d in s.__shapeData__]
        boundaries, pos = [], 0
        for s in pieces[:-1]:
            pos += len(s)
            boundaries.append(pos)
        for b in boundaries:
            assert clusters[b] != clusters[b - 1]
            assert compat._boundary_allowed(LONG_HI[clusters[b] - 1], LONG_HI[clusters[b]])
        # widths are shaped advances
        for w in words:
            (f, s), = [(f, s) for f, s in w[1:] if s] or [(None, "")]
            if s:
                assert abs(w[0] - sum(d.x_advance for d in s.__shapeData__) * 10.5 / 1000) < 1e-9


@pytest.mark.parametrize("prev,nxt,allowed", [
    ("क", "ि", False),         # before a dependent vowel (Mc)
    ("क", "ं", False),         # before anusvara (Mn)
    ("क", "‍", False),     # before ZWJ
    ("क", "‌", False),     # before ZWNJ
    ("्", "क", False),         # after virama
    ("‍", "क", False),     # after ZWJ
    ("ा", "क", True),
    ("a", "b", True),
])
def test_unicode_break_rule(prev, nxt, allowed):
    assert compat._boundary_allowed(prev, nxt) is allowed


def test_mark_heavy_words_never_break_before_a_mark():
    with compat.document_context() as ctx:
        p = wrap(MARKY, width=120)
        pieces = [compat._restore(ctx, s) for w in p.frags if isinstance(w, rl_paragraph._SplitFrag)
                  for f, s in w[1:] if s]
    assert "".join(pieces) == MARKY and len(pieces) > 2
    for a, b in zip(pieces, pieces[1:]):
        assert compat._boundary_allowed(a[-1], b[0])


def test_zwj_sequences_stay_together():
    word = ("क्‍ष" + "ति") * 30
    with compat.document_context() as ctx:
        p = wrap(word, width=100)
        pieces = [compat._restore(ctx, s) for w in p.frags if isinstance(w, rl_paragraph._SplitFrag)
                  for f, s in w[1:] if s]
    assert "".join(pieces) == word
    for a, b in zip(pieces, pieces[1:]):
        assert not a.endswith(("‍", "्")) and b[0] not in "‍‌"


def test_continuation_is_kept_without_reshaping():
    calls = []

    def spy(w):
        calls.append(w)
        return CASESYNC_SHAPE_FRAG_WORD(w)

    with compat.document_context():
        p = wrap(LONG_HI, width=150)
        pieces = [w for w in p.frags if isinstance(w, rl_paragraph._SplitFrag)]
        rejoined = [0] + [part for w in pieces[1:] for part in w[1:]]
        rejoined[0] = sum(w[0] for w in pieces[1:])
        kept = compat._shape_frag_word(rejoined, spy)
    assert calls == []                                  # never re-shaped
    assert isinstance(kept, ttfonts.ShapedFragWord) and kept.casesync_d4_continuation
    original = [d for w in pieces[1:] for f, s in w[1:] if s for d in s.__shapeData__]
    preserved = [d for f, s in kept[1:] if s for d in s.__shapeData__]
    assert len(original) == len(preserved) and all(a is b for a, b in zip(original, preserved))


def test_split_refuses_a_cluster_wider_than_the_line():
    with compat.document_context():
        with pytest.raises(LayoutContentError) as raised:
            wrap("क्" * 300 + "क", width=520)
    assert raised.value.reason == "oversized_cluster"


def test_inline_anchor_in_shaped_text_is_refused():
    with compat.document_context():
        with pytest.raises(LayoutContentError) as raised:
            wrap(LONG_HI[:60] + '<a name="x"/>' + LONG_HI[60:], width=150)
    assert raised.value.reason == "unsupported_inline_object"


def test_split_hook_refuses_inline_image_frag():
    with compat.document_context():
        frag = Paragraph("x", body_style()).frags[0]
        image = frag.clone(cbDefn=type("cb", (), {"kind": "img", "width": 5})(), text="")
        word = [400, (frag, "क" * 100), (image, "")]
        with pytest.raises(LayoutContentError) as raised:
            rl_paragraph._splitFragWord(word, 100, [100, 100], 0)
    assert raised.value.reason == "unsupported_inline_object"


def test_rtl_text_is_refused_not_delegated():
    with compat.document_context():
        with pytest.raises(LayoutContentError) as raised:
            wrap("שלום עולם")
    assert raised.value.reason == "non_ascending_clusters"


def test_split_hook_refuses_non_ascending_clusters():
    with compat.document_context():
        frag = Paragraph("x", body_style()).frags[0]
        sd = [ttfonts.ShapeData(c, 500, 0, 0, 0, 500) for c in (2, 1, 0)]
        word = [20, (frag, ttfonts.ShapedStr("abc", shapeData=sd))]
        with pytest.raises(LayoutContentError) as raised:
            rl_paragraph._splitFragWord(word, 5, [5, 5], 0)
    assert raised.value.reason == "non_ascending_clusters"


def test_mixed_font_word_is_refused():
    with compat.document_context():
        with pytest.raises(LayoutContentError) as raised:
            wrap(LONG_HI[:80] + "<b>" + LONG_HI[80:] + "</b>", width=150)
    assert raised.value.reason == "mixed_font_word"


def test_stray_vowel_sign_is_refused_not_drawn_with_a_dotted_circle():
    with compat.document_context():
        with pytest.raises(LayoutContentError) as raised:
            wrap("शब्द ि शब्द")
    assert raised.value.reason == "glyph_without_source"


@pytest.mark.parametrize("text", ["ab", "\U000F0001", "x­y", "\ud800", "￿"])
def test_unsupported_source_characters_are_refused_before_any_file(text):
    before = pdf_files()
    with pytest.raises(LayoutContentError) as raised:
        pdf_service.generate_pdf(f"शिकायत {text}", CASE_ID, "hi")
    assert raised.value.reason == "unsupported_character"
    assert pdf_files() == before


def test_private_code_space_exhaustion_fails_closed():
    with compat.document_context(capacity=3):
        with pytest.raises(LayoutContentError) as raised:
            wrap("किस्थिर्किक्षिति क्त्र श्र द्ध")
    assert raised.value.reason == "private_code_space_exhausted"
    assert private_registrations() == 0


# ================================================================ B. guards

def test_pinned_internals_are_the_19_from_the_report():
    names = [name for name, _, _ in compat.PINNED_INTERNALS]
    assert len(names) == 19 == len(set(names))
    compat._check_internals()          # every digest and signature matches this install


def test_exact_dependency_versions():
    import reportlab
    import uharfbuzz
    assert reportlab.Version == compat.SUPPORTED_REPORTLAB_VERSION == "4.5.0"
    assert uharfbuzz.__version__ == compat.SUPPORTED_UHARFBUZZ_VERSION == "0.57.0"
    assert sys.version_info >= (3, 11)


@pytest.mark.parametrize("index", range(19))
def test_a_changed_digest_refuses_installation(index, uninstalled):
    pins = list(compat.PINNED_INTERNALS)
    name, digest, sig = pins[index]
    pins[index] = (name, "0" * 16, sig)
    uninstalled.setattr(compat, "PINNED_INTERNALS", tuple(pins))
    before = (rl_paragraph.shapeFragWord, rl_paragraph._splitFragWord, ttfonts.makeToUnicodeCMap)
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "internal_digest"
    assert (rl_paragraph.shapeFragWord, rl_paragraph._splitFragWord, ttfonts.makeToUnicodeCMap) == before
    assert not compat.is_installed()


@pytest.mark.parametrize("index", [i for i, p in enumerate(compat.PINNED_INTERNALS) if p[2]])
def test_a_changed_signature_refuses_installation(index, uninstalled):
    pins = list(compat.PINNED_INTERNALS)
    name, digest, sig = pins[index]
    pins[index] = (name, digest, sig + " ")
    uninstalled.setattr(compat, "PINNED_INTERNALS", tuple(pins))
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "internal_signature"


def test_a_modified_internal_refuses_installation(uninstalled):
    original = rl_paragraph.Paragraph.breakLines

    def breakLines(self, width):        # same behaviour, different source
        return original(self, width)

    uninstalled.setattr(rl_paragraph.Paragraph, "breakLines", breakLines)
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "internal_digest"


def test_a_missing_call_pattern_refuses_installation(uninstalled):
    uninstalled.setattr(compat, "REQUIRED_CALL_PATTERNS",
                        compat.REQUIRED_CALL_PATTERNS + (("paragraph._fragWordIter", "no such call"),))
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "call_pattern"


@pytest.mark.parametrize("module_name,attr,value,reason", [
    ("reportlab", "Version", "4.5.1", "reportlab_version"),
    ("reportlab", "Version", "5.1.0", "reportlab_version"),
    ("uharfbuzz", "__version__", "0.58.0", "uharfbuzz_version"),
])
def test_a_version_mismatch_refuses_installation(module_name, attr, value, reason, uninstalled):
    uninstalled.setattr(sys.modules[module_name], attr, value)
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == reason


def test_python_older_than_311_refuses_installation(uninstalled):
    uninstalled.setattr(compat, "MINIMUM_PYTHON", (sys.version_info[0], sys.version_info[1] + 1))
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "python_version"


@pytest.mark.parametrize("binding,reason", [
    (functools.partial(ttfonts.shapeFragWord, features={"kern": True, "liga": True, "dlig": True}),
     "features_mismatch"),
    (functools.partial(ttfonts.shapeFragWord, features={"kern": True, "liga": True}), "features_mismatch"),
    (functools.partial(ttfonts.shapeFragWord, features=SHAPING_FEATURES, force=True), "binding_mismatch"),
    (functools.partial(lambda w, features: w, features=SHAPING_FEATURES), "binding_mismatch"),
    (ttfonts.shapeFragWord, "binding_mismatch"),
])
def test_a_changed_binding_refuses_installation(binding, reason, uninstalled):
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(binding)
    assert raised.value.reason == reason


def test_missing_glyph_flags_refuse_installation(uninstalled):
    import uharfbuzz
    uninstalled.delattr(uharfbuzz, "GlyphFlags")
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "glyph_flags_unavailable"


def test_inspection_oserror_becomes_hook_assumption_error(uninstalled):
    def broken(obj):
        raise OSError("could not get source code")

    uninstalled.setattr(compat.inspect, "getsource", broken)
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "source_unavailable"


def test_an_attribute_already_replaced_refuses_installation(uninstalled):
    # Fixture teardown puts the original back before reinstalling
    rl_paragraph._splitFragWord = lambda w, maxWidth, maxWidths, lineno: [w]
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason in ("attribute_not_original", "internal_digest")
    assert rl_paragraph.shapeFragWord is ttfonts.shapeFragWord
    assert not compat.is_installed()


def test_atomic_failure_leaves_no_partial_patches(uninstalled):
    real_targets = compat._attr_targets

    class Refuses:
        """Stands in for ttfonts: setting makeToUnicodeCMap fails."""

        def __init__(self, module):
            object.__setattr__(self, "_m", module)

        def __getattr__(self, name):
            return getattr(self._m, name)

        def __setattr__(self, name, value):
            raise RuntimeError("cannot set")

    def targets():
        t = real_targets()
        module, attr = t[compat._ATTR_CMAP]
        t[compat._ATTR_CMAP] = (Refuses(module), attr)
        return t

    uninstalled.setattr(compat, "_attr_targets", targets)
    with pytest.raises(HookAssumptionError) as raised:
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
    assert raised.value.reason == "patch_failed"
    assert rl_paragraph.shapeFragWord is ttfonts.shapeFragWord
    assert getattr(rl_paragraph._splitFragWord, "casesync_d4_hook", None) is None
    assert getattr(ttfonts.makeToUnicodeCMap, "casesync_d4_hook", None) is None
    assert not compat.is_installed()


@pytest.mark.parametrize("setting,value", [
    ("hyphenationLang", "en_GB"), ("embeddedHyphenation", 1), ("uriWasteReduce", 0.3),
    ("splitLongWords", 0), ("wordWrap", "CJK"), ("wordWrap", "RTL"), ("shaping", 0),
    ("endDots", "."),
])
def test_unvalidated_style_settings_are_refused(setting, value, monkeypatch):
    style = pdf_service.styles["FIRBody"]
    monkeypatch.setattr(style, setting, value)
    with pytest.raises(HookAssumptionError) as raised:
        compat.check_paragraph_styles([style])
    assert raised.value.reason == "unsupported_style_setting"
    problem = pdf_service.readiness_problem()
    assert "unsupported_style_setting" in problem and "pip install -r requirements.txt" in problem
    with pytest.raises(PDFRenderingUnavailableError):
        pdf_service.generate_pdf("शिकायत", CASE_ID, "hi")


def test_casesync_effective_style_settings_are_validated():
    styles = [pdf_service.styles[n] for n in pdf_service_module.TEXT_STYLE_NAMES]
    compat.check_paragraph_styles(styles)
    for s in styles:
        assert s.shaping and s.splitLongWords and not s.hyphenationLang
        assert not s.embeddedHyphenation and not s.uriWasteReduce and s.wordWrap is None


# ================================================================ C. installation

def test_binding_wraps_the_casesync_partial_and_features():
    hook = rl_paragraph.shapeFragWord
    assert hook.casesync_d4_hook == "shape"
    assert hook.casesync_partial is CASESYNC_SHAPE_FRAG_WORD
    assert compat.installed_binding() is CASESYNC_SHAPE_FRAG_WORD
    assert CASESYNC_SHAPE_FRAG_WORD.func is ttfonts.shapeFragWord
    assert CASESYNC_SHAPE_FRAG_WORD.keywords == {"features": SHAPING_FEATURES}
    assert SHAPING_FEATURES == compat.EXPECTED_SHAPING_FEATURES
    assert rl_paragraph._splitFragWord.casesync_d4_hook == "split"
    assert ttfonts.makeToUnicodeCMap.casesync_d4_hook == "cmap"
    compat.verify_installed()


def test_repeated_install_is_idempotent():
    count = compat.install_count()
    attrs = (rl_paragraph.shapeFragWord, rl_paragraph._splitFragWord, ttfonts.makeToUnicodeCMap)
    compat.install(CASESYNC_SHAPE_FRAG_WORD)
    compat.install(functools.partial(ttfonts.shapeFragWord, features=dict(SHAPING_FEATURES)))
    assert compat.install_count() == count
    assert (rl_paragraph.shapeFragWord, rl_paragraph._splitFragWord, ttfonts.makeToUnicodeCMap) == attrs


def test_uninstall_then_reinstall_restores_expected_state(uninstalled):
    assert rl_paragraph.shapeFragWord is ttfonts.shapeFragWord
    assert getattr(rl_paragraph._splitFragWord, "casesync_d4_hook", None) is None
    compat.install(CASESYNC_SHAPE_FRAG_WORD)
    test_binding_wraps_the_casesync_partial_and_features()


def test_uninstall_leaves_attributes_it_no_longer_owns(uninstalled):
    compat.install(CASESYNC_SHAPE_FRAG_WORD)
    foreign = lambda fontname, subset: ""          # noqa: E731
    ttfonts.makeToUnicodeCMap = foreign            # fixture teardown restores the original
    restored, left = compat.uninstall_for_tests()
    assert left == [compat._ATTR_CMAP] and ttfonts.makeToUnicodeCMap is foreign
    assert sorted(restored) == sorted([compat._ATTR_SHAPE, compat._ATTR_SPLIT])
    assert rl_paragraph.shapeFragWord is ttfonts.shapeFragWord


def test_replaced_attribute_is_detected_and_refused_with_503(client, make_case, monkeypatch, caplog):
    import logging
    monkeypatch.setattr(rl_paragraph, "_splitFragWord", lambda *a: [])
    with pytest.raises(HookIntegrityError) as raised:
        compat.verify_installed()
    assert raised.value.reason == "attribute_replaced"
    assert "attribute_replaced" in pdf_service.readiness_problem()
    with pytest.raises(PDFRenderingUnavailableError):
        pdf_service.generate_pdf("शिकायत", CASE_ID, "hi")

    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    with caplog.at_level(logging.ERROR):
        response = client.get(f"/api/pdf/generate/{case.id}")
    assert response.status_code == 503
    assert response.json() == {
        "detail": "PDF generation is not available on this server: a required font "
                  "or the text-shaping component is not installed."
    }
    assert "attribute_replaced" in caplog.text and "Synthetic incident" not in caplog.text


def _fresh_python(code):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(BACKEND_DIR)
    result = subprocess.run([sys.executable, "-c", code], cwd=TEST_ROOT, env=env,
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_importing_main_installs_the_hooks_exactly_once():
    state = _fresh_python(
        "import json, sys\n"
        "import main\n"
        "from services import pdf_layout_compat as c\n"
        "from reportlab.platypus import paragraph as p\n"
        "from reportlab.pdfbase import ttfonts as t\n"
        "ps = sys.modules['services.pdf_service']\n"
        "c.verify_installed()\n"
        "print(json.dumps({'count': c.install_count(),"
        " 'partial': p.shapeFragWord.casesync_partial is ps.CASESYNC_SHAPE_FRAG_WORD,"
        " 'features': ps.CASESYNC_SHAPE_FRAG_WORD.keywords == {'features': ps.SHAPING_FEATURES},"
        " 'split': p._splitFragWord.casesync_d4_hook, 'cmap': t.makeToUnicodeCMap.casesync_d4_hook,"
        " 'problem': ps.pdf_service.readiness_problem()}))\n"
    )
    assert state == {"count": 1, "partial": True, "features": True, "split": "split",
                     "cmap": "cmap", "problem": None}


@pytest.mark.parametrize("first", [
    "import reportlab.platypus.paragraph",
    "from reportlab.platypus import Paragraph; import reportlab.pdfbase.ttfonts",
    "import services.pdf_layout_compat",
    "import routes.pdf",
])
def test_import_order_does_not_matter(first):
    state = _fresh_python(
        f"{first}\n"
        "import json, sys, importlib\n"
        "import services.pdf_service\n"
        "ps = sys.modules['services.pdf_service']\n"
        "importlib.reload(ps)\n"                       # a second binding of an equal partial
        "from services import pdf_layout_compat as c\n"
        "c.verify_installed()\n"
        "print(json.dumps({'count': c.install_count(), 'problem': ps.pdf_service.readiness_problem()}))\n"
    )
    assert state == {"count": 1, "problem": None}


def test_failed_installation_does_not_break_import_and_refuses_generation():
    state = _fresh_python(
        "import json, sys\n"
        "import reportlab\n"
        "reportlab.Version = '5.1.0'\n"
        "import main\n"
        "from services import pdf_layout_compat as c\n"
        "from reportlab.platypus import paragraph as p\n"
        "from reportlab.pdfbase import ttfonts as t\n"
        "ps = sys.modules['services.pdf_service']\n"
        "try:\n"
        "    ps.pdf_service.generate_pdf('शिकायत', '11111111-2222-3333-4444-555555555555', 'hi')\n"
        "    refused = False\n"
        "except ps.PDFRenderingUnavailableError:\n"
        "    refused = True\n"
        "print(json.dumps({'installed': c.is_installed(), 'refused': refused,"
        " 'stock': p.shapeFragWord is t.shapeFragWord,"
        " 'problem': ps.pdf_service.readiness_problem()}))\n"
    )
    assert state["installed"] is False and state["refused"] is True and state["stock"] is True
    assert "reportlab_version" in state["problem"] and "reportlab 5.1.0" in state["problem"]


# ================================================================ D. document lifecycle

LIFECYCLE_DOC = (
    "============================================================\n"
    "घटना का विवरण\n"
    "============================================================\n"
    + ("दिनांक को रात्रि लगभग दस बजे शिकायतकर्ता घर लौट रहे थे। " * 4) + "\n"
    + LONG_HI * 3 + " " + MARKY + "\n"
    + "क्षेत्र त्रिपाठी ज्ञान श्रमिक बुद्ध भक्त अस्त्र इन्द्र द्वारा पद्म ह्रास office fifty AVAWAY\n"
)


def _content_and_cmaps(data):
    import pypdf
    import io
    reader = pypdf.PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages:
        parts.append(page.get_contents().get_data())
        for ref in page["/Resources"]["/Font"].values():
            font = ref.get_object()
            if "/ToUnicode" in font:
                parts.append(font["/ToUnicode"].get_object().get_data())
    return parts


def test_one_hundred_sequential_documents_leave_no_state(monkeypatch):
    import tracemalloc
    contexts = []
    original = compat._DocumentContext.__init__

    def tracking_init(self, capacity=None):
        original(self, capacity)
        contexts.append(weakref.ref(self))

    monkeypatch.setattr(compat._DocumentContext, "__init__", tracking_init)
    reference = _content_and_cmaps(generate(LIFECYCLE_DOC))
    # After one document only ReportLab's own glyph-name cache may have grown
    # (bounded by the font's glyph count, never drawn); Hook A codes are gone.
    sizes = face_sizes()
    gc.collect()
    tracemalloc.start()
    first = None
    for i in range(100):
        data = generate(LIFECYCLE_DOC)
        assert private_registrations() == 0
        assert face_sizes() == sizes
        if i == 9:
            gc.collect()
            first = tracemalloc.get_traced_memory()[0]
        if i % 25 == 0:
            assert _content_and_cmaps(data) == reference     # identical codes every time
    gc.collect()
    last = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert len(contexts) == 101
    assert all(ref() is None for ref in contexts)            # every context was discarded
    assert last - first < 2_000_000                            # no growth with document count


def test_documents_do_not_contaminate_each_other():
    other = "क़ि क़ि ज़ि ज़ि र्क्षि स्त्रि न्द्रि ष्ट्रि र्त्स्न्य " * 20 + LONG_HI * 2
    alone = _content_and_cmaps(generate(LIFECYCLE_DOC))
    generate(other)
    after_other = _content_and_cmaps(generate(LIFECYCLE_DOC))
    assert after_other == alone


def test_one_context_serves_the_whole_document(monkeypatch):
    seen = set()
    original = compat._require_context

    def spy():
        ctx = original()
        seen.add(id(ctx))
        return ctx

    monkeypatch.setattr(compat, "_require_context", spy)
    generate(LIFECYCLE_DOC)
    assert len(seen) == 1


def test_failed_generation_discards_its_context():
    sizes = face_sizes()
    before = pdf_files()
    with pytest.raises(LayoutContentError) as raised:
        pdf_service.generate_pdf(LIFECYCLE_DOC + "क्" * 300 + "क", CASE_ID, "hi")
    assert raised.value.reason == "oversized_cluster"
    assert private_registrations() == 0 and face_sizes() == sizes
    assert pdf_files() == before                               # temporary file removed
    assert compat._active_context.get() is None
    generate(LIFECYCLE_DOC)                                    # the next one works


def test_nested_document_context_is_refused():
    with compat.document_context():
        with pytest.raises(HookIntegrityError) as raised:
            with compat.document_context():
                pass
    assert raised.value.reason == "nested_document_context"


def test_concurrent_generation_from_threads_is_serialised_and_correct():
    """
    The routes call generate_pdf from async handlers (one at a time on the
    event loop). If generation moves to worker threads, the document lock
    keeps each document's private codes separate; this exercises that.
    """
    docs = [LIFECYCLE_DOC, "क़ि ज़ि र्क्षि " * 50 + LONG_HI, MARKY * 3, "office fifty AVAWAY " * 40]
    expected = [_content_and_cmaps(generate(d)) for d in docs]
    results, errors = {}, []

    def worker(i):
        try:
            results[i] = _content_and_cmaps(generate(docs[i % len(docs)]))
        except Exception as exc:          # pragma: no cover - reported below
            errors.append(type(exc).__name__)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for i, parts in results.items():
        assert parts == expected[i % len(docs)]
    assert private_registrations() == 0


# ================================================================ HTTP mapping

def test_layout_content_error_maps_to_422_without_text(client, make_case, monkeypatch, caplog):
    import logging
    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    def refuse(*args, **kwargs):
        raise LayoutContentError("D4[oversized_cluster] गोपनीय पाठ")

    monkeypatch.setattr(pdf_service, "generate_pdf", refuse)
    with caplog.at_level(logging.INFO):
        response = client.get(f"/api/pdf/generate/{case.id}")
    assert response.status_code == 422
    assert response.json() == {"detail": pdf_route_module().LAYOUT_REFUSED_MESSAGE}
    assert "oversized_cluster" in caplog.text
    assert "गोपनीय" not in caplog.text and "Synthetic incident" not in caplog.text


def test_hook_integrity_error_maps_to_safe_500(client, make_case, monkeypatch, caplog):
    import logging
    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    def broken(*args, **kwargs):
        raise HookIntegrityError("D4[reshape_mismatch] गोपनीय पाठ")

    monkeypatch.setattr(pdf_service, "generate_pdf", broken)
    with caplog.at_level(logging.INFO):
        response = client.get(f"/api/pdf/generate/{case.id}")
    assert response.status_code == 500
    assert response.json() == {"detail": "PDF generation failed due to an internal error."}
    assert "reshape_mismatch" in caplog.text and "pdf.py" in caplog.text
    assert "गोपनीय" not in caplog.text and "Synthetic incident" not in caplog.text


def test_oversized_word_in_a_real_draft_gives_422_and_no_file(client, make_case):
    case = make_case(entities={"incident": "क्" * 300 + "क"})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    before = pdf_files()
    response = client.get(f"/api/pdf/generate/{case.id}")
    assert response.status_code == 422
    assert "क्" not in response.text
    assert pdf_files() == before


def pdf_route_module():
    return sys.modules["routes.pdf"]
