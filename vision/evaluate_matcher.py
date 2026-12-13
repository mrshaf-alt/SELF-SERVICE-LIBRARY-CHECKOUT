"""Evaluation script for the Group 5 book matcher (FusionMatcher / CLIP / OCR).

Produces the exact metrics required for the Group 5 report & demo:
    - Top-1 accuracy & Top-3 accuracy
    - Auto-accept rate, auto-accept precision, and false-accept count (silent mis-loans)
    - Flagged rate & how often the true book is inside Top-3 for 1-click staff confirmation
    - Threshold sweep (0.70 .. 0.90) to tune `match_threshold` scientifically
    - Latency (mean, median, p95 ms per crop)
    - Outputs: eval_summary.json, eval_predictions.csv, eval_failures.csv, confusion_pairs.csv

Two modes:
    1. Held-out test folder (recommended for final report):
        python vision/evaluate_matcher.py --index vision/matcher_index.npz --test /path/to/test_crops --out-dir eval_out

    2. Leave-one-photo-out on your 30-book reference folder (great for quick validation):
        python vision/evaluate_matcher.py --loo /path/to/reference_photos --out-dir eval_out
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

VISION_DIR = Path(__file__).resolve().parent
if str(VISION_DIR) not in sys.path:
    sys.path.insert(0, str(VISION_DIR))

import matcher as fm  # noqa: E402


def compute_metrics(
    records: list[dict[str, Any]],
    threshold: float = 0.80,
) -> dict[str, Any]:
    """Compute top-1, top-3, safety, latency, confusion pairs, and threshold sweep."""
    total = len(records)
    if total == 0:
        return {"total": 0}

    top1_hits = sum(1 for r in records if r["pred_copy"] == r["true_copy"])
    top3_hits = sum(1 for r in records if r["true_copy"] in r["top3_codes"])

    auto = [r for r in records if r["pred_copy"] and r["confidence"] >= threshold]
    auto_correct = sum(1 for r in auto if r["pred_copy"] == r["true_copy"])
    auto_wrong = len(auto) - auto_correct

    flagged = [r for r in records if not (r["pred_copy"] and r["confidence"] >= threshold)]
    flagged_top3 = sum(1 for r in flagged if r["true_copy"] in r["top3_codes"])

    latencies = [r["latency_ms"] for r in records if r.get("latency_ms") is not None]
    lat_sorted = sorted(latencies)
    p95_idx = min(len(lat_sorted) - 1, int(0.95 * len(lat_sorted))) if lat_sorted else 0

    methods = Counter(r.get("method") or "none" for r in records)
    confusions = Counter(
        (r["true_copy"], r["pred_copy"] or "NO_MATCH")
        for r in records
        if r["pred_copy"] != r["true_copy"]
    )

    sweep = []
    for t in (0.70, 0.75, 0.80, 0.85, 0.90):
        a = [r for r in records if r["pred_copy"] and r["confidence"] >= t]
        a_ok = sum(1 for r in a if r["pred_copy"] == r["true_copy"])
        sweep.append(
            {
                "threshold": t,
                "auto_accept_count": len(a),
                "auto_accept_rate": round(len(a) / total, 4),
                "auto_precision": round(a_ok / len(a), 4) if a else 1.0,
                "false_accepts": len(a) - a_ok,
            }
        )

    return {
        "total": total,
        "threshold": threshold,
        "top1_accuracy": round(top1_hits / total, 4),
        "top3_accuracy": round(top3_hits / total, 4),
        "auto_accept_count": len(auto),
        "auto_accept_rate": round(len(auto) / total, 4),
        "auto_precision": round(auto_correct / len(auto), 4) if auto else 1.0,
        "false_accept_count": auto_wrong,
        "flagged_count": len(flagged),
        "flagged_rate": round(len(flagged) / total, 4),
        "flagged_true_in_top3_rate": round(flagged_top3 / len(flagged), 4) if flagged else 1.0,
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 1) if latencies else 0.0,
            "median": round(statistics.median(latencies), 1) if latencies else 0.0,
            "p95": round(lat_sorted[p95_idx], 1) if lat_sorted else 0.0,
        },
        "methods": dict(methods),
        "top_confusions": [
            {"true_copy": k[0], "pred_copy": k[1], "count": v}
            for k, v in confusions.most_common(15)
        ],
        "threshold_sweep": sweep,
    }


def evaluate_held_out(
    test_folder: Path,
    matcher_obj: fm.FusionMatcher,
    lookup: fm.CatalogueLookup,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run matcher_obj on every labelled photo in test_folder."""
    photos, problems = fm.scan_reference_photos(test_folder, lookup=lookup)
    records: list[dict[str, Any]] = []
    for true_copy, path in photos:
        t0 = time.perf_counter()
        res = matcher_obj(path)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        top3 = res.get("top3", []) if res else []
        records.append(
            {
                "file": path.name,
                "path": str(path),
                "true_copy": true_copy,
                "pred_copy": res["copy_code"] if res else "",
                "confidence": res["confidence"] if res else 0.0,
                "method": res.get("method", "") if res else "none",
                "flag_reason": res.get("flag_reason", "") if res else "no_match",
                "top3_codes": [c for c, _ in top3],
                "top3_str": "; ".join(f"{c}:{s:.3f}" for c, s in top3),
                "latency_ms": round(elapsed_ms, 1),
            }
        )
    return records, problems


def evaluate_leave_one_out(
    ref_folder: Path,
    embedder: Any,
    lookup: fm.CatalogueLookup,
    config: fm.FusionConfig | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fast leave-one-photo-out CLIP evaluation across a multi-photo reference folder.
    Each photo is queried (at 0/90/180/270 deg) against all OTHER photos in the folder."""
    cfg = config or fm.FusionConfig()
    photos, problems = fm.scan_reference_photos(ref_folder, lookup=lookup)
    if len(photos) < 2:
        raise SystemExit("Need at least 2 labelled photos for leave-one-out evaluation.")

    # Embed upright gallery vectors once
    images = [fm.open_image(p) for _, p in photos]
    gallery_vecs = embedder(images).astype(np.float32)
    codes = np.array([c for c, _ in photos])

    records: list[dict[str, Any]] = []
    for idx, (true_copy, path) in enumerate(photos):
        # Skip if this is the ONLY photo of true_copy (impossible to match in LOO)
        if int(np.sum(codes == true_copy)) < 2:
            problems.append(f"{path.name}: skipped in LOO (only 1 photo for {true_copy})")
            continue
        t0 = time.perf_counter()
        img = images[idx]
        views = [img, img.rotate(90, expand=True), img.rotate(180, expand=True), img.rotate(270, expand=True)]
        q_vecs = embedder(views).astype(np.float32)

        mask = np.ones(len(photos), dtype=bool)
        mask[idx] = False
        sims_all = (q_vecs @ gallery_vecs[mask].T).max(axis=0)
        rem_codes = codes[mask]

        best: dict[str, float] = {}
        for code, val in zip(rem_codes.tolist(), sims_all.tolist()):
            best[code] = max(best.get(code, -1.0), float(val))

        cand_codes = list(best)
        sims = np.array([best[c] for c in cand_codes], dtype=np.float64)
        probs = np.exp(cfg.temperature * (sims - sims.max()))
        probs /= probs.sum()
        order = np.argsort(-probs)[:3]
        top3 = [[cand_codes[i], round(float(probs[i]), 3)] for i in order]
        top1_sim = float(sims[order[0]])
        margin = float(sims[order[0]] - sims[order[1]]) if len(order) > 1 else top1_sim
        conf = top3[0][1]
        flag_reason = ""
        if top1_sim < cfg.min_similarity:
            conf = min(conf, 0.5)
            flag_reason = "low_similarity"
        elif margin < cfg.min_margin:
            conf = min(conf, 0.75)
            flag_reason = "close_top2_margin"

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        records.append(
            {
                "file": path.name,
                "path": str(path),
                "true_copy": true_copy,
                "pred_copy": top3[0][0],
                "confidence": round(conf, 3),
                "method": "clip_loo",
                "flag_reason": flag_reason,
                "top3_codes": [c for c, _ in top3],
                "top3_str": "; ".join(f"{c}:{s:.3f}" for c, s in top3),
                "latency_ms": round(elapsed_ms, 1),
            }
        )
    return records, problems


def save_outputs(
    out_dir: Path,
    records: list[dict[str, Any]],
    summary: dict[str, Any],
    threshold: float,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "eval_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    fields = ["file", "true_copy", "pred_copy", "confidence", "method", "flag_reason", "top3_str", "latency_ms", "path"]
    with open(out_dir / "eval_predictions.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)

    failures = [
        r for r in records if r["pred_copy"] != r["true_copy"] or r["confidence"] < threshold
    ]
    with open(out_dir / "eval_failures.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(failures)

    with open(out_dir / "confusion_pairs.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["true_copy", "pred_copy", "count"])
        w.writeheader()
        w.writerows(summary.get("top_confusions", []))


def print_report(summary: dict[str, Any]) -> None:
    if summary.get("total", 0) == 0:
        print("No labelled photos were evaluated.")
        return
    print(f"Evaluated:          {summary['total']} photos")
    print(f"Top-1 accuracy:     {summary['top1_accuracy']:.1%}")
    print(f"Top-3 accuracy:     {summary['top3_accuracy']:.1%}")
    print(
        f"Auto-accepted (>={summary['threshold']:.0%}): {summary['auto_accept_count']}/{summary['total']} "
        f"({summary['auto_accept_rate']:.1%}) | precision: {summary['auto_precision']:.1%} "
        f"| false accepts: {summary['false_accept_count']}"
    )
    print(
        f"Flagged for staff:  {summary['flagged_count']}/{summary['total']} ({summary['flagged_rate']:.1%}) "
        f"| true book in top-3: {summary['flagged_true_in_top3_rate']:.1%}"
    )
    lat = summary["latency_ms"]
    print(f"Latency per crop:   mean {lat['mean']} ms | median {lat['median']} ms | p95 {lat['p95']} ms")
    print("\nThreshold sweep:")
    for row in summary["threshold_sweep"]:
        print(
            f"  >={row['threshold']:.2f}: auto {row['auto_accept_rate']:>5.1%} "
            f"({row['auto_accept_count']:>3}) | precision {row['auto_precision']:>5.1%} "
            f"| false accepts: {row['false_accepts']}"
        )
    if summary["top_confusions"]:
        print("\nTop confusions:")
        for c in summary["top_confusions"][:8]:
            print(f"  {c['true_copy']} -> {c['pred_copy']} ({c['count']}x)")


def main(argv: list[str] | None = None, embedder: Any = None, ocr_fn: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the Group 5 book matcher on real book photos.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", type=Path, help="Held-out test folder of labelled book photos/crops")
    mode.add_argument("--loo", type=Path, help="Reference folder for leave-one-photo-out CLIP evaluation")
    parser.add_argument("--index", type=Path, default=fm.DEFAULT_INDEX, help="Path to matcher_index.npz")
    parser.add_argument("--catalogue", type=Path, default=fm.CATALOGUE_CSV, help="Path to data/catalogue.csv")
    parser.add_argument("--threshold", type=float, default=0.80, help="Auto-accept threshold (default 0.80)")
    parser.add_argument("--no-ocr", action="store_true", help="Disable OCR tie-breaker during held-out eval")
    parser.add_argument("--gpu", action="store_true", help="Use GPU for EasyOCR")
    parser.add_argument("--out-dir", type=Path, default=Path("eval_out"), help="Folder for CSV/JSON outputs")
    args = parser.parse_args(argv)

    lookup = fm.CatalogueLookup(fm.load_catalogue_entries(args.catalogue))
    embedder = embedder or fm.ClipEmbedder()

    if args.loo:
        records, problems = evaluate_leave_one_out(args.loo, embedder, lookup)
    else:
        if not args.index.is_file():
            parser.error(f"Index not found at {args.index}. Build it first with matcher.py build.")
        if ocr_fn is None and not args.no_ocr:
            try:
                ocr_fn = fm.EasyOcrReader(gpu=args.gpu)
            except ImportError:
                ocr_fn = None
        m = fm.FusionMatcher(lookup, embedder=embedder, index=args.index, ocr_fn=ocr_fn)
        records, problems = evaluate_held_out(args.test, m, lookup)

    summary = compute_metrics(records, threshold=args.threshold)
    save_outputs(args.out_dir, records, summary, threshold=args.threshold)
    print_report(summary)
    if problems:
        print(f"\nSkipped {len(problems)} file(s) (first 5): {problems[:5]}")
    print(f"\nSaved reports to {args.out_dir}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
