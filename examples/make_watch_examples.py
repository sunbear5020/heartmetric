"""Build the watch / R-R interval example files under ``examples/streams``.

The generated workbook mirrors the shape a real beat-to-beat export has: a
readme sheet, a title line and a device line above the header, then one row per
beat. Two sessions (forest morning, urban afternoon) are repeated on two days so
the file aggregates into four 5-minute epochs.

Run:  python3 examples/make_watch_examples.py
"""

from __future__ import annotations

import random
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
STREAMS = HERE / "streams"


def beats(seed: int, count: int, mean_ms: float, sd_ms: float, artifacts: dict[int, float]) -> list[float]:
    rng = random.Random(seed)
    values: list[float] = []
    previous = mean_ms
    for index in range(count):
        if index in artifacts:
            # A single ectopic / missed beat: the underlying rhythm continues.
            values.append(artifacts[index])
            continue
        # Mean-reverting beat series (an accumulating random walk would inflate SDNN).
        value = mean_ms + 0.6 * (previous - mean_ms) + rng.gauss(0.0, sd_ms)
        value = min(max(value, 650.0), 1150.0)
        values.append(round(value, 1))
        previous = value
    return values


def main() -> None:
    STREAMS.mkdir(parents=True, exist_ok=True)
    rows = []
    plan = [
        ("2026-05-06", "07:10", "S-01", "forest", 2026 + 1, 270, 1010.0, 22.0, {57: 250.0, 140: 1450.0}),
        ("2026-05-06", "16:40", "S-01", "urban", 2026 + 2, 270, 860.0, 18.0, {88: 2100.0}),
        ("2026-05-07", "07:08", "S-01", "forest", 2026 + 3, 270, 1025.0, 24.0, {66: 268.0}),
        ("2026-05-07", "16:38", "S-01", "urban", 2026 + 4, 270, 872.0, 20.0, {120: 1990.0}),
    ]
    for day, clock, subject, condition, seed, count, mean_ms, sd_ms, artifacts in plan:
        start = pd.Timestamp(f"{day} {clock}:00")
        intervals = beats(seed, count, mean_ms, sd_ms, artifacts)
        elapsed = 0.0
        for value in intervals:
            rows.append(
                {
                    "timestamp": (start + pd.Timedelta(seconds=elapsed)).isoformat(sep=" "),
                    "subject_id": subject,
                    "condition": condition,
                    "RRI (ms)": value,
                }
            )
            elapsed += value / 1000.0

    export = pd.DataFrame(rows)

    with pd.ExcelWriter(STREAMS / "watch_rri.xlsx", engine="openpyxl") as writer:
        readme = pd.DataFrame(
            [
                ["HEARTMETRIC sample — Apple Watch beat-to-beat export (synthetic)"],
                ["All values are generated for testing; no person was measured."],
                ["Sheet 'Beat to Beat' holds one row per heart beat."],
            ]
        )
        readme.to_excel(writer, sheet_name="Readme", index=False, header=False)
        # Two metadata lines sit above the real header, as in a device export.
        export.to_excel(writer, sheet_name="Beat to Beat", index=False, startrow=3)
        sheet = writer.sheets["Beat to Beat"]
        sheet["A1"] = "Apple Watch — Heart Rate Variability (beat-to-beat sample)"
        sheet["A2"] = "Subject: S-01 · Device: Apple Watch Series 9 · Timezone: Asia/Seoul"

    export.to_csv(STREAMS / "watch_rri.csv", index=False, encoding="utf-8-sig")

    # The cuff and the environment logger write on their own clocks.
    cuff = pd.DataFrame(
        [
            {"timestamp": "2026-05-06 07:22:00", "subject_id": "S-01", "condition": "forest", "sbp": 121, "dbp": 76},
            {"timestamp": "2026-05-06 16:52:00", "subject_id": "S-01", "condition": "urban", "sbp": 131, "dbp": 82},
            {"timestamp": "2026-05-07 07:20:00", "subject_id": "S-01", "condition": "forest", "sbp": 119, "dbp": 75},
            {"timestamp": "2026-05-07 16:50:00", "subject_id": "S-01", "condition": "urban", "sbp": 129, "dbp": 81},
        ]
    )
    cuff.to_csv(STREAMS / "watch_cuff.csv", index=False, encoding="utf-8-sig")

    environment = pd.DataFrame(
        [
            {"timestamp": "2026-05-06 07:12:00", "subject_id": "S-01", "condition": "forest", "pm25": 8, "temp_c": 18.4, "green_index": 0.86},
            {"timestamp": "2026-05-06 16:42:00", "subject_id": "S-01", "condition": "urban", "pm25": 27, "temp_c": 24.1, "green_index": 0.12},
            {"timestamp": "2026-05-07 07:10:00", "subject_id": "S-01", "condition": "forest", "pm25": 9, "temp_c": 17.9, "green_index": 0.88},
            {"timestamp": "2026-05-07 16:40:00", "subject_id": "S-01", "condition": "urban", "pm25": 24, "temp_c": 25.2, "green_index": 0.1},
        ]
    )
    environment.to_csv(STREAMS / "watch_environment.csv", index=False, encoding="utf-8-sig")

    print(f"wrote {len(export)} beats, {len(cuff)} cuff rows, {len(environment)} environment rows")


if __name__ == "__main__":
    main()
