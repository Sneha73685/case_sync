"""
FIR Draft Generation Service
Generates First Information Report drafts using strict templates.
NO LLM/AI hallucination - purely template-based generation.

Correctness rules:
- Nothing is invented. A field is filled only with a value that was explicitly
  provided by the officer or that appears in the extracted complaint data.
- Information that is absent is marked explicitly, in one of three ways:
    missing      - nothing was found in the complaint for it
    unavailable  - it does not come from the complaint and was not provided
                   (FIR number, police station, officer details, ...)
    unresolved   - the complaint mentions candidate values, but which one
                   applies has not been confirmed by an officer
  Places fill the complainant's address or the place of occurrence only when
  the words around them say which (services/complaint_values.py); places
  with no such cue are reported as mentioned but unassigned, never copied
  into both fields. Dates and times keep their original wording, followed by
  a bracketed reading ("[read as 18 November 2026]") or the reason they were
  not converted (relative date, unclear day/month order, ...).
- No legal conclusion (offence, jurisdiction, action taken) is generated, and
  no legal provision is assumed: the reference printed under the title comes
  only from configuration (FIR_LEGAL_REFERENCE_EN / FIR_LEGAL_REFERENCE_HI).

Supports:
- English FIR template
- Hindi FIR template (Devanagari)
"""

from typing import Dict, Any, Optional
from core.timeutils import format_utc_display, utc_now
import re

import logging

from core.config import settings
from services.complaint_values import (
    MONTH_NAMES, OCCURRENCE, RESIDENCE, normalize_temporal, resolve_role,
)

logger = logging.getLogger(__name__)


class FIRService:
    """
    FIR Draft generation service using strict templates.
    Generates deterministic, structured FIR documents.
    """

    def __init__(self):
        """Initialize FIR service with templates."""
        self.english_template = self._get_english_template()
        self.hindi_template = self._get_hindi_template()

    def _get_english_template(self) -> str:
        """
        English FIR template following standard format.
        Placeholders use {placeholder_name} format.
        """
        return """
================================================================================
                        FIRST INFORMATION REPORT
                    {legal_reference}
================================================================================

DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION.
Entries in [square brackets] are not established facts.

CASE ID: {case_id}
FIR NO: {fir_number}

--------------------------------------------------------------------------------
1. DISTRICT: {district}                    P.S.: {police_station}
--------------------------------------------------------------------------------

2. DATE & TIME OF OCCURRENCE:
   (a) Date: {incident_date}
   (b) Time: {incident_time}

3. DATE & TIME OF REPORT:
   Date: {report_date}
   Time: {report_time}

4. TYPE OF INFORMATION: {info_type}

--------------------------------------------------------------------------------
                            COMPLAINANT DETAILS
--------------------------------------------------------------------------------

5. NAME OF COMPLAINANT: {complainant_name}

6. ADDRESS: {complainant_address}

7. CONTACT NUMBER: {contact_number}

--------------------------------------------------------------------------------
                           INCIDENT DETAILS
--------------------------------------------------------------------------------

8. PLACE OF OCCURRENCE:
   (a) Direction & Distance from P.S.: {direction_from_ps}
   (b) Address: {incident_location}
   (c) Beat No.: {beat_no}

9. DETAILS OF KNOWN/SUSPECTED/UNKNOWN ACCUSED:
   {accused_details}

10. BRIEF FACTS/DESCRIPTION OF OFFENCE:

{incident_description}

--------------------------------------------------------------------------------
                        PROPERTY STOLEN/INVOLVED
--------------------------------------------------------------------------------

11. PROPERTY DETAILS (if applicable):
{property_details}

--------------------------------------------------------------------------------
                            WITNESS DETAILS
--------------------------------------------------------------------------------

12. WITNESSES (if any):
{witness_details}

--------------------------------------------------------------------------------
                              DECLARATION
--------------------------------------------------------------------------------

I hereby declare that the above information is true and correct to the best
of my knowledge and belief.

Signature of Complainant: ______________________

Date: ______________________

--------------------------------------------------------------------------------
                        FOR POLICE USE ONLY
--------------------------------------------------------------------------------

FIR REGISTERED BY: {registering_officer}
RANK: {officer_rank}
STATION: {police_station}

INVESTIGATION OFFICER: ______________________

ACTION TAKEN: ______________________
(to be recorded by the registering officer)

Signature of Officer: ______________________
Date: ______________________

================================================================================
                    GENERATED BY CASESYNC - AI FIR SYSTEM
                         {generation_timestamp}
================================================================================
"""

    def _get_hindi_template(self) -> str:
        """
        Hindi FIR template in Devanagari script.
        Follows standard Indian FIR format.
        """
        return """
================================================================================
                        प्रथम सूचना रिपोर्ट
                    {legal_reference}
================================================================================

प्रारूप - ऑडियो प्रतिलेख से प्रणाली द्वारा निर्मित। अधिकारी द्वारा सत्यापन आवश्यक।
[कोष्ठक] में दी गई प्रविष्टियां प्रमाणित तथ्य नहीं हैं।

केस आईडी: {case_id}
एफ.आई.आर. संख्या: {fir_number}

--------------------------------------------------------------------------------
1. जिला: {district}                    थाना: {police_station}
--------------------------------------------------------------------------------

2. घटना की तिथि एवं समय:
   (क) तिथि: {incident_date}
   (ख) समय: {incident_time}

3. रिपोर्ट की तिथि एवं समय:
   तिथि: {report_date}
   समय: {report_time}

4. सूचना का प्रकार: {info_type}

--------------------------------------------------------------------------------
                            शिकायतकर्ता का विवरण
--------------------------------------------------------------------------------

5. शिकायतकर्ता का नाम: {complainant_name}

6. पता: {complainant_address}

7. संपर्क नंबर: {contact_number}

--------------------------------------------------------------------------------
                            घटना का विवरण
--------------------------------------------------------------------------------

8. घटना स्थल:
   (क) थाने से दिशा एवं दूरी: {direction_from_ps}
   (ख) पता: {incident_location}
   (ग) बीट नंबर: {beat_no}

9. ज्ञात/संदिग्ध/अज्ञात अभियुक्त का विवरण:
   {accused_details}

10. अपराध का संक्षिप्त विवरण:

{incident_description}

--------------------------------------------------------------------------------
                    चोरी/संबंधित संपत्ति का विवरण
--------------------------------------------------------------------------------

11. संपत्ति का विवरण (यदि लागू हो):
{property_details}

--------------------------------------------------------------------------------
                            गवाहों का विवरण
--------------------------------------------------------------------------------

12. गवाह (यदि कोई हो):
{witness_details}

--------------------------------------------------------------------------------
                              घोषणा
--------------------------------------------------------------------------------

मैं घोषणा करता/करती हूं कि उपरोक्त जानकारी मेरी जानकारी और विश्वास के
अनुसार सत्य और सही है।

शिकायतकर्ता के हस्ताक्षर: ______________________

तिथि: ______________________

--------------------------------------------------------------------------------
                        केवल पुलिस उपयोग हेतु
--------------------------------------------------------------------------------

एफ.आई.आर. पंजीकरणकर्ता: {registering_officer}
पद: {officer_rank}
थाना: {police_station}

जांच अधिकारी: ______________________

की गई कार्रवाई: ______________________
(पंजीकरण अधिकारी द्वारा दर्ज की जाए)

अधिकारी के हस्ताक्षर: ______________________
तिथि: ______________________

================================================================================
                    केससिंक द्वारा निर्मित - एआई एफआईआर प्रणाली
                         {generation_timestamp}
================================================================================
"""

    def generate_fir_draft(
        self,
        case_id: str,
        entities: Dict[str, Any],
        language: str,
        additional_info: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Generate FIR draft from extracted entities.

        Args:
            case_id: Unique case identifier
            entities: Extracted entities from NER service
            language: Language code ('hi' or 'en')
            additional_info: Optional additional information

        Returns:
            str: Formatted FIR draft content
        """
        # Select template based on language
        template = self.hindi_template if language == 'hi' else self.english_template

        additional_info = additional_info or {}
        now = utc_now()

        # Values extracted from the complaint. They are source-grounded, but
        # their role (who is the complainant, which place is the place of
        # occurrence, ...) is not established, so they are shown as candidates.
        person_names = self._clean_list(entities.get('person_names'))
        locations = self._clean_list(entities.get('locations'))
        dates = self._clean_list(entities.get('dates'))
        incident = (entities.get('incident') or '').strip()

        # Each date/time value is read again from its own wording (the stored
        # list holds only the original text): its kind decides the field,
        # and its reading or review reason is shown beside it.
        readings = {d: normalize_temporal(d) for d in dates}
        time_values = [d for d in dates if self._is_time(d, readings[d])]
        date_values = [d for d in dates if d not in time_values]

        # A place fills the complainant's address or the place of occurrence
        # only when its context says which it is; it is never copied into
        # both just because it was extracted.
        roles = {loc: resolve_role(incident, loc) for loc in locations}
        residence = [loc for loc in locations if roles[loc] == RESIDENCE]
        occurrence = [loc for loc in locations if roles[loc] == OCCURRENCE]

        phone = self._extract_phone(incident)

        unavailable = self._get_default('unavailable', language)
        undetermined = self._get_default('undetermined', language)

        def provided(key: str) -> Optional[str]:
            """Value explicitly supplied with the request, or None."""
            value = str(additional_info.get(key) or '').strip()
            return value or None

        # Format values dict
        values = {
            'case_id': str(case_id)[:8].upper(),
            'legal_reference': self._legal_reference(language),
            'fir_number': unavailable,
            'district': provided('district') or unavailable,
            'police_station': provided('police_station') or unavailable,
            'incident_date': self._temporal_candidates(date_values, readings, language),
            'incident_time': self._temporal_candidates(time_values, readings, language),
            'report_date': unavailable,
            'report_time': unavailable,
            'info_type': unavailable,
            'complainant_name': provided('complainant_name') or self._candidates(person_names, language),
            'complainant_address': provided('complainant_address') or self._place_candidates(residence, locations, language),
            'contact_number': self._candidates([phone] if phone else [], language),
            'direction_from_ps': unavailable,
            'incident_location': self._place_candidates(occurrence, locations, language),
            'beat_no': unavailable,
            'accused_details': undetermined,
            'incident_description': incident or self._get_default('missing', language),
            # Property is not extracted automatically: pattern matching on the
            # statement misquoted amounts and matched unrelated words. The
            # statement itself is reproduced verbatim under item 10.
            'property_details': undetermined,
            'witness_details': undetermined,
            'registering_officer': unavailable,
            'officer_rank': unavailable,
            'generation_timestamp': format_utc_display(now)
        }

        # Fill template
        try:
            fir_content = template.format(**values)
        except KeyError as e:
            # Handle missing placeholders gracefully
            logger.warning("Missing FIR template placeholder (%s)", type(e).__name__)
            fir_content = template
            for key, value in values.items():
                fir_content = fir_content.replace('{' + key + '}', str(value))

        return fir_content

    def _get_default(self, key: str, language: str) -> str:
        """Get the explicit marker text for absent information."""
        defaults = {
            # Nothing was found in the complaint for this field
            'missing': {
                'en': '[Not found in complaint]',
                'hi': '[शिकायत में नहीं मिला]'
            },
            # Does not come from the complaint and was not provided
            'unavailable': {
                'en': '[Not available - to be entered by officer]',
                'hi': '[उपलब्ध नहीं - अधिकारी द्वारा भरा जाना है]'
            },
            # Candidate values exist in the complaint; not yet confirmed
            'unresolved': {
                'en': '[Unresolved - officer to confirm]',
                'hi': '[अपुष्ट - अधिकारी द्वारा पुष्टि आवश्यक]'
            },
            # May be in the complaint, but is not determined automatically
            'undetermined': {
                'en': '[Unresolved - not determined automatically; officer to record from statement]',
                'hi': '[अपुष्ट - स्वतः निर्धारित नहीं; अधिकारी बयान से दर्ज करें]'
            },
            # Places are mentioned, but none was identified for this field
            'place_role_undetermined': {
                'en': '[Unresolved - places are mentioned in the statement, but none was identified for this field; officer to confirm]',
                'hi': '[अपुष्ट - बयान में स्थान उल्लिखित हैं, पर इस प्रविष्टि के लिए कोई पहचाना नहीं गया; अधिकारी पुष्टि करें]'
            },
            # No legal provision has been configured for this deployment
            'legal_reference_unset': {
                'en': '[Legal provision - to be confirmed by officer]',
                'hi': '[विधिक प्रावधान - अधिकारी द्वारा पुष्टि की जानी है]'
            },
            'mentioned': {
                'en': 'Mentioned in statement:',
                'hi': 'बयान में उल्लिखित:'
            }
        }

        return defaults.get(key, {}).get(language, defaults.get(key, {}).get('en', '[N/A]'))

    def _legal_reference(self, language: str) -> str:
        """
        Legal provision printed under the title.

        The applicable legislation is a decision for the deploying authority:
        it is taken only from FIR_LEGAL_REFERENCE_EN / FIR_LEGAL_REFERENCE_HI.
        When not configured, no provision is assumed and an explicit marker
        is printed instead.
        """
        configured = settings.FIR_LEGAL_REFERENCE_HI if language == 'hi' else settings.FIR_LEGAL_REFERENCE_EN
        configured = (configured or '').strip()
        return configured or self._get_default('legal_reference_unset', language)

    def _clean_list(self, items: Any) -> list:
        """Strip and drop empty entries, keeping order and removing duplicates."""
        cleaned = []
        for item in items or []:
            text = str(item).strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    # Text shown beside a date/time value, per language. "{r}" is the reading.
    _READING_TEXT = {
        'read_as': {'en': 'read as {r}', 'hi': 'पढ़ा गया: {r}'},
        'year_not_stated': {'en': 'read as {r}; year not stated', 'hi': 'पढ़ा गया: {r}; वर्ष उल्लिखित नहीं'},
        'am_pm_not_stated': {
            'en': 'read as {r}; morning/evening not stated - officer to confirm',
            'hi': 'पढ़ा गया: {r}; सुबह/शाम स्पष्ट नहीं - अधिकारी पुष्टि करें',
        },
        'relative': {
            'en': 'relative date - not converted; officer to confirm',
            'hi': 'सापेक्ष तिथि - परिवर्तित नहीं; अधिकारी पुष्टि करें',
        },
        'day_month_order': {
            'en': 'day/month order unclear - officer to confirm',
            'hi': 'दिन/माह का क्रम अस्पष्ट - अधिकारी पुष्टि करें',
        },
        'two_digit_year': {
            'en': 'two-digit year - officer to confirm',
            'hi': 'दो अंकों का वर्ष - अधिकारी पुष्टि करें',
        },
        'invalid': {
            'en': 'could not be read as a valid date or time - officer to confirm',
            'hi': 'मान्य तिथि या समय के रूप में नहीं पढ़ा जा सका - अधिकारी पुष्टि करें',
        },
    }

    def _is_time(self, value: str, reading: Optional[Dict[str, Any]]) -> bool:
        """A time of day (by its reading; by its wording for unrecognised values)."""
        if reading is not None:
            return reading['kind'] == 'time'
        return self._looks_like_time(value)

    def _annotation(self, reading: Optional[Dict[str, Any]], language: str) -> Optional[str]:
        """
        The bracketed note shown after a date/time value: its normalized
        reading where that adds something (words, numeric dates), or why it
        was not converted. None when the value speaks for itself.
        """
        if reading is None or not reading.get('annotate'):
            return None
        review, parts = reading.get('review'), reading.get('reading')
        if parts and 'month' in parts:
            text = f"{parts['day']} {MONTH_NAMES[language if language in MONTH_NAMES else 'en'][parts['month'] - 1]}"
            if 'year' in parts:
                text += f" {parts['year']}"
        elif parts and 'hour' in parts:
            text = f"{parts['hour']:02d}:{parts['minute']:02d}" if review is None else f"{parts['hour']}:{parts['minute']:02d}"
        else:
            text = None
        key = review if review in self._READING_TEXT else ('read_as' if text else 'invalid')
        if key in ('read_as', 'year_not_stated', 'am_pm_not_stated') and text is None:
            key = 'invalid'
        template = self._READING_TEXT[key].get(language, self._READING_TEXT[key]['en'])
        return template.format(r=text)

    def _temporal_candidates(self, items: list, readings: Dict[str, Any], language: str) -> str:
        """Date/time candidates, each in its original wording with its note."""
        rendered = []
        for item in items:
            note = self._annotation(readings.get(item), language)
            rendered.append(f"{item} [{note}]" if note else item)
        return self._candidates(rendered, language)

    def _place_candidates(self, matching: list, all_places: list, language: str) -> str:
        """
        Places for one field (address or place of occurrence): those whose
        context identified them for it. When places were extracted but none
        for this field, say so; 'missing' only when no place was found.
        """
        if matching:
            return self._candidates(matching, language)
        if all_places:
            return self._get_default('place_role_undetermined', language)
        return self._get_default('missing', language)

    def _looks_like_time(self, value: str) -> bool:
        """True if an extracted date/time entry is a time of day."""
        lowered = value.lower()
        return ':' in value or 'बजे' in value or bool(re.search(r'\d\s*(?:am|pm)\b', lowered))

    def _candidates(self, items: list, language: str) -> str:
        """
        Render extracted values for a field whose role is not confirmed.
        No values -> 'missing' marker. Otherwise an 'unresolved' marker
        followed by every value mentioned in the complaint, unaltered.
        """
        if not items:
            return self._get_default('missing', language)
        return (
            f"{self._get_default('unresolved', language)} "
            f"{self._get_default('mentioned', language)} {'; '.join(items)}"
        )

    def _extract_phone(self, text: str) -> Optional[str]:
        """Extract phone number from text."""
        # Indian phone number patterns
        patterns = [
            r'\b(\d{10})\b',  # 10 digit
            r'\b(\d{5}\s*\d{5})\b',  # 5+5 digit
            r'\+91[\s-]*(\d{10})\b',  # With country code
        ]

        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1).replace(' ', '')

        return None


# Singleton instance
fir_service = FIRService()
