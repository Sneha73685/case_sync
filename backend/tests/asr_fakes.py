"""
A fake ASR adapter for tests (C8): no model, no network, no audio decoding.

    install_fake_asr(monkeypatch)                      # default text
    install_fake_asr(monkeypatch, text="...")          # fixed text
    install_fake_asr(monkeypatch, transcribe=fn)       # async fn(path, language)

``fn`` may return an AsrTranscription, a text, or a dict with a "text" key
(the shape older tests used; only its text and duration are used). Raising an AsrError
from it simulates an engine failure. The fake's results are built by the
real services/asr/assembly.py, so they satisfy the adapter contract.
"""

import re
from typing import List, Optional

from services import asr
from services.asr.assembly import RawSegment, RawWord, assemble_transcription
from services.asr.base import AsrAdapter, AsrTranscription
from services.asr.errors import AsrModelUnavailableError

DEFAULT_TEXT = "My name is Asha Verma. It happened near Lakeview Market."
WORD_SECONDS = 0.3
FAKE_DECODING = {"task": "transcribe", "beam_size": 5, "condition_on_previous_text": False,
                 "vad_filter": True, "word_timestamps": True}


def _sentences(text: str) -> List[str]:
    parts = re.findall(r"[^.!?।]+[.!?।]*", text)
    return [part.strip() for part in parts if part.strip()] or [text.strip()]


def fake_transcription(text: str = DEFAULT_TEXT, language: str = "en",
                       duration: Optional[float] = None) -> AsrTranscription:
    """A valid transcription of ``text``: one segment per sentence, WORD_SECONDS per word."""
    raw, clock = [], 0.0
    for sentence in _sentences(text):
        words = []
        for token in sentence.split():
            words.append(RawWord(text=" " + token, start=clock, end=clock + WORD_SECONDS,
                                 probability=0.9))
            clock += WORD_SECONDS
        raw.append(RawSegment(text=" " + sentence, start=words[0].start, end=words[-1].end,
                              words=words, avg_logprob=-0.2, no_speech_prob=0.01,
                              compression_ratio=1.2))
    total = max(clock, duration or 0.0) or WORD_SECONDS
    return assemble_transcription(raw, duration_seconds=total, language=language, engine="fake",
                                  model="fake-asr", model_revision="fake-revision-1",
                                  decoding=FAKE_DECODING)


class FakeAsrAdapter(AsrAdapter):
    engine = "fake"

    def __init__(self, transcribe=None, text: str = DEFAULT_TEXT, ready: bool = True):
        self._transcribe = transcribe
        self.text = text
        self.ready = ready
        self.calls = []  # (audio path, language)

    def is_ready(self) -> bool:
        return self.ready

    def ensure_ready(self) -> None:
        if not self.ready:
            raise AsrModelUnavailableError()

    async def transcribe(self, audio_path: str, *, language: str) -> AsrTranscription:
        self.calls.append((audio_path, language))
        if self._transcribe is None:
            return fake_transcription(self.text, language)
        result = await self._transcribe(audio_path, language)
        if isinstance(result, AsrTranscription):
            return result
        if isinstance(result, dict):
            return fake_transcription(result["text"], language, duration=result.get("duration"))
        return fake_transcription(result, language)


def install_fake_asr(monkeypatch, transcribe=None, text: str = DEFAULT_TEXT,
                     ready: bool = True) -> FakeAsrAdapter:
    """Make services.asr.get_asr_adapter() return a fake for this test; returns it."""
    fake = FakeAsrAdapter(transcribe=transcribe, text=text, ready=ready)
    monkeypatch.setattr(asr, "get_asr_adapter", lambda: fake)
    return fake
