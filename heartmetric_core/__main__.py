"""Command line entry point: ``python -m heartmetric_core``.

    python -m heartmetric_core --demo -o report.xlsx
    python -m heartmetric_core -i bp.csv -i oura.json -i env.csv --merge --tolerance-minutes 30 -o report.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import SCHEMA_VERSION, __version__, exporter, loader, pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="heartmetric",
        description="HEARTMETRIC Core — align and analyse cuff BP + wearable HR/HRV + environment exposure.",
    )
    parser.add_argument("--version", action="version", version=f"HEARTMETRIC {__version__} (bundle schema {SCHEMA_VERSION})")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--input",
        "-i",
        action="append",
        help="CSV / TSV / JSON / Apple Health XML file. Repeat it (or add --merge) to combine streams.",
    )
    source.add_argument("--demo", action="store_true", help="use the bundled synthetic 14-day series")
    source.add_argument(
        "--demo-streams",
        action="store_true",
        help="split the demo into BP / wearable / environment files and align them again",
    )
    source.add_argument(
        "--demo-overnight",
        action="store_true",
        help="split the demo into a nightly wearable file and a morning cuff file and join them with "
        "the overnight_morning preset",
    )
    parser.add_argument("--out", "-o", default="heartmetric_report.xlsx", help="output .xlsx / .csv / .json / .md")
    parser.add_argument("--condition", default=None, help="label every row of the input with this condition")
    parser.add_argument(
        "--conditions",
        default=None,
        help="comma-separated condition per --input, e.g. 'forest,,' (empty keeps the file's own labels)",
    )
    parser.add_argument("--group-a", default="forest", help="condition compared as 'a' (default: forest)")
    parser.add_argument("--group-b", default="urban", help="condition compared as 'b' (default: urban)")
    parser.add_argument("--paired", action="store_true", help="use a paired comparison")
    parser.add_argument(
        "--paired-by",
        choices=["auto", "subject", "row"],
        default="auto",
        help="pair by subject_id when present (auto), by subject only, or by observation order (row)",
    )
    parser.add_argument(
        "--merge",
        action="store_true",
        help="align several --input files into one table (implied when --input is given more than once)",
    )
    parser.add_argument(
        "--tolerance-minutes",
        type=float,
        default=30.0,
        help="maximum time difference for joining two streams (default: 30)",
    )
    parser.add_argument(
        "--align-mode",
        choices=["tolerance", "daily", "overnight_morning"],
        default="tolerance",
        help="join single measurements by time proximity, aggregate per subject and day first, or "
        "anchor on a morning cuff and look back over the night",
    )
    parser.add_argument(
        "--overnight-lookback-hours",
        type=float,
        default=14.0,
        help="with --align-mode overnight_morning, how far back from the morning cuff the night may reach (default: 14)",
    )
    parser.add_argument(
        "--morning-window",
        default="5-12",
        help="with --align-mode overnight_morning, cuff hours that become anchors, e.g. '5-12' (end exclusive)",
    )
    parser.add_argument(
        "--anchor",
        choices=["bp", "wearable", "environment"],
        default=None,
        help="stream whose rows become the output rows (default: bp when present)",
    )
    parser.add_argument("--night-start", type=int, default=22)
    parser.add_argument("--night-end", type=int, default=6)
    parser.add_argument(
        "--bootstrap",
        type=int,
        default=0,
        metavar="B",
        help="parametric bootstrap for the primary fixed effect (0 = off; 500 is a reasonable B)",
    )
    parser.add_argument(
        "--bootstrap-model",
        choices=["random_intercept", "random_slope"],
        default="random_intercept",
        help="model refitted in each bootstrap replicate (default: random_intercept)",
    )
    parser.add_argument(
        "--plots-dir",
        default=None,
        metavar="DIR",
        help="write publication figures (per-subject forest, condition trajectories) into DIR",
    )
    parser.add_argument(
        "--plot-format",
        default="svg,png",
        help="comma-separated figure formats (svg, png; default: svg,png)",
    )
    parser.add_argument(
        "--plot-dpi",
        type=int,
        default=600,
        help="PNG resolution for figures (default: 600)",
    )
    parser.add_argument(
        "--figures-strict",
        action="store_true",
        help="fail instead of skipping a figure whose input is missing",
    )
    return parser


def _print_bundle(bundle: dict) -> None:
    quality = bundle["quality"]
    summary = bundle["summary"]
    print(f"rows: {quality['rows_out']} / {quality['rows_in']} · conditions: {quality['conditions']}")
    alignment = bundle.get("alignment") or (bundle.get("meta") or {}).get("alignment")
    if alignment:
        print(
            f"aligned: {alignment['mode']} · tolerance {alignment['tolerance_minutes']} min · "
            f"anchor matched {alignment['anchors_matched']}/{alignment['anchors']} ({alignment['match_rate_pct']}%)"
        )
        for stream in alignment.get("streams", []):
            print(
                f"  {stream['name']} ({stream['role']}): {stream['matched_rows']}/{stream['rows']} rows joined, "
                f"{stream['unmatched_rows']} unmatched"
            )
        if alignment.get("mode") == "overnight_morning":
            lag = alignment.get("lag_minutes") or {}
            print(
                f"  overnight preset: morning window {alignment.get('morning_window')}, look-back "
                f"{alignment.get('overnight_lookback_hours')} h, lag median {lag.get('median')} min (n={lag.get('n')})"
            )
            for reason, count in (alignment.get("unmatched_reasons") or {}).items():
                print(f"  unmatched {reason}: {count}")
        gap = bundle.get("timeline_gap_map") or {}
        summary = gap.get("summary") or {}
        if summary.get("cells"):
            print(
                f"  gap map: {summary['dates']} days × {summary['streams']} streams · matched {summary['cells_matched']} · "
                f"partial {summary['cells_partial']} · unmatched {summary['cells_unmatched']} · missing {summary['cells_missing']}"
            )
    if summary.get("sbp") is not None:
        print(f"mean SBP/DBP: {summary.get('sbp')} / {summary.get('dbp')} mmHg · MAP {summary.get('map')} · PP {summary.get('pp')}")
    if (summary.get("hrv_recovery") or {}).get("available"):
        recovery = summary["hrv_recovery"]
        print(f"HRV recovery index: {recovery['index']} ({recovery['band']}, baseline {recovery['baseline']})")
    if (summary.get("dipping") or {}).get("available"):
        dipping = summary["dipping"]
        print(f"nocturnal dipping: {dipping['dipping_pct']}% ({dipping['category']})")
    if (summary.get("stress_index") or {}).get("available"):
        stress = summary["stress_index"]
        print(f"environmental stress index: {stress['index']} ({stress['band']})")
    for row in bundle.get("comparison", []):
        p_value = row.get("p_value")
        if p_value is None:
            p_text = "p=—"
        elif p_value < 0.0001:
            p_text = "p<0.0001"
        else:
            p_text = f"p={p_value:.4f}"
        dz = row.get("cohens_dz")
        dz_text = f", d_z={dz}" if dz is not None else ""
        perm = row.get("permutation_p")
        perm_text = f", perm p={perm}" if perm is not None else ""
        q_bh = row.get("q_value_bh")
        holm = row.get("p_holm")
        adjusted = ""
        if q_bh is not None or holm is not None:
            adjusted = f", q(BH)={q_bh}, p(Holm)={holm}"
        print(
            f"  {row['metric']:>5}: {row['mean_a']} vs {row['mean_b']} "
            f"(Δ {row['diff']}, d={row['cohens_d']}{dz_text}, {p_text}{perm_text}{adjusted}, by {row.get('paired_by')})"
        )
    mixed_block = bundle.get("mixed_effects") or {}
    if mixed_block.get("available"):
        print(
            f"mixed model (1|subject): {len(mixed_block.get('models') or [])} models · "
            f"n={mixed_block.get('n_obs')} / {mixed_block.get('n_subjects')} subjects"
        )
        for model in mixed_block.get("models") or []:
            terms = [term for term in model.get("terms") or [] if term.get("term") != "(Intercept)"]
            if not terms:
                continue
            term = terms[0]
            p_text = "p=—"
            if term.get("p_value") is not None:
                p_text = "p<0.0001" if term["p_value"] < 0.0001 else f"p={term['p_value']:.4f}"
            print(
                f"  {model['outcome']:>5} ~ {model['predictor']:<12} {term['term']:<22} "
                f"β={term['beta']:.3f} SE={term['se']:.3f} {p_text} · "
                f"ICC={model['icc']:.3f} R²m={model['r2_marginal']:.3f} R²c={model['r2_conditional']:.3f}"
            )
        for block in bundle.get("subject_slopes") or []:
            summary = block.get("summary") or {}
            print(
                f"  slopes {block['outcome']} ~ {block['predictor']}: "
                f"n={summary.get('n_subjects')} subjects · median={summary.get('median_slope')} "
                f"(range {summary.get('min_slope')} … {summary.get('max_slope')}) · "
                f"95% CI excludes 0 in {summary.get('n_ci_excludes_zero')}"
            )
        for item in mixed_block.get("random_slope") or []:
            lrt = item.get("lrt") or {}
            aic = item.get("aic") or {}
            print(
                f"  (1+predictor|subject) {item['outcome']} ~ {item['predictor']}: "
                f"2Δℓ={lrt.get('statistic'):.3f} p={lrt.get('p_value'):.4f} (χ²₂ {lrt.get('p_value_naive_df2'):.4f}) "
                f"ΔAIC={aic.get('delta'):.2f} → {item.get('preferred')}"
            )
        for item in bundle.get("bootstrap") or []:
            if not item.get("available"):
                print(f"  bootstrap: not available — {item.get('reason')}")
                continue
            print(
                f"  bootstrap {item['term']}: β={item['beta']:.3f} "
                f"[{item['ci_low']:.3f}, {item['ci_high']:.3f}] p={item['p_value']:.4f} "
                f"(B={item['n_boot']}, seed {item['seed']})"
            )
    elif mixed_block.get("reason"):
        print(f"mixed model: not applicable — {mixed_block['reason']}")
    correlations = bundle.get("correlations") or []
    if correlations:
        print("correlations (r / rho / slope per x unit):")
        for row in correlations[:6]:
            print(
                f"  {row['x']:>12} × {row['y']:<5}: r={row.get('pearson_r')} ρ={row.get('spearman_rho')} "
                f"slope={row.get('slope')} p={row.get('slope_p')} n={row.get('n')}"
            )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    night = (args.night_start, args.night_end)
    common = dict(
        group_a=args.group_a,
        group_b=args.group_b,
        paired=args.paired,
        paired_by=args.paired_by,
        night=night,
        bootstrap=max(0, int(args.bootstrap or 0)),
        bootstrap_model=args.bootstrap_model,
    )

    if args.demo:
        bundle = pipeline.demo_bundle(**common)
    elif args.demo_overnight:
        bundle = pipeline.demo_overnight(**common)
    elif args.demo_streams:
        bundle = pipeline.demo_streams(tolerance_minutes=args.tolerance_minutes, **common)
    else:
        paths = list(args.input or [])
        if args.merge or len(paths) > 1:
            conditions = None
            if args.conditions:
                parts = [part.strip() or None for part in args.conditions.split(",")]
                conditions = parts
            morning = args.morning_window.split("-")
            morning_window = (int(morning[0]), int(morning[1])) if len(morning) == 2 else (5, 12)
            bundle = pipeline.analyze_streams(
                paths,
                tolerance_minutes=args.tolerance_minutes,
                mode=args.align_mode,
                anchor=args.anchor,
                conditions=conditions,
                overnight_lookback_hours=args.overnight_lookback_hours,
                morning_window=morning_window,
                **common,
            )
            for path in paths:
                try:
                    loaded = loader.load_file(path)
                except Exception:  # noqa: BLE001 - the pipeline already reported failures
                    continue
                for warning in loaded.warnings:
                    print(f"[load] {path}: {warning}", file=sys.stderr)
        else:
            loaded = loader.load_file(paths[0], condition=args.condition)
            for warning in loaded.warnings:
                print(f"[load] {warning}", file=sys.stderr)
            bundle = pipeline.analyze_loaded(loaded, **common)

    if args.plots_dir:
        figures_list = _write_figures(bundle, args)
        bundle["figures"] = figures_list
        for item in figures_list:
            print(f"figure {item['name']}: " + ", ".join(str(path) for path in item["files"].values()))

    _print_bundle(bundle)

    written = exporter.save(bundle, args.out)
    print(f"written: {Path(written).resolve()}")
    return 0


def _write_figures(bundle: dict, args) -> list[dict]:
    """Render the publication figures and return their manifest entries."""
    from . import figures as figures_module

    formats = tuple(
        part.strip().lower().lstrip(".")
        for part in str(args.plot_format or "svg,png").split(",")
        if part.strip()
    ) or figures_module.FIGURE_FORMATS
    if not figures_module.figure_backend_available():
        print(
            "[figures] matplotlib is not installed — pip install 'heartmetric[figures]'",
            file=sys.stderr,
        )
        return []
    artifacts = figures_module.export_figures(
        bundle,
        args.plots_dir,
        formats=formats,
        dpi=int(args.plot_dpi),
        strict=bool(args.figures_strict),
    )
    manifest = []
    for artifact in artifacts:
        entry = artifact.to_manifest()
        print(
            f"  {artifact.name}: dpi {artifact.meta.get('dpi')} · "
            f"svg {len(artifact.svg)} B · png {len(artifact.png)} B"
        )
        manifest.append(entry)
    return manifest


if __name__ == "__main__":
    raise SystemExit(main())
