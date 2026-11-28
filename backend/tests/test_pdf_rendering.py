"""
PDF rendering of an FIR draft (services/pdf_service.py).

- A section heading is one of the template's heading lines standing between
  two rules. A line of the complaint is never a heading because of a word in
  it (INCIDENT, PROPERTY, WITNESS, DETAILS, COMPLAINANT, पुलिस).
- All text is escaped for the renderer: '&', '<' and '>' are printed, never
  interpreted as markup, and nothing is dropped or rewritten.

- Hindi needs a font with Devanagari glyphs AND shaping (vowel signs
  reordered, conjuncts formed). Both are checked here against the bundled
  font: the fonts are present and registered, every text style uses them
  with shaping on, the shaper produces the reordered/joined glyphs, the
  generated PDF embeds the bundled fonts, and generation refuses clearly
  when shaping is unavailable instead of printing boxes.

The checks read the document structure the renderer builds (which paragraph
has which style and text), shape text with the bundled font, and build the
real PDF. They cannot look at the page: how it reads to a person was checked
by eye on rendered pages of synthetic FIRs when this was implemented, and
must be checked again when the font or the PDF library is changed.
"""

from pathlib import Path

import pytest
from reportlab.platypus import Paragraph

from services.fir_service import fir_service
from services.pdf_service import SECTION_HEADINGS, pdf_service

CASE_ID = "11111111-2222-3333-4444-555555555555"

EN_HEADINGS = [
    "COMPLAINANT DETAILS", "INCIDENT DETAILS", "PROPERTY STOLEN/INVOLVED",
    "WITNESS DETAILS", "DECLARATION", "FOR POLICE USE ONLY",
]
HI_HEADINGS = [
    "शिकायतकर्ता का विवरण", "घटना का विवरण", "चोरी/संबंधित संपत्ति का विवरण",
    "गवाहों का विवरण", "घोषणा", "केवल पुलिस उपयोग हेतु",
]


def draft(incident, language="en", **entities):
    return fir_service.generate_fir_draft(
        case_id=CASE_ID,
        entities={"person_names": [], "locations": [], "dates": [], "incident": incident, **entities},
        language=language,
    )


def render(content, language="en"):
    """(headings, body text) of the document the renderer builds for content."""
    elements = pdf_service._build_pdf_elements(content, CASE_ID, language)
    paragraphs = [e for e in elements if isinstance(e, Paragraph)]
    headings = [p.getPlainText() for p in paragraphs if p.style.name == "SectionHeader"]
    body = "\n".join(
        p.getPlainText() for p in paragraphs if p.style.name == "FIRBody"
    )
    return headings, body


def build_pdf(content, language="en"):
    path = Path(pdf_service.generate_pdf(content, CASE_ID, language))
    try:
        data = path.read_bytes()
    finally:
        path.unlink()
    assert data.startswith(b"%PDF")
    return data


# ---------------------------------------------------------------- headings

def test_heading_list_matches_the_templates():
    """Every heading the renderer knows is a line of a template, and vice versa."""
    for template, headings in (
        (fir_service.english_template, EN_HEADINGS),
        (fir_service.hindi_template, HI_HEADINGS),
    ):
        lines = [line.strip() for line in template.split("\n")]
        for heading in headings:
            assert heading in lines
    assert SECTION_HEADINGS == set(EN_HEADINGS) | set(HI_HEADINGS)


@pytest.mark.parametrize("language,expected", [("en", EN_HEADINGS), ("hi", HI_HEADINGS)])
def test_template_headings_are_the_only_headings(language, expected):
    headings, _ = render(draft("Synthetic statement.", language), language)

    assert headings == expected


@pytest.mark.parametrize("statement", [
    "The INCIDENT happened at night and I reported the incident at once.",
    "The witness gave me DETAILS of the car. Witness details are with my brother.",
    "My PROPERTY was taken: one laptop, the property of my employer.",
    "I am the COMPLAINANT and this is my DECLARATION for police use.",
])
def test_statement_words_do_not_make_a_heading(statement):
    headings, body = render(draft(statement))

    assert headings == EN_HEADINGS
    assert statement in body


def test_hindi_statement_mentioning_police_is_not_a_heading():
    statement = "मैंने पुलिस को घटना की सूचना दी और गवाह ने संपत्ति का विवरण दिया।"

    headings, body = render(draft(statement, "hi"), "hi")

    assert headings == HI_HEADINGS
    assert statement in body          # Unicode text is carried through unchanged


@pytest.mark.parametrize("line", EN_HEADINGS + HI_HEADINGS + ["INCIDENT", "DETAILS", "पुलिस"])
def test_statement_line_equal_to_a_heading_is_still_text(line):
    """Even a statement line that is exactly a heading text stays text: it is not between rules."""
    statement = f"First line.\n{line}\nLast line."

    headings, body = render(draft(statement))

    assert headings == EN_HEADINGS
    assert f"First line.{line}Last line." in body


def test_field_lines_are_text_not_headings():
    content = draft("Synthetic statement.", person_names=["Asha Verma"])

    headings, body = render(content)

    assert "5. NAME OF COMPLAINANT:" in body
    assert "9. DETAILS OF KNOWN/SUSPECTED/UNKNOWN ACCUSED:" in body
    assert not any("NAME OF COMPLAINANT" in h for h in headings)


# ---------------------------------------------------------------- escaping

SPECIAL = "M/s Rao & Sons <owner> said \"stop\" & it's 5 > 3 < 9 </para> <b>bold</b> &amp; done"


def test_special_characters_are_printed_not_interpreted():
    headings, body = render(draft(SPECIAL))

    assert headings == EN_HEADINGS
    assert SPECIAL in body            # every character as typed, nothing removed


def test_special_characters_build_a_pdf():
    build_pdf(draft(SPECIAL))
    build_pdf(draft(SPECIAL, "hi"), "hi")


def test_special_characters_in_field_values():
    # A place fills a field only when the statement gives it a role
    # (complaint_values.resolve_role): "near" makes this one the place of
    # occurrence. The assertions name the field, so the value must be printed
    # there intact, not merely somewhere in the statement text.
    content = draft(
        'Synthetic statement. The bag was snatched near "Lake" <View> by two men.',
        person_names=["D'Souza & <Co>"], locations=['"Lake" <View>'],
    )

    _, body = render(content)

    assert "NAME OF COMPLAINANT: [Unresolved - officer to confirm] Mentioned in statement: D'Souza & <Co>" in body
    assert '(b) Address: [Unresolved - officer to confirm] Mentioned in statement: "Lake" <View>' in body
    build_pdf(content)


def test_place_without_a_role_is_printed_as_unresolved():
    """A place the statement never gives a role is not put in any field: both
    address fields print the placeholder, unchanged by the escaping."""
    content = draft("Synthetic statement.", locations=['"Lake" <View>'])

    _, body = render(content)

    placeholder = ("[Unresolved - places are mentioned in the statement, but none was "
                   "identified for this field; officer to confirm]")
    assert f"6. ADDRESS: {placeholder}" in body
    assert f"(b) Address: {placeholder}" in body
    assert '"Lake" <View>' not in body
    build_pdf(content)


def test_markup_in_edited_draft_does_not_break_generation():
    """A draft is free text once edited: anything typed must still render."""
    content = "Line one <br/> not a break\n<font color='red'>not red</font>\n<unclosed & broken"

    headings, body = render(content)

    assert headings == []
    for line in content.split("\n"):
        assert line in body
    build_pdf(content)


# ---------------------------------------------------------------- nothing dropped

def test_line_starting_with_dashes_is_kept():
    """Only a full rule line is decoration; text that starts with dashes is text."""
    statement = "--- he said nothing ---\n=== then he left"

    _, body = render(draft(statement))

    assert "--- he said nothing ---" in body
    assert "=== then he left" in body


def test_every_line_of_the_draft_is_rendered():
    content = draft("First sentence.\nSecond sentence with पुलिस and INCIDENT.")

    headings, body = render(content)

    # The renderer joins the lines of a paragraph and collapses runs of spaces
    rendered = " ".join(headings + [body])
    for line in (l.strip() for l in content.split("\n")):
        if line and not pdf_service._is_rule(line):
            assert " ".join(line.split()) in rendered, line


def test_pdf_download_route_with_special_characters(client, make_case):
    case = make_case(entities={"incident": SPECIAL + " The INCIDENT DETAILS: पुलिस"})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    response = client.get(f"/api/pdf/generate/{case.id}")

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")


# ---------------------------------------------------------------- Hindi: fonts and shaping

def test_bundled_fonts_and_licence_are_present():
    from services.pdf_service import FONT_DIR, FONT_FILES

    for filename in FONT_FILES.values():
        path = Path(FONT_DIR) / filename
        assert path.is_file(), filename
        assert path.read_bytes()[:4] == b"\x00\x01\x00\x00"      # TrueType outlines
    licence = (Path(FONT_DIR) / "OFL.txt").read_text()
    assert "SIL OPEN FONT LICENSE Version 1.1" in licence
    assert "Ek Type" in licence


def test_fonts_are_registered_and_shapable():
    from reportlab.pdfbase import pdfmetrics
    from services.pdf_service import FONT_BOLD, FONT_REGULAR

    for name in (FONT_REGULAR, FONT_BOLD):
        assert name in pdfmetrics.getRegisteredFontNames()
        assert pdfmetrics.getFont(name).shapable
    assert pdf_service.readiness_problem() is None


def test_bundled_font_covers_hindi_and_english():
    from reportlab.pdfbase import pdfmetrics
    from services.pdf_service import FONT_BOLD, FONT_REGULAR

    needed = (
        [chr(c) for c in range(0x0905, 0x093A)]                 # vowels and consonants
        + list("\u093e\u093f\u0940\u0941\u0942\u0943\u0947\u0948\u094b\u094c\u094d\u0902\u0903\u0901\u093c")  # signs
        + list("\u0964\u0965\u20b9")                           # danda, double danda, rupee
        + list("ABCXYZabcxyz0123456789&<>\"'.,;:?!()[]/-@")
    )
    for name in (FONT_REGULAR, FONT_BOLD):
        widths = pdfmetrics.getFont(name).face.charToGlyph
        missing = [c for c in needed if ord(c) not in widths]
        assert missing == [], (name, missing)


def test_every_text_style_uses_the_bundled_font_with_shaping():
    from services.pdf_service import FONT_BOLD, FONT_REGULAR

    expected = {"FIRTitle": FONT_BOLD, "SectionHeader": FONT_BOLD, "FIRBody": FONT_REGULAR, "Footer": FONT_REGULAR}
    for style_name, font in expected.items():
        style = pdf_service.styles[style_name]
        assert style.fontName == font, style_name
        assert style.shaping, style_name


@pytest.mark.parametrize("language", ["hi", "en"])
def test_title_headings_and_body_all_use_shaped_styles(language):
    """No paragraph of a document is left in a font without Devanagari."""
    from services.pdf_service import FONT_BOLD, FONT_REGULAR

    elements = pdf_service._build_pdf_elements(draft("मेरा नाम कृष्णा है। My name is Asha.", language), CASE_ID, language)
    paragraphs = [e for e in elements if isinstance(e, Paragraph)]

    assert {p.style.name for p in paragraphs} == {"FIRTitle", "SectionHeader", "FIRBody", "Footer"}
    for paragraph in paragraphs:
        assert paragraph.style.fontName in (FONT_REGULAR, FONT_BOLD)
        assert paragraph.style.shaping


def shape(text):
    """Glyph names and source positions HarfBuzz produces for text, with the service's settings."""
    import uharfbuzz
    from services.pdf_service import FONT_DIR, FONT_FILES, FONT_REGULAR, SHAPING_FEATURES

    face = uharfbuzz.Face(uharfbuzz.Blob((Path(FONT_DIR) / FONT_FILES[FONT_REGULAR]).read_bytes()))
    font = uharfbuzz.Font(face)
    buffer = uharfbuzz.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    uharfbuzz.shape(font, buffer, SHAPING_FEATURES)
    return [(font.glyph_to_string(i.codepoint), i.cluster) for i in buffer.glyph_infos]


def test_vowel_sign_i_is_placed_before_its_consonant():
    """कि is stored as ka + i-sign but must be drawn i-sign first."""
    glyphs = shape("कि")

    ka = shape("क")[0][0]

    assert len(glyphs) == 2
    assert glyphs[1][0] == ka          # the consonant is drawn second ...
    assert glyphs[0][0] != ka          # ... after the vowel sign
    # and the opposite for a sign that follows its consonant (की)
    assert shape("की")[0][0] == ka


@pytest.mark.parametrize("conjunct", ["क्ष", "ज्ञ", "त्र", "श्र", "द्व", "द्ध"])
def test_conjuncts_are_formed(conjunct):
    """Consonant + halant + consonant is drawn as a joined form, not three separate glyphs."""
    glyphs = shape(conjunct)
    separate = [shape(c)[0][0] for c in conjunct]

    assert len(glyphs) < 3
    assert [g for g, _ in glyphs] != separate


def test_reph_is_formed():
    """र् before a consonant (र्ट) becomes a mark above it, not a ra with a visible halant."""
    names = [g for g, _ in shape("र्ट")]

    assert shape("र")[0][0] not in names
    assert shape("्")[-1][0] not in names


def test_english_is_not_drawn_with_decorative_ligatures():
    """One glyph per letter for "st"/"ct": discretionary ligatures are off."""
    for word in ("st", "ct", "stole", "station", "facts"):
        assert len(shape(word)) == len(word), word
    # Standard ligatures (fi) remain, as in ordinary typesetting
    assert len(shape("fi")) == 1


def test_shaping_settings_are_bound_into_the_paragraph_renderer():
    import reportlab.platypus.paragraph as paragraph_module
    from services.pdf_service import SHAPING_FEATURES

    assert SHAPING_FEATURES == {"kern": True, "liga": True, "dlig": False}
    # Since D4 the renderer calls the layout-hook wrapper, which shapes through
    # exactly this CaseSync binding (services/pdf_layout_compat.py).
    binding = paragraph_module.shapeFragWord.casesync_partial
    assert binding.keywords == {"features": SHAPING_FEATURES}


def test_installed_reportlab_supports_shaping():
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import ttfonts

    assert "shaping" in ParagraphStyle.defaults
    assert ttfonts.uharfbuzz is not None


def test_hindi_pdf_embeds_the_bundled_fonts():
    statement = "मेरा नाम श्रीमती कृष्णा त्रिपाठी है। मैंने पुलिस को सूचना दी। Dell laptop, ₹15,000."

    data = build_pdf(draft(statement, "hi"), "hi")

    assert b"Mukta-Regular" in data
    assert b"Mukta-Bold" in data


def test_long_hindi_statement_with_paragraphs_builds():
    sentence = "दिनांक 25 मार्च 2026 को रात लगभग 9:30 बजे एक अज्ञात व्यक्ति ने मेरे घर का ताला तोड़कर प्रवेश किया और संपत्ति चुरा ली। "
    statement = "\n".join(sentence * 12 for _ in range(6))

    headings, body = render(draft(statement, "hi"), "hi")

    assert headings == HI_HEADINGS
    assert body.count("अज्ञात व्यक्ति") == 72
    assert len(build_pdf(draft(statement, "hi"), "hi")) > 10_000


# ---------------------------------------------------------------- Hindi: no silent fallback

@pytest.fixture()
def without_shaping_library(monkeypatch):
    """The state of an installation where uharfbuzz is not installed."""
    from reportlab.pdfbase import ttfonts
    monkeypatch.setattr(ttfonts, "uharfbuzz", None)


def test_generation_refuses_clearly_without_the_shaping_library(without_shaping_library):
    from services.pdf_service import PDFRenderingUnavailableError
    from core.config import settings

    before = set(Path(settings.PDF_OUTPUT_DIR).glob("*")) if Path(settings.PDF_OUTPUT_DIR).exists() else set()

    with pytest.raises(PDFRenderingUnavailableError) as raised:
        pdf_service.generate_pdf(draft("Synthetic statement."), CASE_ID, "en")

    assert "uharfbuzz" in str(raised.value)
    assert "pip install -r requirements.txt" in str(raised.value)
    after = set(Path(settings.PDF_OUTPUT_DIR).glob("*")) if Path(settings.PDF_OUTPUT_DIR).exists() else set()
    assert after == before                      # no partial or fallback file


def test_generation_refuses_clearly_when_a_font_is_not_registered(monkeypatch):
    from reportlab.pdfbase import pdfmetrics
    from services.pdf_service import FONT_BOLD, PDFRenderingUnavailableError

    registered = [n for n in pdfmetrics.getRegisteredFontNames() if n != FONT_BOLD]
    monkeypatch.setattr(pdfmetrics, "getRegisteredFontNames", lambda: registered)

    with pytest.raises(PDFRenderingUnavailableError) as raised:
        pdf_service.generate_pdf(draft("Synthetic statement."), CASE_ID, "en")

    assert "services/fonts/Mukta-Bold.ttf" in str(raised.value)


def test_download_route_reports_unavailable_rendering(client, make_case, without_shaping_library, caplog):
    import logging

    case = make_case(entities={"incident": "Synthetic incident."})
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200

    with caplog.at_level(logging.ERROR):
        response = client.get(f"/api/pdf/generate/{case.id}")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "PDF generation is not available on this server: a required font "
                  "or the text-shaping component is not installed."
    }
    assert "uharfbuzz" in caplog.text           # the server log says what to install
    assert "Synthetic incident" not in caplog.text


def test_requirements_declare_the_shaping_library():
    from tests.conftest import BACKEND_DIR

    requirements = (BACKEND_DIR / "requirements.txt").read_text()
    # Exact pins: the D4 layout hooks are validated against these versions only
    assert "\nuharfbuzz==0.57.0" in requirements
    assert "\nreportlab==4.5.0" in requirements
