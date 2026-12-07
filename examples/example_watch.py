"""Watch-centred example — R-R intervals (xlsx) + morning cuff + environment.

Run from the repository root:

    python3 examples/example_watch.py

It loads the synthetic Apple-Watch-shaped workbook, aggregates its beats into
5-minute HRV epochs, joins the morning cuff and the environment logger by time,
and writes ``build/watch_report.xlsx`` / ``build/watch_report.md``.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from heartmetric_core import align_streams, analyze, exporter, loader  # noqa: E402
STREAMS = HERE / "streams"


def main() -> None:
    watch = loader.load_excel(STREAMS / "watch_rri.xlsx")
    summary = watch.rri or {}
    print(f"workbook: {watch.format} · rows {len(watch.frame)}")
    print(
        "RRI: unit {unit} · intervals {intervals} ({used} used) · artifacts {artifacts} "
        "({pct}%) · epochs {kept} ({skipped} skipped)".format(
            unit=summary.get("unit"),
            intervals=summary.get("intervals"),
            used=summary.get("intervals_used"),
            artifacts=summary.get("artifacts"),
            pct=summary.get("artifact_pct"),
            kept=summary.get("epochs_kept"),
            skipped=summary.get("epochs_skipped"),
        )
    )
    print(watch.frame[["timestamp", "condition", "hr", "rmssd", "sdnn", "pnn50"]].to_string(index=False))
    for warning in watch.warnings:
        print(f"  ! {warning}")

    aligned = align_streams(
        [
            ("watch_rri.xlsx", watch.frame),
            ("watch_cuff.csv", loader.load_file(STREAMS / "watch_cuff.csv").frame),
            ("watch_environment.csv", loader.load_file(STREAMS / "watch_environment.csv").frame),
        ],
        tolerance_minutes=30,
    )
    print("\nalignment:", aligned.report.to_dict()["match_rate_pct"], "% matched")

    bundle = analyze(aligned.frame, paired=True, alignment=aligned.report.to_dict())
    bundle["rri"] = summary
    bundle["meta"]["rri"] = {key: value for key, value in summary.items() if key != "rows"}
    out = HERE.parent / "build" / "watch_report.xlsx"
    path = exporter.save(bundle, out)
    exporter.to_markdown(bundle, out.with_suffix(".md"))
    print("saved:", path, "and", out.with_suffix(".md"))


if __name__ == "__main__":
    main()
