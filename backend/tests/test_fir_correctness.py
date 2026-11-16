"""FIR drafts never contain invented facts, identities, IDs or legal conclusions."""

import re
from datetime import datetime

import pytest

from services.fir_service import fir_service

CASE_ID = "0a1b2c3d-0000-4000-8000-000000000001"
EMPTY = {"person_names": [], "locations": [], "dates": [], "incident": ""}

MISSING = {"en": "[Not found in complaint]", "hi": "[शिकायत में नहीं मिला]"}
UNAVAILABLE = {"en": "[Not available - to be entered by officer]", "hi": "[उपलब्ध नहीं - अधिकारी द्वारा भरा जाना है]"}
UNRESOLVED = {"en": "[Unresolved - officer to confirm]", "hi": "[अपुष्ट - अधिकारी द्वारा पुष्टि आवश्यक]"}


def field(fir: str, label: str) -> str:
    """Text following a field label up to the end of that line."""
    match = re.search(re.escape(label) + r"[ \t]*(.*)", fir)
    assert match, f"label not found: {label}"
    return match.group(1).strip()


def strip_timestamp(fir: str) -> str:
    return re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", "<ts>", fir)


@pytest.mark.parametrize("language", ["en", "hi"])
def test_missing_information_remains_missing(language):
    fir = fir_service.generate_fir_draft(CASE_ID, EMPTY, language)
    labels = {
        "en": ["5. NAME OF COMPLAINANT:", "6. ADDRESS:", "7. CONTACT NUMBER:", "(a) Date:", "(b) Time:", "(b) Address:"],
        "hi": ["5. शिकायतकर्ता का नाम:", "6. पता:", "7. संपर्क नंबर:", "(क) तिथि:", "(ख) समय:", "(ख) पता:"],
    }[language]
    for label in labels:
        assert field(fir, label) == MISSING[language], label
    assert MISSING[language] in fir.split("10.")[1]  # incident description
    assert "{" not in fir and "}" not in fir  # every placeholder was filled


def test_missing_unavailable_and_unresolved_are_distinguished():
    entities = {**EMPTY, "person_names": ["Asha Verma", "Dev Rao"]}
    fir = fir_service.generate_fir_draft(CASE_ID, entities, "en")

    assert field(fir, "(a) Date:") == MISSING["en"]                # not in complaint
    assert field(fir, "FIR NO:") == UNAVAILABLE["en"]              # not from complaint
    name = field(fir, "5. NAME OF COMPLAINANT:")                   # candidates, unconfirmed
    assert name.startswith(UNRESOLVED["en"])
    assert "Asha Verma; Dev Rao" in name
    assert len({MISSING["en"], UNAVAILABLE["en"], UNRESOLVED["en"]}) == 3


def test_no_fabricated_identities_or_defaults():
    fir = fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    hindi = fir_service.generate_fir_draft(CASE_ID, EMPTY, "hi")
    for invented in (
        "Gurugram", "Central Police Station", "Duty Officer", "Sub-Inspector",
        "Written", "Within P.S. jurisdiction", "Unknown persons",
    ):
        assert invented not in fir, invented
    for invented in ("केंद्रीय थाना", "ड्यूटी अधिकारी", "उप-निरीक्षक", "लिखित", "अज्ञात व्यक्ति"):
        assert invented not in hindi, invented

    for label in ("DISTRICT:", "FIR REGISTERED BY:", "RANK:", "STATION:", "4. TYPE OF INFORMATION:", "(c) Beat No.:"):
        assert field(fir, label).startswith(UNAVAILABLE["en"]), label


def test_no_random_identifiers():
    first = fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    second = fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    assert strip_timestamp(first) == strip_timestamp(second)  # fully deterministic
    assert not re.search(r"FIR/\d{4}/", first)
    assert field(first, "FIR NO:") == UNAVAILABLE["en"]
    assert field(first, "CASE ID:") == "0A1B2C3D"  # the real case ID, not a new one


@pytest.mark.parametrize("language", ["en", "hi"])
def test_no_fabricated_dates(language):
    """No date appears anywhere except the generation timestamp footer."""
    fir = strip_timestamp(fir_service.generate_fir_draft(CASE_ID, EMPTY, language))
    now = datetime.now()
    assert now.strftime("%d-%m-%Y") not in fir
    assert str(now.year) not in fir
    assert not re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", fir)


@pytest.mark.parametrize("language", ["en", "hi"])
def test_no_fabricated_legal_conclusions(language):
    entities = {**EMPTY, "incident": "My phone was taken at the bus stand."}
    fir = fir_service.generate_fir_draft(CASE_ID, entities, language)
    for conclusion in (
        "reveals commission of offence", "registered the case", "initiated investigation",
        "अपराध का खुलासा", "मामला दर्ज किया गया", "जांच शुरू की गई",
    ):
        assert conclusion not in fir, conclusion
    action = field(fir, "ACTION TAKEN:" if language == "en" else "की गई कार्रवाई:")
    assert set(action) == {"_"}
    # No offence classification, penal section or statute is asserted
    generated = fir.replace(entities["incident"], "")
    assert not re.search(r"\b(theft|robbery|IPC|BNS|BNSS|Section|Cr\.?P\.?C)\b", generated, re.IGNORECASE)
    assert "154" not in generated and "धारा" not in generated and "दं.प्र.सं" not in generated


def test_draft_is_labelled_as_unverified():
    assert "DRAFT - SYSTEM-GENERATED" in fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    assert "प्रारूप" in fir_service.generate_fir_draft(CASE_ID, EMPTY, "hi")


def test_explicitly_provided_information_is_preserved():
    entities = {
        "person_names": ["Dev Rao"],
        "locations": ["Sector 14"],
        "dates": ["3 March 2026", "9:30 PM"],
        "incident": "A man took my phone near Sector 14 on 3 March 2026 at 9:30 PM.",
    }
    info = {
        "complainant_name": "Asha Verma",
        "complainant_address": "House No. 7, Lake Road",
        "police_station": "Lakeview P.S.",
        "district": "Northfield",
    }
    fir = fir_service.generate_fir_draft(CASE_ID, entities, "en", info)

    assert field(fir, "5. NAME OF COMPLAINANT:") == "Asha Verma"
    assert field(fir, "6. ADDRESS:") == "House No. 7, Lake Road"
    assert field(fir, "STATION:") == "Lakeview P.S."
    assert "DISTRICT: Northfield" in fir
    assert entities["incident"] in fir  # verbatim

    # Extracted values are shown, but as unconfirmed mentions
    assert field(fir, "(a) Date:") == f"{UNRESOLVED['en']} Mentioned in statement: 3 March 2026"
    assert field(fir, "(b) Time:") == f"{UNRESOLVED['en']} Mentioned in statement: 9:30 PM"
    assert field(fir, "(b) Address:") == f"{UNRESOLVED['en']} Mentioned in statement: Sector 14"


def test_extracted_name_is_not_asserted_to_be_the_complainant():
    entities = {**EMPTY, "person_names": ["Dev Rao"]}
    name = field(fir_service.generate_fir_draft(CASE_ID, entities, "en"), "5. NAME OF COMPLAINANT:")
    assert name != "Dev Rao"
    assert name == f"{UNRESOLVED['en']} Mentioned in statement: Dev Rao"


def test_generate_endpoint_does_not_default_police_station(client, make_case):
    case = make_case(entities={"incident": "Synthetic incident text."})

    response = client.post(f"/api/fir/generate/{case.id}", json={})
    assert response.status_code == 200
    fir = response.json()["fir_content"]
    assert "Central Police Station" not in fir
    assert field(fir, "STATION:") == UNAVAILABLE["en"]
    assert field(fir, "5. NAME OF COMPLAINANT:") == MISSING["en"]

    # A draft now exists: replacing it is the explicit regenerate operation
    response = client.post(
        f"/api/fir/regenerate/{case.id}",
        json={"complainant_name": "Asha Verma", "police_station": "Lakeview P.S."},
    )
    fir = response.json()["fir_content"]
    assert field(fir, "5. NAME OF COMPLAINANT:") == "Asha Verma"
    assert field(fir, "STATION:") == "Lakeview P.S."


# ---------------------------------------------------------------- legal reference

LEGAL_UNSET = {
    "en": "[Legal provision - to be confirmed by officer]",
    "hi": "[विधिक प्रावधान - अधिकारी द्वारा पुष्टि की जानी है]",
}


def title_block(fir: str) -> str:
    """The lines between the first two ==== rules (title and legal reference)."""
    return fir.split("=" * 80)[1]


def test_legal_reference_settings_default_to_unset():
    from core.config import Settings

    for name in ("FIR_LEGAL_REFERENCE_EN", "FIR_LEGAL_REFERENCE_HI"):
        assert Settings.model_fields[name].default is None
    settings = Settings(_env_file=None)
    assert settings.FIR_LEGAL_REFERENCE_EN is None
    assert settings.FIR_LEGAL_REFERENCE_HI is None


@pytest.mark.parametrize("language", ["en", "hi"])
@pytest.mark.parametrize("unset_value", [None, "", "   "])
def test_unconfigured_legal_reference_shows_marker_and_assumes_nothing(monkeypatch, language, unset_value):
    from core.config import settings

    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_EN", unset_value)
    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_HI", unset_value)
    fir = fir_service.generate_fir_draft(CASE_ID, EMPTY, language)

    assert LEGAL_UNSET[language] in title_block(fir)
    for assumed in ("154", "173", "Cr.P.C", "CrPC", "BNSS", "Section", "धारा", "दं.प्र.सं"):
        assert assumed not in fir, assumed
    assert "{legal_reference}" not in fir


def test_configured_legal_reference_is_printed_verbatim_per_language(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_EN", "(Synthetic Provision EN-1)")
    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_HI", "(कृत्रिम प्रावधान HI-1)")

    english = fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    hindi = fir_service.generate_fir_draft(CASE_ID, EMPTY, "hi")

    assert "(Synthetic Provision EN-1)" in title_block(english)
    assert "(कृत्रिम प्रावधान HI-1)" in title_block(hindi)
    assert LEGAL_UNSET["en"] not in english and LEGAL_UNSET["hi"] not in hindi
    assert "Synthetic Provision EN-1" not in hindi and "HI-1" not in english


def test_each_language_is_configured_independently(monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_EN", "(Synthetic Provision EN-1)")
    monkeypatch.setattr(settings, "FIR_LEGAL_REFERENCE_HI", None)

    assert "(Synthetic Provision EN-1)" in fir_service.generate_fir_draft(CASE_ID, EMPTY, "en")
    assert LEGAL_UNSET["hi"] in title_block(fir_service.generate_fir_draft(CASE_ID, EMPTY, "hi"))


def test_legal_reference_is_read_from_environment(monkeypatch):
    from core.config import Settings

    monkeypatch.setenv("FIR_LEGAL_REFERENCE_EN", "(Synthetic Provision EN-1)")
    monkeypatch.setenv("FIR_LEGAL_REFERENCE_HI", "(कृत्रिम प्रावधान HI-1)")
    settings = Settings(_env_file=None)
    assert settings.FIR_LEGAL_REFERENCE_EN == "(Synthetic Provision EN-1)"
    assert settings.FIR_LEGAL_REFERENCE_HI == "(कृत्रिम प्रावधान HI-1)"


# ---------------------------------------------------------------- property details

UNDETERMINED = {
    "en": "[Unresolved - not determined automatically; officer to record from statement]",
    "hi": "[अपुष्ट - स्वतः निर्धारित नहीं; अधिकारी बयान से दर्ज करें]",
}


def property_section(fir: str, language: str) -> str:
    start = fir.index("11. PROPERTY DETAILS" if language == "en" else "11. संपत्ति का विवरण")
    return fir[start:fir.index("-" * 80, start)]


@pytest.mark.parametrize("language", ["en", "hi"])
@pytest.mark.parametrize("incident", [
    "He took Rs. 25,000 and my phone.",
    "I paid 1,50,000 rupees for the gold chain.",
    "The cashier at Goldie Sweets saw everything.",
    "मेरा मोबाइल फोन और 25,000 रुपये नकद ले गया।",
])
def test_property_details_are_never_derived_from_the_statement(incident, language):
    fir = fir_service.generate_fir_draft(CASE_ID, {**EMPTY, "incident": incident}, language)
    section = property_section(fir, language)

    # The property field is left for the officer: no amount, no matched words
    assert section.strip().splitlines()[1:] == [UNDETERMINED[language]]
    assert not re.search(r"\d", section.replace("11.", ""))
    for fragment in ("Rs", "rupees", "000", "cashier", "Goldie", "gold", "phone", "रुपये", "नकद", "मोबाइल"):
        assert fragment not in section, fragment

    # The statement itself is reproduced exactly, amounts intact
    assert incident in fir
    assert fir.count(incident) == 1


def test_property_extraction_code_is_removed():
    assert not hasattr(fir_service, "_extract_property_details")
