"""
PDF rendering of an FIR draft (services/pdf_service.py).

- A section heading is one of the template's heading lines standing between
  two rules. A line of the complaint is never a heading because of a word in
  it (INCIDENT, PROPERTY, WITNESS, DETAILS, COMPLAINANT, पुलिस).
- All text is escaped for the renderer: '&', '<' and '>' are printed, never
  interpreted as markup, and nothing is dropped or rewritten.

The checks read the document structure the renderer builds (which paragraph
has which style and text) and also build the real PDF. They do not judge how
glyphs look on the page: that depends on the fonts installed.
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
        p.getPlainText() for p in paragraphs if p.style.name in ("FIRBody", "HindiText")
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
    content = draft(
        "Synthetic statement.",
        person_names=["D'Souza & <Co>"], locations=['"Lake" <View>'],
    )

    _, body = render(content)

    assert "D'Souza & <Co>" in body
    assert '"Lake" <View>' in body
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
