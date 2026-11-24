# Synthetic Hindi ASR fixture

| File | What it is |
|---|---|
| `hi_synthetic_complaint.txt` | The exact text spoken: a fictional theft complaint in Hindi, Devanagari, 379 words. The expected transcript. |
| `hi_synthetic_complaint.wav` | That text spoken by the macOS `Lekha` (hi_IN) voice: 16 kHz, mono, PCM16, 123.307 s |

**This is synthetic test data, not evaluation evidence.** There is no real
speaker. Text-to-speech audio is clean, evenly paced and has no background noise,
so ASR accuracy on it overstates accuracy on real complaints. Use it to test
that the ASR path works (Devanagari output, timestamps, offsets, no crashes).
Do not use it to compare or report engine quality. Real-speaker recordings are
never committed as fixtures.

Everything in the text is invented: the names (सुनीता वर्मा, रमेश भाई), the
locality (शांति नगर) and the events.

## Provenance

| Item | Value |
|---|---|
| Generated with | `scripts/make_hindi_asr_fixture.sh` (`say -v Lekha`, default rate, then ffmpeg to 16 kHz mono PCM16, bit-exact) |
| macOS | 27.2.1 (26B131), Apple M5 |
| Date | 2026-11-23 |
| `hi_synthetic_complaint.wav` SHA-256 | `1d55c43ee7ad4207106a57d77b2a7df34f12c03a4d0f9ca31517a4b13442a815` |
| `hi_synthetic_complaint.txt` SHA-256 | `d852ff7facfa514034ecafa3d2658e3b4b39ee318afdebf30c1ebe839c6d1b3e` |

Regenerating it on the same macOS build gave a byte-identical file. A
different macOS speech engine may give different audio. If so, record the new
hash here and in `scripts/measure_asr.py` (`SYNTHETIC_CLIP`).

Tests that run a real ASR model on this file must stay opt-in (`@slow`). CI
does not download models.
