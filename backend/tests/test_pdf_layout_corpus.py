"""
D4 acceptance checks on the 32-document synthetic corpus
(tests/fixtures/d4c_test_inputs.json, a copy of the D4 research corpus).

Every document is generated once through PDFService.generate_pdf with the
footer clock fixed at 2026-01-15 09:30:00 UTC, then checked from the PDF
bytes alone by tests/d4_pdf_tools.py (no ReportLab, no hooks):

* glyph identity, pen advances, offsets and baselines against fresh HarfBuzz
  shaping (0.02 pt), breaks inside words only at cluster boundaries allowed
  by the Unicode rule, continuations at the margin (criteria 1-4, 8)
* ToUnicode structure and per-cluster text, no PUA, no ActualText (6, 7)
* text extraction with pypdf (exact), pdfminer.six and PDFium (no loss, no
  PUA, no dotted circles; their known reordering of raised marks is allowed
  and reported by tests/d4_validation.py) (6, 7)
* pixel identity of the ordinary documents with the unhooked renderer (5, 9)
* the checker itself detects deliberately broken PDFs (negative controls)
"""

import io
import json
import re
import sys
from datetime import datetime

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfbase import ttfonts
from reportlab.platypus import Paragraph, SimpleDocTemplate
from reportlab.platypus import paragraph as rl_paragraph

from services import pdf_layout_compat as compat
from services.pdf_service import CASESYNC_SHAPE_FRAG_WORD, pdf_service
from tests import d4_pdf_tools as tools

CASE_ID = "11111111-2222-3333-4444-555555555555"
CORPUS = json.loads(tools.FIXTURE.read_text(encoding="utf-8"))["documents"]
NAMES = list(CORPUS)
PAGE_DOCS = [n for n in NAMES if n.startswith(("pagebreak_", "pbsweep_"))] + ["page_long_word",
                                                                              "para_boundary"]
CLOCK = datetime(2026, 1, 15, 9, 30, 0)
pdf_service_module = sys.modules["services.pdf_service"]


def paragraphs_of(content, language):
    elements = pdf_service._build_pdf_elements(content, CASE_ID, language)
    return [(e.text, e.style.name) for e in elements if isinstance(e, Paragraph)]


def build_unhooked(content, language):
    """
    The pre-D4 renderer: stock ReportLab 4.5.0 with only the CaseSync shaping
    binding (exactly what services/pdf_service.py did before D4), same page
    setup. Used as the reference for the ordinary documents.
    """
    originals = dict(compat._installation.originals)
    compat.uninstall_for_tests()
    try:
        rl_paragraph.shapeFragWord = CASESYNC_SHAPE_FRAG_WORD
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=1 * cm, leftMargin=1 * cm,
                                topMargin=1.5 * cm, bottomMargin=1.5 * cm)
        doc.build(pdf_service._build_pdf_elements(content, CASE_ID, language),
                  onFirstPage=pdf_service._add_header_footer,
                  onLaterPages=pdf_service._add_header_footer)
        return buf.getvalue()
    finally:
        compat.uninstall_for_tests()
        rl_paragraph.shapeFragWord = originals[compat._ATTR_SHAPE]
        rl_paragraph._splitFragWord = originals[compat._ATTR_SPLIT]
        ttfonts.makeToUnicodeCMap = originals[compat._ATTR_CMAP]
        compat.install(CASESYNC_SHAPE_FRAG_WORD)
        compat.verify_installed()


@pytest.fixture(scope="module")
def clock():
    mp = pytest.MonkeyPatch()
    mp.setattr(pdf_service_module, "utc_now", lambda: CLOCK)
    yield
    mp.undo()


@pytest.fixture(scope="module")
def mukta():
    return tools.MuktaGlyphs()


@pytest.fixture(scope="module")
def corpus(clock):
    """name -> {'pdf': bytes, 'paragraphs': [...], 'stats': ..., 'split_inputs': [...]}"""
    from pathlib import Path
    out = {}
    split_inputs = []
    real_units = compat._word_units

    def spy(ctx, w, features):
        parts = [s for _, f, s in compat._text_parts(w) if s]
        split_inputs.append((len(parts), bool(getattr(w, "casesync_d4_continuation", False)),
                             len({f.fontName for _, f, s in compat._text_parts(w) if s})))
        return real_units(ctx, w, features)

    stats = {}
    real_ctx = compat.document_context

    from contextlib import contextmanager

    @contextmanager
    def ctx_spy(*a, **k):
        with real_ctx(*a, **k) as ctx:
            yield ctx
            stats["last"] = dict(ctx.stats)

    mp = pytest.MonkeyPatch()
    mp.setattr(compat, "_word_units", spy)
    mp.setattr(compat, "document_context", ctx_spy)
    try:
        for name, doc in CORPUS.items():
            del split_inputs[:]
            path = Path(pdf_service.generate_pdf(doc["fir_content"], CASE_ID, doc["language"]))
            try:
                data = path.read_bytes()
            finally:
                path.unlink()
            out[name] = {
                "pdf": data,
                "paragraphs": paragraphs_of(doc["fir_content"], doc["language"]),
                "stats": stats.pop("last"),
                "split_inputs": list(split_inputs),
            }
    finally:
        mp.undo()
    return out


@pytest.fixture(scope="module")
def glyph_reports(corpus, mukta):
    return {
        name: tools.check_glyphs(item["pdf"], tools.expected_tokens(item["paragraphs"]), mukta)
        for name, item in corpus.items()
    }


# ---------------------------------------------------------------- generation

def test_corpus_is_the_d4_corpus():
    assert len(NAMES) == 32
    assert sum(len(d["fir_content"]) for d in CORPUS.values()) == 252_792


def test_all_32_documents_generate(corpus):
    assert sorted(corpus) == sorted(NAMES)
    assert all(item["pdf"].startswith(b"%PDF") for item in corpus.values())


def test_continuations_are_kept_never_reshaped_from_fragments(corpus):
    assert sum(item["stats"]["restored_reshapes"] for item in corpus.values()) == 0
    assert sum(item["stats"]["continuations"] for item in corpus.values()) > 0


def test_casesync_markup_gives_single_fragment_long_words(corpus):
    for name, item in corpus.items():
        for parts, continuation, fonts in item["split_inputs"]:
            assert fonts == 1, name
            if not continuation:
                assert parts == 1, name


# ---------------------------------------------------------------- criteria 1-4, 8

@pytest.mark.parametrize("name", NAMES)
def test_drawn_glyphs_match_fresh_harfbuzz_shaping(name, glyph_reports):
    rep, _ = glyph_reports[name]
    assert rep.structure_errors == []
    assert rep.glyph_mismatch == 0 and rep.count_mismatch == 0
    assert rep.advance_errors == 0 and rep.baseline_errors == 0
    assert rep.cluster_split_breaks == 0 and rep.rule_violation_breaks == 0
    assert rep.continuation_not_at_margin == 0
    assert rep.dotted_circles == 0 and rep.notdef == 0 and rep.not_in_mukta == 0
    assert rep.tounicode_cluster_mismatch == 0
    assert rep.errors == 0
    assert rep.pairs > 0


def test_cluster_families_are_all_split_and_exact(glyph_reports):
    for name in ("clusters", "clusters_new"):
        rep, _ = glyph_reports[name]
        assert rep.errors == 0
        assert rep.tokens_with_breaks >= 1 and rep.breaks_in_tokens >= rep.tokens_with_breaks
    # 5 families x 12 offsets and 7 families x 12 offsets, all wider than a line
    assert glyph_reports["clusters"][0].tokens_with_breaks >= 60
    assert glyph_reports["clusters_new"][0].tokens_with_breaks >= 84


def test_page_break_documents_continue_glyph_exact(glyph_reports):
    total_page_breaks = 0
    for name in PAGE_DOCS:
        rep, _ = glyph_reports[name]
        assert rep.errors == 0, name
        total_page_breaks += rep.page_breaks_in_tokens
    assert total_page_breaks > 0
    long_word = glyph_reports["page_long_word"][0]
    assert long_word.page_breaks_in_tokens >= 1 and long_word.breaks_in_tokens > 40
    assert glyph_reports["para_boundary"][0].breaks_in_tokens > 0


# ---------------------------------------------------------------- criteria 6, 7 (structure)

@pytest.mark.parametrize("name", NAMES)
def test_tounicode_structure(name, corpus, glyph_reports):
    rep, cmap = glyph_reports[name]
    assert cmap["malformed"] == 0 and cmap["duplicates"] == 0
    assert cmap["pua"] == 0 and cmap["dotted"] == 0
    assert cmap["over_limit_blocks"] == 0 and cmap["max_block"] <= 100
    assert cmap["bfrange"] == 0
    assert rep.unmapped_codes == 0 and rep.codes_not_in_font == 0 and rep.collisions == 0
    assert cmap["marked_content_ops"] == 0 and cmap["unknown_ops"] == 0
    _, pages = tools.read_pdf(corpus[name]["pdf"])
    assert tools.actual_text_count(pages) == 0
    assert sum(1 for _, fonts in pages for f in fonts.values() if f.tounicode) > 0  # positive control


def test_multi_codepoint_mappings_are_present(glyph_reports):
    assert sum(c["multi"] for _, c in glyph_reports.values()) > 100


# ---------------------------------------------------------------- criteria 6, 7 (extraction)

@pytest.mark.parametrize("name", NAMES)
def test_pypdf_extraction_is_exact(name, corpus):
    import pypdf
    reader = pypdf.PdfReader(io.BytesIO(corpus[name]["pdf"]))
    text = "\n".join(page.extract_text() for page in reader.pages)
    result = tools.compare_extraction(tools.expected_text(corpus[name]["paragraphs"]), text)
    assert result.exact and result.missing == 0 and result.extra == 0
    assert result.pua == 0 and result.dotted == 0 and result.other_diffs == 0


@pytest.mark.parametrize("engine", ["pdfminer", "pdfium"])
def test_other_extractors_lose_nothing(engine, corpus):
    for name, item in corpus.items():
        if engine == "pdfminer":
            from pdfminer.high_level import extract_text
            text = extract_text(io.BytesIO(item["pdf"]))
        else:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(item["pdf"])
            text = "\n".join(page.get_textpage().get_text_range() for page in doc)
            doc.close()
        result = tools.compare_extraction(tools.expected_text(item["paragraphs"]), text)
        # Known extractor behaviour (also without hooks): raised/lowered
        # marks may be reordered. Nothing may be lost, added or private-use.
        assert result.missing == 0 and result.extra == 0, (engine, name)
        assert result.pua == 0 and result.dotted == 0, (engine, name)


# ---------------------------------------------------------------- criteria 5, 9

@pytest.mark.parametrize("name", ["core", "en_mixed"])
def test_ordinary_documents_are_pixel_identical_to_the_unhooked_renderer(name, corpus, clock):
    doc = CORPUS[name]
    reference = build_unhooked(doc["fir_content"], doc["language"])
    ours = tools.render_pdfium(corpus[name]["pdf"])
    theirs = tools.render_pdfium(reference)
    assert len(ours) == len(theirs)
    for a, b in zip(ours, theirs):
        assert tools.pixel_diff(a, b) == (0, None)


def test_unhooked_reference_renders_correctly_by_the_independent_check(mukta, clock):
    """Positive control: the checker reports no error on unhooked ordinary documents."""
    for name in ("core", "en_mixed"):
        doc = CORPUS[name]
        rep, _ = tools.check_glyphs(build_unhooked(doc["fir_content"], doc["language"]),
                                    tools.expected_tokens(paragraphs_of(doc["fir_content"],
                                                                        doc["language"])), mukta)
        assert rep.glyph_mismatch == rep.advance_errors == rep.baseline_errors == 0
        assert rep.pairs_with_offsets > 0


# ---------------------------------------------------------------- the checker detects errors

def test_checker_detects_a_moved_glyph(corpus, mukta, monkeypatch):
    """Shift one positioning number of the first page by 40/1000 em."""
    real = tools.read_pdf

    def moved(data):
        reader, pages = real(data)
        content, fonts = pages[0]
        m = re.search(rb"\) (-?\d+(\.\d+)?) \(", content)
        content = content[:m.start(1)] + b"%g" % (float(m.group(1)) + 40) + content[m.end(1):]
        return reader, [(content, fonts)] + pages[1:]

    monkeypatch.setattr(tools, "read_pdf", moved)
    item = corpus["core"]
    rep, _ = tools.check_glyphs(item["pdf"], tools.expected_tokens(item["paragraphs"]), mukta)
    assert rep.advance_errors >= 1


def test_checker_detects_wrong_tokens_and_tounicode(corpus, mukta):
    item = corpus["core"]
    tokens = tools.expected_tokens(item["paragraphs"])
    tokens[20] = tools.Token(tokens[20].text[::-1] + "क", tokens[20].face, tokens[20].size)
    rep, _ = tools.check_glyphs(item["pdf"], tokens, mukta)
    assert rep.errors > 0


def test_checker_detects_stock_long_word_splitting(mukta, clock):
    """
    Negative control: with ReportLab's own splitter in place of hook C1
    (hooks A and B kept), the independent check must find the defects the
    D4 report describes (splits inside clusters, lost positioning).
    """
    doc = CORPUS["para_boundary"]
    stock_split = compat._installation.originals[compat._ATTR_SPLIT]
    hook = rl_paragraph._splitFragWord
    buf = io.BytesIO()
    with compat.document_context():
        rl_paragraph._splitFragWord = stock_split
        try:
            SimpleDocTemplate(buf, pagesize=A4, rightMargin=1 * cm, leftMargin=1 * cm,
                              topMargin=1.5 * cm, bottomMargin=1.5 * cm).build(
                pdf_service._build_pdf_elements(doc["fir_content"], CASE_ID, doc["language"]))
        except Exception:
            pytest.skip("stock splitting fails to lay out this document at all")
        finally:
            rl_paragraph._splitFragWord = hook
    compat.verify_installed()
    rep, _ = tools.check_glyphs(buf.getvalue(), tools.expected_tokens(
        paragraphs_of(doc["fir_content"], doc["language"])), mukta)
    assert rep.errors > 0
