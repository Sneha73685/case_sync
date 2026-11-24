# C3 ASR runtime benchmark (2026-11-23)

Faster-Whisper large-v3-turbo, int8 on CPU, is the only configuration that met
both conditions. It processed the 180-second clip in 72.8 s, under the 180 s
limit. Its output was complete and identical across repeated runs. Large-v3
missed the time limit (225.8 s). mlx-whisper turbo was fastest (14.9 s), but it
dropped sentences and gave different text on a second run. The decision is
recorded in [ADR-001](../../architecture/adr/001_asr_runtime.md).

This is a bounded runtime spike (accelerated plan, milestone C3), not the
formal ASR evaluation. Three real recordings and one synthetic clip, one run
each, plus one repeat of the synthetic clip.

## Setup

| Item | Value |
|---|---|
| Machine | Apple M5 (4 performance + 6 efficiency cores), 24 GB, macOS 27.2.1 |
| Script | `scripts/measure_asr.py`, environment `scripts/requirements-measure-asr.txt` (Python 3.12.13) |
| Isolation | One subprocess per configuration, Hugging Face Hub in offline mode (`HF_HUB_OFFLINE=1`), models loaded from the local cache by pinned commit |
| Input | Every clip converted to 16 kHz mono PCM16 first, as the CaseSync pipeline does |
| Order | The 180 s timing clip runs first in each configuration, so its time includes first-run overheads |
| Raw results | [`results.json`](results.json) (metrics), [`repeat_synthetic/results.json`](repeat_synthetic/results.json) |

| Configuration | Model (repository @ commit) | Weights | Decoding |
|---|---|---|---|
| `fw-large-v3-int8` | `Systran/faster-whisper-large-v3` @ `edaa852e` | 3.09 GB | faster-whisper 1.2.1, CTranslate2 4.9.1, int8, 4 threads, beam 5, VAD on |
| `fw-large-v3-turbo-int8` | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` @ `0a363e91` | 1.62 GB | same as above |
| `mlx-large-v3-turbo` | `mlx-community/whisper-large-v3-turbo` @ `a4aaeec0` | 1.61 GB | mlx-whisper 0.4.3, float16, Metal, greedy, no VAD |

All three used the blueprint E.4 settings: language forced, `task="transcribe"`,
`condition_on_previous_text=False`, `word_timestamps=True`. mlx-whisper 0.4.3
cannot use two of them. Beam search raises `NotImplementedError`, so it decodes
greedily, and it has no VAD option. These are engine limits, not choices made
for this test.

### Clips

| Clip | Condition | Routed as | Duration |
|---|---|---|---|
| `TIMING-180S` | CS-HI-005 + first 68.637 s of CS-HI-003, built in a temporary folder | hi | 180.000 s |
| `SYN-HI-LEKHA` | Synthetic Hindi, macOS Lekha voice, exact text known (`backend/tests/fixtures/asr/`) | hi | 123.307 s |
| `CS-HI-005` | Hindi (planned CS-HI-009) | hi | 111.363 s |
| `CS-HI-003` | Hinglish (planned CS-HG-009), declared mixed | hi | 78.275 s |
| `CS-HI-004` | English (planned CS-EN-009) | en | 68.522 s |

The plan asked for three clips of about 2 minutes each. The only consented
recordings for these three conditions are 69–111 s long, so they were used as
they are. The 180 s timing clip was built from two of them to test the plan's
3-minute condition directly. Each original was checked against its SHA-256
from `dataset_intake.md` before use.

**Privacy.** The real recordings were processed locally only, under the
participant sheet's local-only consent (Part B). Their transcripts are in
`~/CaseSync-ASR-Evaluation/results/asr_runtime_benchmark_2026-11-23/`, outside
the repository. This report and `results.json` contain only metrics and hashes
for them. Transcripts are committed only for the synthetic clip.

## Speed and memory

| Configuration | Load (s) | 180 s clip (s) | Load + 180 s clip (s) | Meets ≤ 180 s | RTF range | Peak footprint |
|---|---|---|---|---|---|---|
| Faster-Whisper large-v3 int8 | 2.33 | 225.75 | 228.08 | **No** | 0.55–1.25 | 3.50 GB |
| Faster-Whisper large-v3-turbo int8 | 1.02 | 72.81 | 73.83 | **Yes** | 0.24–0.54 | 2.17 GB |
| mlx-whisper large-v3-turbo | 0.27 | 14.92 | 15.19 | **Yes** | 0.04–0.16 | 6.05 GB |

Real-time factor (RTF) is transcription time divided by audio duration.

| Clip | large-v3 | turbo (CT2) | turbo (mlx) |
|---|---|---|---|
| TIMING-180S | 1.254 | 0.404 | 0.083 |
| SYN-HI-LEKHA | 1.114 | 0.539 | 0.103 |
| CS-HI-005 (Hindi) | 1.195 | 0.359 | 0.073 |
| CS-HI-003 (Hinglish) | 1.053 | 0.432 | 0.160 |
| CS-HI-004 (English) | 0.546 | 0.241 | 0.042 |

- **Load times were measured with the model files already in the OS file
  cache**, which is typical for a server that has run before. A first load
  after a reboot will take longer.
- **Peak footprint** is the macOS lifetime-maximum physical footprint of the
  worker process, the figure Activity Monitor shows. It includes Metal
  memory. For mlx, MLX's own peak allocation was 2.06 GB and max RSS 1.96 GB;
  the higher footprint includes Metal buffer caching. All three are well under
  the plan's 12 GB budget.
- **The longest allowed upload is 10 minutes.** At turbo's worst measured RTF
  (0.54), that would take about 5.4 minutes of background processing.

## Word timestamps and output checks

Every configuration returned word timestamps for every word on every clip.

| Check (all 15 clip runs) | Result |
|---|---|
| Segment starts monotonic, no overlaps | Yes in every run |
| All segments within the audio duration | Yes in every run |
| Empty segments | 0 |
| Arabic/Urdu-script characters | 0 |
| Repeated 3-gram (max count) | ≤ 2, so no repetition loops |
| Segments with no_speech_prob > 0.6 and avg_logprob < −1 | 0 |

## Hindi transcription quality

Only the synthetic clip has an exact reference. Its text is clean and evenly
paced, so these figures overstate accuracy on real complaints. They are
useful for comparing the configurations on identical input. They are not
evaluation evidence.

| Synthetic clip, 379 reference words | Words output | WER | CER | CER, nukta folded | Same text on repeat |
|---|---|---|---|---|---|
| large-v3 int8 | 247 | 46.8% | 38.2% | 37.3% | not repeated |
| turbo int8 (CT2) | 381 | **17.6%** | **6.4%** | **5.1%** | **Yes**, identical |
| turbo (mlx) | 304, then 224 on repeat | 34.8%, then 52.1% on repeat | 25.1%, then 44.9% on repeat | 24.1%, then 44.2% on repeat | **No** |

Normalisation: NFC, lower case, punctuation and symbols removed, whitespace
collapsed. "Nukta folded" also treats ज़/ज and फ़/फ as the same letter.

- **Large-v3 and mlx-turbo dropped whole sentences.** Each returned 30-second
  segments with about half the expected words, after which the text resumed
  mid-sentence. This is Whisper's long-form window skip. Voice activity
  detection (VAD) could not prevent it here: it found no pause in the
  synthetic speech long enough to split on (`duration_after_vad` = full
  length).
- **Turbo CT2's errors are at the spelling level**, not omissions:
  - nukta dropped (बाज़ार → बाजार);
  - ड़ written as र (लड़के → लर्के);
  - aspiration and retroflex errors (थाने → ठाने in large-v3; तेज़ी → टेजी);
  - number words written as digits (बीस → 20, पंद्रह हज़ार → 15,000).

  All output was Devanagari.
- **mlx output is not deterministic.** Running the same clip again gave a
  different, shorter text: 25.1% CER, then 44.9%. It decodes greedily and falls
  back to sampling at higher temperatures. A stored machine transcript should
  be reproducible.

**Real recordings (no gold transcripts yet; `ground-truth/` is empty).** These
are agreement and shape signals computed locally. They are not accuracy.

| Clip | Signal |
|---|---|
| CS-HI-005 Hindi | All three: about 218 words, 96% Devanagari, no long sparse segment. Engines agree closely: CER between engines 1.0% (turbo CT2 vs mlx), 6.8–7.0% (vs large-v3). |
| CS-HI-003 Hinglish | Unstable in every configuration. CER between engines is 20–51%. large-v3 and turbo CT2 each produce 3 segments that are wholly Latin script, mostly English dictionary words. This may be English speech or English output for Hindi speech; it can't be told without listening. Turbo CT2 has the fewest words (181, against 206–219) and one sparse 27 s segment, a possible omission. mlx has an 8 s gap. |
| CS-HI-004 English | All three agree: CER between engines 0.5–1.2%, entirely Latin script |

**Needs a person.** Someone on the project team should listen to CS-HI-003
against the three local transcripts. This benchmark does not judge Hinglish
quality, and the plan already expects it to be weak.

## Reproducing

```sh
uv venv --python 3.12 .asr-bench
VIRTUAL_ENV=.asr-bench uv pip install -r scripts/requirements-measure-asr.txt
.asr-bench/bin/python scripts/measure_asr.py --download     # once, with network
.asr-bench/bin/python -I scripts/measure_asr.py \
  --audio-root ~/CaseSync-ASR-Evaluation/incoming \
  --results-dir docs/asr-evaluation/asr_runtime_benchmark_2026-11-23 \
  --private-dir ~/CaseSync-ASR-Evaluation/results/asr_runtime_benchmark_2026-11-23
# synthetic repeat:
.asr-bench/bin/python -I scripts/measure_asr.py --synthetic-only \
  --configs fw-large-v3-turbo-int8,mlx-large-v3-turbo \
  --results-dir docs/asr-evaluation/asr_runtime_benchmark_2026-11-23/repeat_synthetic
```

`--synthetic-only` needs no real recordings. Times will vary from run to run:
turbo CT2's synthetic clip took 66.5 s, then 63.6 s.

## Limitations

- One run per clip. The synthetic clip was repeated once for the two turbo
  configurations. No timing variance study.
- Exact accuracy comes only from synthetic speech. There is no WER on real
  speech until ground-truth transcripts exist.
- Three real clips, one speaker each, 69–111 s rather than the planned 2 minutes.
- Load times were measured with a warm file cache.
- faster-whisper 1.2.1's own audio decoder does not work with PyAV 19 (see
  ADR-001). The script decodes the 16 kHz WAV itself, inside the timed region.
