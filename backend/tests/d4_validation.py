"""
D4 platform validation harness (standalone; not collected by pytest).

Re-runs the D4 acceptance evidence on the current platform and records it:

* environment: Python, OS/architecture, ReportLab, uharfbuzz, fonts,
  extractor and renderer versions
* the 32-document corpus generated with the hooks (footer clock fixed), and
  with the pre-D4 unhooked renderer for comparison
* independent glyph/position/ToUnicode checks (tests/d4_pdf_tools.py)
* extraction matrix: pypdf, pdfminer.six, PDFium, PyMuPDF, Poppler
  (pdftotext), MuPDF (mutool) and Apple PDFKit, each where available
* pixel comparison with PDFium, Poppler and MuPDF at 100 dpi: ordinary
  documents must be identical; elsewhere every difference must start at or
  below the first broken long word on the page (or follow a reflowed page)
* performance: generation time, tracemalloc peak, RSS, allocator state over
  repeated generations

Isolation: like tests/conftest.py, every path (database URL, uploads, PDFs)
points into a fresh temporary folder and the working directory is that
folder, so the developer's .env, database, uploads and PDFs are never read.

    python tests/d4_validation.py --out /path/to/results [--poppler-bin DIR]
        [--mutool PATH] [--pdfkit] [--perf-runs 21]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
CASE_ID = "11111111-2222-3333-4444-555555555555"
CLOCK = datetime(2026, 1, 15, 9, 30, 0)
PERF_DOCS = ["core", "en_mixed", "pagebreak_8", "para_boundary", "pbsweep_08", "clusters",
             "page_long_word"]
PDFKIT_SWIFT = """
import Foundation
import PDFKit
let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let doc = PDFDocument(url: url) else { exit(2) }
FileHandle.standardOutput.write((doc.string ?? "").data(using: .utf8)!)
"""


def isolate():
    root = Path(tempfile.mkdtemp(prefix="casesync-d4-validation-"))
    os.environ["DEEPGRAM_API_KEY"] = ""
    os.environ["DATABASE_URL"] = f"sqlite:///{root / 'unused.db'}"
    os.environ["UPLOAD_DIR"] = str(root / "uploads")
    os.environ["PDF_OUTPUT_DIR"] = str(root / "pdfs")
    os.environ.pop("DEBUG", None)
    os.chdir(root)
    sys.path.insert(0, str(BACKEND))
    sys.path.insert(0, str(HERE))
    return root


def version_of(dist):
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(dist)
    except PackageNotFoundError:
        return None


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, timeout=600, **kw)


# ---------------------------------------------------------------- extractors

def extractors(args, workdir):
    out = {}
    out["pypdf"] = lambda data, path: "\n".join(
        p.extract_text() for p in __import__("pypdf").PdfReader(io.BytesIO(data)).pages)

    def pdfminer(data, path):
        from pdfminer.high_level import extract_text
        return extract_text(io.BytesIO(data))
    out["pdfminer.six"] = pdfminer

    def pdfium(data, path):
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(data)
        try:
            return "\n".join(page.get_textpage().get_text_range() for page in doc)
        finally:
            doc.close()
    out["PDFium (pypdfium2)"] = pdfium

    try:
        import pymupdf

        def mupdf_py(data, path):
            doc = pymupdf.open(stream=data, filetype="pdf")
            try:
                return "\n".join(page.get_text() for page in doc)
            finally:
                doc.close()
        out["PyMuPDF"] = mupdf_py
    except ImportError:
        pass

    pdftotext = shutil.which("pdftotext", path=args.poppler_bin) if args.poppler_bin else shutil.which("pdftotext")
    if pdftotext:
        out["Poppler pdftotext"] = lambda data, path: run(
            [pdftotext, "-enc", "UTF-8", str(path), "-"]).stdout.decode("utf-8")
    mutool = args.mutool or shutil.which("mutool")
    if mutool:
        out["MuPDF mutool"] = lambda data, path: run(
            [mutool, "draw", "-q", "-F", "txt", "-o", "-", str(path)]).stdout.decode("utf-8")
    if args.pdfkit and sys.platform == "darwin" and shutil.which("swiftc"):
        src = workdir / "pdfkit_text.swift"
        exe = workdir / "pdfkit_text"
        src.write_text(PDFKIT_SWIFT)
        if run(["swiftc", "-O", str(src), "-o", str(exe)]).returncode == 0:
            out["Apple PDFKit"] = lambda data, path: run([str(exe), str(path)]).stdout.decode("utf-8")
    return out, pdftotext, mutool


def tool_versions(pdftotext, mutool):
    v = {}
    if pdftotext:
        v["poppler"] = run([pdftotext, "-v"]).stderr.decode().splitlines()[0]
    if mutool:
        p = run([mutool, "-v"])
        v["mutool"] = (p.stderr or p.stdout).decode().splitlines()[0]
    try:
        import pypdfium2.version as pv
        v["pdfium"] = str(pv.PDFIUM_INFO)
    except Exception:
        pass
    try:
        import pymupdf
        v["pymupdf_mupdf"] = pymupdf.mupdf_version
    except Exception:
        pass
    if sys.platform == "darwin":
        v["macos"] = platform.mac_ver()[0]
    return v


# ---------------------------------------------------------------- renderers

def renderers(pdftotext, mutool, workdir):
    import numpy as np
    from PIL import Image
    import d4_pdf_tools as tools
    out = {"PDFium": lambda data, path: tools.render_pdfium(data)}
    if pdftotext:
        pdftoppm = str(Path(pdftotext).with_name("pdftoppm"))
        if Path(pdftoppm).exists():
            def poppler(data, path):
                prefix = workdir / ("pp_" + hashlib.sha1(data).hexdigest()[:12])
                run([pdftoppm, "-gray", "-r", "100", str(path), str(prefix)])
                files = sorted(workdir.glob(prefix.name + "-*.pgm"),
                               key=lambda p: int(p.stem.rsplit("-", 1)[1]))
                imgs = [np.asarray(Image.open(f).convert("L")) for f in files]
                for f in files:
                    f.unlink()
                return imgs
            out["Poppler"] = poppler
    if mutool:
        def mupdf(data, path):
            prefix = workdir / ("mu_" + hashlib.sha1(data).hexdigest()[:12])
            run([mutool, "draw", "-q", "-r", "100", "-c", "gray", "-o", f"{prefix}-%d.png", str(path)])
            files = sorted(workdir.glob(prefix.name + "-*.png"),
                           key=lambda p: int(p.stem.rsplit("-", 1)[1]))
            imgs = [np.asarray(Image.open(f).convert("L")) for f in files]
            for f in files:
                f.unlink()
            return imgs
        out["MuPDF"] = mupdf
    return out


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--poppler-bin")
    ap.add_argument("--mutool")
    ap.add_argument("--pdfkit", action="store_true")
    ap.add_argument("--perf-runs", type=int, default=21)
    ap.add_argument("--repeat", type=int, default=200)
    args = ap.parse_args()
    out_dir = Path(args.out).resolve()
    (out_dir / "hooked").mkdir(parents=True, exist_ok=True)
    (out_dir / "unhooked").mkdir(parents=True, exist_ok=True)
    isolate()

    import reportlab
    import uharfbuzz
    from fontTools.ttLib import TTFont
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.pdfbase import ttfonts
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from reportlab.platypus import paragraph as rl_paragraph
    import services.pdf_service  # noqa: F401  (installs the hooks)
    ps = sys.modules["services.pdf_service"]
    from services import pdf_layout_compat as compat
    import d4_pdf_tools as tools
    from contextlib import contextmanager, nullcontext

    ps.utc_now = lambda: CLOCK
    svc = ps.pdf_service
    assert svc.readiness_problem() is None, svc.readiness_problem()
    corpus = json.loads(tools.FIXTURE.read_text(encoding="utf-8"))["documents"]
    workdir = Path(tempfile.mkdtemp(prefix="d4-work-"))

    report = {"environment": {
        "python": sys.version.split()[0], "implementation": platform.python_implementation(),
        "os": platform.platform(), "machine": platform.machine(),
        "reportlab": reportlab.Version, "uharfbuzz": uharfbuzz.__version__,
        "harfbuzz": getattr(uharfbuzz, "__harfbuzz_version__", None),
        "packages": {d: version_of(d) for d in ("pypdf", "pdfminer.six", "pypdfium2", "pymupdf",
                                                  "fonttools", "numpy", "pillow")},
        "fonts": {},
    }}
    for face, path in tools.FONT_FILES.items():
        names = TTFont(str(path))["name"]
        report["environment"]["fonts"][path.name] = {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "version": str(names.getDebugName(5)),
        }

    # ------------------------------------------------ generation
    def paragraphs(doc):
        els = svc._build_pdf_elements(doc["fir_content"], CASE_ID, doc["language"])
        return [(e.text, e.style.name) for e in els if isinstance(e, Paragraph)]

    stats_holder = {}
    real_ctx = compat.document_context

    @contextmanager
    def ctx_spy(*a, **k):
        with real_ctx(*a, **k) as ctx:
            yield ctx
            stats_holder["stats"] = dict(ctx.stats)

    compat.document_context = ctx_spy

    def generate(doc):
        path = Path(svc.generate_pdf(doc["fir_content"], CASE_ID, doc["language"]))
        try:
            return path.read_bytes()
        finally:
            path.unlink()

    originals = dict(compat._installation.originals)

    @contextmanager
    def unhooked_renderer():
        """Pre-D4 state: stock ReportLab with only the CaseSync binding."""
        compat.uninstall_for_tests()
        try:
            rl_paragraph.shapeFragWord = ps.CASESYNC_SHAPE_FRAG_WORD
            yield
        finally:
            compat.uninstall_for_tests()
            rl_paragraph.shapeFragWord = originals[compat._ATTR_SHAPE]
            rl_paragraph._splitFragWord = originals[compat._ATTR_SPLIT]
            ttfonts.makeToUnicodeCMap = originals[compat._ATTR_CMAP]
            compat.install(ps.CASESYNC_SHAPE_FRAG_WORD)

    def build_unhooked(doc):
        """Same page setup and elements as generate_pdf (call inside unhooked_renderer)."""
        buf = io.BytesIO()
        SimpleDocTemplate(buf, pagesize=A4, rightMargin=1 * cm, leftMargin=1 * cm,
                          topMargin=1.5 * cm, bottomMargin=1.5 * cm).build(
            svc._build_pdf_elements(doc["fir_content"], CASE_ID, doc["language"]),
            onFirstPage=svc._add_header_footer, onLaterPages=svc._add_header_footer)
        return buf.getvalue()

    def generate_unhooked(doc):
        with unhooked_renderer():
            return build_unhooked(doc)

    hooked, unhooked, gen = {}, {}, {}
    for name, doc in corpus.items():
        try:
            hooked[name] = generate(doc)
            (out_dir / "hooked" / f"{name}.pdf").write_bytes(hooked[name])
            gen[name] = {"hooked": "ok", "stats": stats_holder.pop("stats")}
        except Exception as exc:
            gen[name] = {"hooked": type(exc).__name__ + ":" + getattr(type(exc), "reason", "")}
        try:
            unhooked[name] = generate_unhooked(doc)
            (out_dir / "unhooked" / f"{name}.pdf").write_bytes(unhooked[name])
            gen[name]["unhooked"] = "ok"
        except Exception as exc:
            gen[name]["unhooked"] = type(exc).__name__
    compat.verify_installed()
    report["generation"] = {
        "hooked_ok": sum(1 for g in gen.values() if g["hooked"] == "ok"),
        "unhooked_ok": sum(1 for g in gen.values() if g.get("unhooked") == "ok"),
        "unhooked_failures": sorted({g["unhooked"] for g in gen.values() if g.get("unhooked") != "ok"}),
        "documents": len(corpus),
        "characters": sum(len(d["fir_content"]) for d in corpus.values()),
        "split_stats": {k: sum(g["stats"][k] for g in gen.values() if "stats" in g)
                        for k in next(g["stats"] for g in gen.values() if "stats" in g)},
    }
    print("generation", report["generation"])

    # ------------------------------------------------ independent checks
    mukta = tools.MuktaGlyphs()
    totals, per_doc, cmaps, starts = {}, {}, {}, {}
    for name, data in hooked.items():
        rep, cmap = tools.check_glyphs(data, tools.expected_tokens(paragraphs(corpus[name])), mukta)
        d = {k: v for k, v in rep.__dict__.items()
             if k not in ("break_positions", "broken_token_starts", "structure_errors")}
        d["structure_errors"] = len(rep.structure_errors)
        d["errors"] = rep.errors
        per_doc[name] = d
        cmaps[name] = cmap
        starts[name] = rep.broken_token_starts
        for k, v in d.items():
            totals[k] = totals.get(k, 0) + v
    actual_text = sum(tools.actual_text_count(tools.read_pdf(d)[1]) for d in hooked.values())
    report["independent_check"] = {
        "documents_fully_correct": sum(1 for d in per_doc.values() if d["errors"] == 0),
        "totals": totals,
        "tounicode": {k: sum(c[k] for c in cmaps.values()) for k in next(iter(cmaps.values()))
                      if k != "max_block"},
        "tounicode_max_block": max(c["max_block"] for c in cmaps.values()),
        "actual_text": actual_text,
        "per_document_errors": {n: d["errors"] for n, d in per_doc.items()},
    }
    self_check = {}
    for name in ("core", "en_mixed"):
        if name in unhooked:
            rep, _ = tools.check_glyphs(unhooked[name], tools.expected_tokens(paragraphs(corpus[name])), mukta)
            self_check[name] = {"pairs": rep.pairs, "with_offsets": rep.pairs_with_offsets,
                                "position_or_glyph_errors": rep.glyph_mismatch + rep.advance_errors
                                + rep.baseline_errors}
    report["independent_check"]["unhooked_self_check"] = self_check
    print("independent", report["independent_check"]["documents_fully_correct"], totals.get("errors"))

    # ------------------------------------------------ extraction
    engines, pdftotext, mutool = extractors(args, workdir)
    report["environment"]["tools"] = tool_versions(pdftotext, mutool)
    matrix = {}
    for engine, fn in engines.items():
        agg = {"exact_docs": 0, "docs": 0, "expected_chars": 0, "matched_chars": 0, "missing": 0,
               "reordered": 0, "extra": 0, "pua": 0, "dotted": 0, "token_total": 0,
               "token_matched": 0, "whitespace_diffs": 0, "other_diffs": 0, "errors": 0}
        for name, data in hooked.items():
            path = out_dir / "hooked" / f"{name}.pdf"
            try:
                text = fn(data, path)
            except Exception as exc:
                agg["errors"] += 1
                continue
            exp = tools.expected_text(paragraphs(corpus[name]))
            r = tools.compare_extraction(exp, text)
            n_exp = len("".join(exp.split()))
            n_tok = len(exp.split())
            agg["docs"] += 1
            agg["exact_docs"] += r.exact
            agg["expected_chars"] += n_exp
            agg["matched_chars"] += round(r.accuracy * n_exp)
            agg["token_total"] += n_tok
            agg["token_matched"] += round(r.token_accuracy * n_tok)
            for k in ("missing", "reordered", "extra", "pua", "dotted", "whitespace_diffs", "other_diffs"):
                agg[k] += getattr(r, k)
        agg["codepoint_accuracy"] = round(agg["matched_chars"] / max(1, agg["expected_chars"]), 5)
        agg["token_accuracy"] = round(agg["token_matched"] / max(1, agg["token_total"]), 4)
        matrix[engine] = agg
        print("extract", engine, agg["exact_docs"], agg["codepoint_accuracy"], agg["missing"],
              agg["reordered"], agg["extra"], agg["pua"], agg["dotted"])
    report["extraction"] = matrix

    # ------------------------------------------------ pixels
    rends = renderers(pdftotext, mutool, workdir)
    visual = {}
    page_counts = {}
    for rname, render in rends.items():
        v = {"ordinary_identical": {}, "pages_compared": 0, "pages_differing": 0,
             "diff_above_first_long_word": 0, "explained_by_reflow": 0, "explained_by_long_word": 0}
        for name, data in hooked.items():
            imgs = render(data, out_dir / "hooked" / f"{name}.pdf")
            page_counts.setdefault(name, {})[rname] = len(imgs)
            if name not in unhooked:
                continue
            ref = render(unhooked[name], out_dir / "unhooked" / f"{name}.pdf")
            prev_differed = False
            identical = len(imgs) == len(ref)
            for i, (a, b) in enumerate(zip(imgs, ref), start=1):
                v["pages_compared"] += 1
                count, first_row = tools.pixel_diff(a, b)
                if count == 0:
                    prev_differed = False
                    continue
                identical = False
                v["pages_differing"] += 1
                long_rows = [(842 - (bl + 1.25 * size)) * 100 / 72
                             for page, bl, size in starts.get(name, []) if page == i]
                if long_rows and first_row is not None and first_row >= min(long_rows) - 1:
                    v["explained_by_long_word"] += 1
                elif prev_differed:
                    v["explained_by_reflow"] += 1
                else:
                    v["diff_above_first_long_word"] += 1
                prev_differed = True
            if name in ("core", "en_mixed"):
                v["ordinary_identical"][name] = identical
        visual[rname] = v
        print("visual", rname, v)
    agree = all(len(set(c.values())) == 1 for c in page_counts.values())
    report["visual"] = {"renderers": visual, "page_counts_agree": agree,
                        "page_counts": {n: next(iter(c.values())) for n, c in page_counts.items()}}

    # ------------------------------------------------ performance
    import tracemalloc
    try:
        import resource
        rss = lambda: resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # noqa: E731
    except ImportError:
        rss = lambda: None  # noqa: E731
    compat.document_context = real_ctx
    perf = {}
    for name in PERF_DOCS:
        doc = corpus[name]
        row = {}
        for variant, fn, scope in (("hooked", generate, nullcontext),
                                   ("unhooked", build_unhooked, unhooked_renderer)):
            if variant == "unhooked" and name not in unhooked:
                row[variant] = None
                continue
            times = []
            with scope():          # variant switched once; only builds are timed
                for i in range(args.perf_runs + 1):
                    t0 = time.perf_counter()
                    data = fn(doc)
                    dt = time.perf_counter() - t0
                    if i:
                        times.append(dt)
                tracemalloc.start()
                fn(doc)
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
            times.sort()
            row[variant] = {"median_ms": round(1000 * times[len(times) // 2], 2),
                            "min_ms": round(1000 * times[0], 2),
                            "size_kb": round(len(data) / 1024, 1),
                            "peak_mb": round(peak / 1e6, 2)}
        perf[name] = row
        print("perf", name, row)
    face_sizes = lambda: [(len(f.face.charToGlyph), len(f.face.charWidths))  # noqa: E731
                          for f in (ps.pdfmetrics.getFont(ps.FONT_REGULAR),
                                    ps.pdfmetrics.getFont(ps.FONT_BOLD))]
    generate(corpus["clusters_new"])
    before_sizes, before_rss = face_sizes(), rss()
    tracemalloc.start()
    generate(corpus["clusters_new"])
    t_first = tracemalloc.get_traced_memory()[0]
    for _ in range(args.repeat):
        generate(corpus["para_boundary"])
        generate(corpus["clusters_new"])
    t_last = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    private_left = sum(1 for f in (ps.pdfmetrics.getFont(ps.FONT_REGULAR), ps.pdfmetrics.getFont(ps.FONT_BOLD))
                       for k in f.face.charToGlyph if k >= compat.PRIVATE_CODE_FIRST)
    report["performance"] = {
        "runs_per_variant": args.perf_runs, "documents": perf,
        "repeat_generations": 2 * args.repeat,
        "face_dict_sizes_before_after": [before_sizes, face_sizes()],
        "private_codes_left_registered": private_left,
        "traced_memory_growth_bytes": t_last - t_first,
        "max_rss": [before_rss, rss()],
        "max_rss_unit": "bytes" if sys.platform == "darwin" else "KiB",
    }
    print("growth", report["performance"]["face_dict_sizes_before_after"], private_left, t_last - t_first)
    (out_dir / "d4_validation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print("written", out_dir / "d4_validation.json")


if __name__ == "__main__":
    main()
