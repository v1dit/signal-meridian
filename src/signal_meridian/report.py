"""Portable JSON, CSV, and offline HTML research outputs."""

import csv
import json
from dataclasses import asdict
from datetime import date
from html import escape
from math import isclose, isfinite
from pathlib import Path

from .baselines import MOMENTUM_FIELDS, MOMENTUM_POLICY
from .coverage import STATUSES, validate_coverage_result, write_coverage_csv
from .io import parse_timestamp
from .market_trace import select_market_trace, write_market_trace
from .metrics import equity_curve, position_activity, series_metrics, summarize
from .models import BacktestRow, MarketBar, Observation
from .observation_trace import (audit_coverage_against_trace,
                                audit_signals_against_trace,
                                select_observation_trace, write_observation_trace)
from .provenance import sha256_file
from .signals import SIGNAL_POLICY

CONTROL_FIELDS = ("source_decision_at", "source_available_at", "score",
                  "position", "trading_cost", "net_return")


def _percent(value: float | int | None) -> str:
    return "—" if value is None else f"{value * 100:+.2f}%"


def _number(value: float | int | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _signal_score(row: BacktestRow) -> str:
    return f"{row.score:+.2f}" if row.signal_available_at is not None else "—"


def write_report(
    rows: list[BacktestRow],
    directory: str | Path,
    *,
    source: str,
    metric: str,
    test_start: date,
    threshold: float,
    history: int,
    max_age_days: int = 7,
    cost_bps: float,
    synthetic: bool = False,
    provenance: dict | None = None,
    momentum_rows: list[dict] | None = None,
    momentum_lookback: int | None = None,
    market_bars: list[MarketBar] | None = None,
    observations: list[Observation] | None = None,
    control_rows: list[dict] | None = None,
    control_lag_sessions: int | None = None,
    coverage: dict | None = None,
    experiment_spec: dict | None = None,
) -> tuple[Path, ...]:
    if not rows:
        raise ValueError("cannot report an empty backtest")
    if not synthetic and provenance is None:
        raise ValueError("imported-data reports require a provenance manifest")
    if synthetic and experiment_spec is not None:
        raise ValueError("synthetic reports cannot attach an imported-data experiment spec")
    if not isfinite(threshold) or not isfinite(cost_bps) or cost_bps < 0:
        raise ValueError("report threshold and cost must be finite; cost nonnegative")
    previous_position = 0
    previous_row = None
    for row in rows:
        if (row.executed_at <= row.decision_at or row.period_end <= row.executed_at
                or row.period_end_session_date <= row.session_date):
            raise ValueError("return interval must follow decision and execution")
        if row.split != ("test" if row.session_date >= test_start else "train"):
            raise ValueError("return split disagrees with execution session and test start")
        if previous_row is not None and (
            row.decision_at != previous_row.executed_at
            or row.executed_at != previous_row.period_end
            or row.session_date != previous_row.period_end_session_date
        ):
            raise ValueError("return periods are not consecutive")
        if previous_row is not None and row.execution_close != previous_row.period_end_close:
            raise ValueError("market close changes across consecutive return periods")
        if not all(isfinite(value) for value in
                   (row.score, row.gross_return, row.trading_cost,
                    row.net_return, row.benchmark_return)):
            raise ValueError("strategy ledger contains nonfinite values")
        expected_benchmark = row.period_end_close / row.execution_close - 1.0
        if not isclose(row.benchmark_return, expected_benchmark,
                       rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("benchmark return disagrees with market closes")
        if row.signal_available_at is None and row.score != 0.0:
            raise ValueError("missing strategy signal must use a zero score placeholder")
        expected_position = (int(row.score >= threshold)
                             if row.signal_available_at is not None else 0)
        expected_cost = abs(expected_position - previous_position) * cost_bps / 10_000.0
        expected_gross = expected_position * row.benchmark_return
        if (row.position != expected_position
                or not isclose(row.trading_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                or not isclose(row.gross_return, expected_gross, rel_tol=1e-10, abs_tol=1e-12)
                or not isclose(row.net_return, expected_gross - expected_cost,
                               rel_tol=1e-10, abs_tol=1e-12)):
            raise ValueError("strategy position, cost, or return disagrees with rule and benchmark")
        previous_position = expected_position
        previous_row = row
    if (momentum_rows is None) != (momentum_lookback is None):
        raise ValueError("momentum rows and lookback must be supplied together")
    market_trace = None
    if momentum_rows is not None:
        if len(momentum_rows) != len(rows) or momentum_lookback < 1:
            raise ValueError("momentum must align with all periods and use a positive lookback")
        if market_bars is None:
            raise ValueError("momentum reports require source market bars")
        market_trace = select_market_trace(market_bars, rows, lookback=momentum_lookback)
        trace_index = {bar.close_at: index for index, bar in enumerate(market_trace)}
        if any(momentum["decision_at"] != row.decision_at.isoformat()
               or momentum["executed_at"] != row.executed_at.isoformat()
               or momentum["period_end"] != row.period_end.isoformat()
               or momentum["split"] != row.split
               for row, momentum in zip(rows, momentum_rows)):
            raise ValueError("momentum does not align with report periods")
        previous_momentum_position = 0
        for row, momentum in zip(rows, momentum_rows):
            reference_at, available_at = momentum["reference_close_at"], momentum["available_at"]
            if bool(reference_at) != bool(available_at):
                raise ValueError("momentum source timestamps must both be present or absent")
            decision_index = trace_index[row.decision_at]
            expected_reference = (market_trace[decision_index - momentum_lookback]
                                  if decision_index >= momentum_lookback else None)
            if bool(reference_at) != (expected_reference is not None):
                raise ValueError("momentum source presence disagrees with market lookback")
            if reference_at and (parse_timestamp(reference_at) >= row.decision_at
                                 or parse_timestamp(available_at) > row.decision_at):
                raise ValueError("momentum uses information after its decision")
            if reference_at:
                reference_time = parse_timestamp(reference_at)
                reference_close = float(momentum["reference_close"])
                decision_close = float(momentum["decision_close"])
                if (not all(isfinite(value) and value > 0
                            for value in (reference_close, decision_close))):
                    raise ValueError("momentum source closes must be finite and positive")
                if (reference_time != expected_reference.close_at
                        or parse_timestamp(available_at) != row.decision_at):
                    raise ValueError("momentum source disagrees with market lookback or availability")
                if not isclose(decision_close, market_trace[decision_index].close,
                               rel_tol=1e-10, abs_tol=1e-12):
                    raise ValueError("momentum decision close disagrees with market close trace")
                if not isclose(reference_close, expected_reference.close,
                               rel_tol=1e-10, abs_tol=1e-12):
                    raise ValueError("momentum reference close disagrees with market close trace")
                score = float(momentum["score"])
                expected_score = (market_trace[decision_index].close
                                  / expected_reference.close - 1.0)
                if (not isfinite(score)
                        or not isclose(score, expected_score,
                                       rel_tol=1e-10, abs_tol=1e-12)):
                    raise ValueError("momentum score disagrees with market closes")
                expected_position = int(expected_score >= 0)
            else:
                if any(momentum[field] != "" for field in
                       ("reference_close", "decision_close", "score")):
                    raise ValueError("momentum source fields present without a reference")
                expected_position = 0
            position = momentum["position"]
            if type(position) is not int or position != expected_position:
                raise ValueError("momentum position disagrees with source score")
            trading_cost = float(momentum["trading_cost"])
            net_return = float(momentum["net_return"])
            expected_cost = abs(position - previous_momentum_position) * cost_bps / 10_000.0
            if (not isfinite(trading_cost) or not isfinite(net_return)
                    or not isclose(trading_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                    or not isclose(net_return, position * row.benchmark_return - expected_cost,
                                   rel_tol=1e-10, abs_tol=1e-12)):
                raise ValueError("momentum cost or return disagrees with market rule")
            previous_momentum_position = position
    if (control_rows is None) != (control_lag_sessions is None):
        raise ValueError("delayed control rows and lag must be supplied together")
    if control_rows is not None:
        if len(control_rows) != len(rows) or control_lag_sessions < 1:
            raise ValueError("delayed control must align with all periods and use a positive lag")
        if any(control["decision_at"] != row.decision_at.isoformat()
               or control["executed_at"] != row.executed_at.isoformat()
               or control["period_end"] != row.period_end.isoformat()
               or control["split"] != row.split
               for row, control in zip(rows, control_rows)):
            raise ValueError("delayed control does not align with report periods")
        previous_control_position = 0
        for index, (row, control) in enumerate(zip(rows, control_rows)):
            source_at, available_at = control["source_decision_at"], control["source_available_at"]
            if bool(source_at) != bool(available_at):
                raise ValueError("delayed control source timestamps must both be present or absent")
            earlier = rows[index - control_lag_sessions] if index >= control_lag_sessions else None
            expected_source = (earlier if earlier is not None
                               and earlier.signal_available_at is not None else None)
            if bool(source_at) != (expected_source is not None):
                raise ValueError("delayed control source presence disagrees with earlier signal")
            if source_at and (parse_timestamp(available_at) > parse_timestamp(source_at)
                              or parse_timestamp(source_at) >= row.decision_at):
                raise ValueError("delayed control uses information after its source decision")
            if expected_source is not None:
                if (source_at != expected_source.decision_at.isoformat()
                        or parse_timestamp(available_at) != expected_source.signal_available_at):
                    raise ValueError("delayed control source does not match the specified lag or availability")
                score = float(control["score"])
                if not isfinite(score) or score != expected_source.score:
                    raise ValueError("delayed control score disagrees with earlier signal")
                expected_position = int(expected_source.score >= threshold)
            else:
                if control["score"] != "":
                    raise ValueError("delayed control score has no source")
                expected_position = 0
            position = control["position"]
            if type(position) is not int or position != expected_position:
                raise ValueError("delayed control position disagrees with source score")
            trading_cost = float(control["trading_cost"])
            net_return = float(control["net_return"])
            expected_cost = abs(position - previous_control_position) * cost_bps / 10_000.0
            if (not isfinite(trading_cost) or not isfinite(net_return)
                    or not isclose(trading_cost, expected_cost, rel_tol=1e-10, abs_tol=1e-12)
                    or not isclose(net_return, position * row.benchmark_return - expected_cost,
                                   rel_tol=1e-10, abs_tol=1e-12)):
                raise ValueError("delayed control cost or return disagrees with market rule")
            previous_control_position = position
    if coverage is not None:
        decisions = {item["decision_at"]: item for item in coverage["rows"]}
        if len(decisions) != len(coverage["rows"]):
            raise ValueError("coverage contains duplicate decisions")
        if any((item := decisions.get(row.decision_at.isoformat())) is None
               or item["executed_at"] != row.executed_at.isoformat()
               or item["split"] != row.split for row in rows):
            raise ValueError("coverage does not align with report periods")
        for row in rows:
            item = decisions[row.decision_at.isoformat()]
            if item["status"] not in STATUSES:
                raise ValueError("coverage has an invalid status")
            if (item["status"] == "usable") != (row.signal_available_at is not None):
                raise ValueError("coverage status disagrees with strategy signal")
            if item["status"] == "usable" and (
                parse_timestamp(item["latest_observed_at"]) != row.signal_observed_at
                or parse_timestamp(item["latest_available_at"]) != row.signal_available_at
            ):
                raise ValueError("coverage source times disagree with strategy signal")
        first_usable = next((index for index, item in enumerate(coverage["rows"])
                             if item["status"] == "usable"), None)
        if (first_usable is None
                or [item["decision_at"] for item in coverage["rows"][first_usable:]]
                != [row.decision_at.isoformat() for row in rows]):
            raise ValueError("return ledger must cover every decision from first usable coverage")
        validate_coverage_result(coverage, history=history,
                                 max_age_days=max_age_days, test_start=test_start)
    observation_trace = (select_observation_trace(observations, rows, source=source,
                                                  metric=metric)
                         if observations is not None else None)
    if observation_trace is not None and coverage is not None:
        audit_coverage_against_trace(observation_trace, [
            (parse_timestamp(item["decision_at"]), item["available_observations"],
             parse_timestamp(item["latest_observed_at"])
             if item["latest_observed_at"] else None,
             parse_timestamp(item["latest_available_at"])
             if item["latest_available_at"] else None)
            for item in coverage["rows"]
        ])
    if observation_trace is not None:
        audit_signals_against_trace(observation_trace, [
            (row.decision_at, row.score, row.signal_observed_at,
             row.signal_available_at, row.position) for row in rows
        ], history=history, max_age_days=max_age_days, threshold=threshold)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    summary = summarize(rows)
    if momentum_rows is not None:
        for split in ("all", "train", "test"):
            selected = [momentum["net_return"] for row, momentum in zip(rows, momentum_rows)
                        if split == "all" or row.split == split]
            summary[split]["momentum"] = series_metrics(selected)
    if control_rows is not None:
        for split in ("all", "train", "test"):
            selected = [control["net_return"] for row, control in zip(rows, control_rows)
                        if split == "all" or row.split == split]
            summary[split]["delayed_attention"] = series_metrics(selected)
    activity_by_series = {
        "strategy": position_activity([(row.split, row.position, row.trading_cost)
                                       for row in rows])
    }
    if momentum_rows is not None:
        activity_by_series["momentum"] = position_activity([
            (row.split, momentum["position"], momentum["trading_cost"])
            for row, momentum in zip(rows, momentum_rows)])
    if control_rows is not None:
        activity_by_series["delayed_attention"] = position_activity([
            (row.split, control["position"], control["trading_cost"])
            for row, control in zip(rows, control_rows)])
    activity = {split: {name: series[split] for name, series in activity_by_series.items()}
                for split in ("all", "train", "test")}
    config = {"symbol": rows[0].symbol, "source": source, "metric": metric,
              "signal_policy": SIGNAL_POLICY,
              "test_start": test_start.isoformat(), "threshold": threshold,
              "history": history, "max_age_days": max_age_days,
              "momentum_lookback": momentum_lookback,
              "momentum_policy": MOMENTUM_POLICY,
              "control_lag_sessions": control_lag_sessions,
              "cost_bps": cost_bps, "synthetic": synthetic,
              "execution": "decision at close i; fill at close i+1; earn close i+1 to close i+2"}
    json_path = directory / "summary.json"
    csv_path = directory / "periods.csv"
    html_path = directory / "index.html"
    coverage_path = directory / "coverage.csv" if coverage is not None else None
    market_path = directory / "market_closes.csv" if market_trace is not None else None
    observation_path = (directory / "observations_trace.csv"
                        if observation_trace is not None else None)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        fields = list(asdict(rows[0]))
        if momentum_rows is not None:
            fields += [f"momentum_{field}" for field in MOMENTUM_FIELDS]
        if control_rows is not None:
            fields += [f"control_{field}" for field in CONTROL_FIELDS]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index, row in enumerate(rows):
            ledger = asdict(row)
            if momentum_rows is not None:
                ledger.update({f"momentum_{field}": momentum_rows[index][field]
                               for field in MOMENTUM_FIELDS})
            if control_rows is not None:
                ledger.update({f"control_{field}": control_rows[index][field]
                               for field in CONTROL_FIELDS})
            writer.writerow(ledger)
    market_trace_metadata = (write_market_trace(market_trace, market_path,
                                                lookback=momentum_lookback)
                             if market_trace is not None else None)
    observation_trace_metadata = (
        write_observation_trace(observation_trace, observation_path,
                                through_decision_at=rows[-1].decision_at)
        if observation_trace is not None else None)
    payload = {"config": config, "provenance": provenance,
               "metrics": summary, "periods": len(rows),
               "activity": activity,
               "activity_definition": "long share of executable return periods; entries and exits counted with position carried across train/test boundary; charged cost is the sum of per-period basis-point charges, not compounded return drag",
               "periods_sha256": sha256_file(csv_path),
               "market_trace": market_trace_metadata,
               "observation_trace": observation_trace_metadata,
               "experiment_spec": experiment_spec,
               "momentum": ({"definition": "past-only price momentum on aligned return windows, starting in cash with position-change costs",
                             "policy": MOMENTUM_POLICY, "lookback_sessions": momentum_lookback,
                             "source_signal_periods": sum(bool(item["reference_close_at"])
                                                          for item in momentum_rows)}
                            if momentum_rows is not None else None),
               "control": ({"definition": "trade the attention score from fixed earlier executable decisions; same next-close return windows and position-change costs",
                            "lag_sessions": control_lag_sessions,
                            "source_signal_periods": sum(bool(item["source_decision_at"])
                                                         for item in control_rows)}
                           if control_rows is not None else None)}
    if coverage is not None:
        payload["coverage"] = {"definition": coverage["definition"],
                               "summary": coverage["summary"],
                               "ledger_sha256": write_coverage_csv(coverage, coverage_path)}
    strategy = equity_curve(rows, "net_return")
    benchmark = equity_curve(rows, "benchmark_return")
    # Both curves share a scale; individual normalization would distort the comparison.
    low, high = min(strategy + benchmark), max(strategy + benchmark)
    spread = max(high - low, 0.001)
    def chart_path(points: list[float]) -> str:
        return " ".join(
            f"{'M' if index == 0 else 'L'} {index * 940 / max(len(points) - 1, 1):.1f} "
            f"{270 - (value - low) / spread * 270:.1f}"
            for index, value in enumerate(points)
        )

    test_strategy = summary["test"]["strategy"]
    test_benchmark = summary["test"]["benchmark"]
    sample_label = "SYNTHETIC DEMO · NOT INVESTMENT EVIDENCE" if synthetic else "IMPORTED DATA · VERIFY SOURCE PROVENANCE"
    provenance_note = (
        "This fixture is synthetic and has no real-world trading significance."
        if synthetic else
        f"Market: {escape(provenance['market']['provider'])} ({escape(provenance['market']['exchange'])}, "
        f"{escape(provenance['market']['currency'])}, adjusted close). "
        f"Sessions: {escape(provenance['calendar']['provider'])} "
        f"({escape(provenance['calendar']['timezone'])}). "
        f"Alternative data: {escape(provenance['observations']['provider'])}; "
        f"availability based on {escape(provenance['observations']['availability_basis'].replace('_', ' '))}. "
        "The manifest binds all three source files by SHA-256. Verify source claims, corporate actions, and survivorship before interpreting results."
    )
    if not synthetic:
        if experiment_spec is None:
            provenance_note += " No experiment spec was attached to this report."
        else:
            provenance_note += (
                f" Experiment spec SHA-256: {escape(experiment_spec['sha256'])}; "
                f"recorded at {escape(experiment_spec['payload']['created_at'])}. "
                "This file record cannot prove when outcomes were first inspected."
            )
    table_rows = []
    for split in ("train", "test"):
        for name in ("strategy", "benchmark", "momentum", "delayed_attention"):
            if name not in summary[split]:
                continue
            item = summary[split][name]
            display_name = {"momentum": "Price momentum",
                            "delayed_attention": "Delayed attention"}.get(name, name.title())
            table_rows.append(
                f"<tr><td>{split.title()}</td><td>{display_name}</td>"
                f"<td>{item['periods']}</td><td>{_percent(item['total_return'])}</td>"
                f"<td>{_percent(item['annualized_volatility'])}</td>"
                f"<td>{_number(item['sharpe'])}</td><td>{_percent(item['max_drawdown'])}</td></tr>"
            )
    activity_rows = []
    for split in ("train", "test"):
        for name in ("strategy", "momentum", "delayed_attention"):
            item = activity[split].get(name)
            if item is None:
                continue
            display_name = {"momentum": "Price momentum",
                            "delayed_attention": "Delayed attention"}.get(name, name.title())
            exposure = (f"{item['exposure_share']:.1%}"
                        if item["exposure_share"] is not None else "—")
            activity_rows.append(
                f"<tr><td>{split.title()}</td><td>{display_name}</td>"
                f"<td>{item['long_periods']} / {item['periods']}</td><td>{exposure}</td>"
                f"<td>{item['entries']}</td><td>{item['exits']}</td>"
                f"<td>{item['position_changes']}</td>"
                f"<td>{_number(item['charged_cost_bps'])}</td></tr>"
            )
    recent_rows = "".join(
        f"<tr><td>{row.session_date}</td><td>{row.split.title()}</td>"
        f"<td>{row.position}</td><td>{_signal_score(row)}</td>"
        f"<td>{_percent(row.net_return)}</td><td>{_percent(row.benchmark_return)}</td></tr>"
        for row in rows[-12:]
    )
    coverage_section = ""
    if coverage is not None:
        coverage_rows = []
        for split in ("train", "test"):
            item = coverage["summary"][split]
            counts = item["statuses"]
            share = f"{item['usable_share']:.1%}" if item["usable_share"] is not None else "—"
            coverage_rows.append(
                f"<tr><td>{split.title()}</td><td>{item['decisions']}</td>"
                f"<td>{counts['usable']}</td><td>{share}</td>"
                f"<td>{counts['insufficient_history']}</td><td>{counts['stale']}</td>"
                f"<td>{counts['no_observation']}</td></tr>"
            )
        coverage_section = (
            '<section class="rule" style="margin-top:55px"><div class="section-head">'
            '<h2>Source coverage</h2><div class="eyebrow">All executable decisions</div></div>'
            '<div class="table-scroll"><table><thead><tr><th>Split</th><th>Decisions</th>'
            '<th>Usable</th><th>Usable share</th><th>Warm-up</th><th>Stale</th>'
            '<th>No observation</th></tr></thead><tbody>' + ''.join(coverage_rows) +
            '</tbody></table></div><p class="coverage-note">Includes decisions before the first usable '
            'signal. The return ledger starts at that signal; later unusable decisions hold cash. '
            'See coverage.csv for decision times and latest available source timestamps.</p></section>'
        )
    html_path.write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Meridian · Research Report</title>
<style>
:root {{ --paper:#f6f3ea; --ink:#172624; --muted:#6d7771; --line:#c8d0c7; --accent:#d44b32; --green:#0d746a; }}
* {{ box-sizing:border-box }} body {{ margin:0;background:var(--paper);color:var(--ink);font-family:Georgia,'Times New Roman',serif }}
.shell {{ max-width:1200px;margin:auto;padding:32px 42px 80px }}
header {{ display:flex;justify-content:space-between;align-items:center;border-bottom:2px solid var(--ink);padding-bottom:16px;gap:20px }}
.brand {{ font:700 18px ui-monospace,SFMono-Regular,monospace;letter-spacing:-.06em }} .brand span {{ color:var(--accent) }}
.stamp,.eyebrow,.label,th,nav,footer {{ font:600 11px ui-monospace,SFMono-Regular,monospace;letter-spacing:.09em;text-transform:uppercase }}
.stamp {{ color:var(--muted);text-align:right }} .hero {{ display:grid;grid-template-columns:1.45fr .55fr;gap:50px;padding:67px 0 51px;align-items:end }}
h1 {{ font-size:clamp(54px,8vw,106px);line-height:.88;letter-spacing:-.07em;margin:16px 0 25px;font-weight:500 }}
.dek {{ font-size:19px;line-height:1.45;max-width:600px;margin:0;color:#40504b }}
.issue {{ border-left:2px solid var(--accent);padding:8px 0 8px 20px }} .issue strong {{ display:block;font-size:24px;font-weight:500;margin:9px 0 }}
.issue p {{ color:var(--muted);font-size:14px;line-height:1.45;margin:0 }}
.rule {{ border-top:1px solid var(--ink) }} .section-head {{ display:flex;justify-content:space-between;align-items:baseline;gap:20px;margin:28px 0 20px }}
h2 {{ font-size:27px;font-weight:500;letter-spacing:-.04em;margin:0 }} .eyebrow,.label {{ color:var(--muted) }}
.kpis {{ display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--ink);border-bottom:1px solid var(--ink) }}
.kpi {{ padding:22px 20px 25px 0;border-right:1px solid var(--line);margin-right:20px }} .kpi:last-child {{ border:0;margin:0 }}
.kpi b {{ display:block;font-size:clamp(28px,3vw,44px);font-weight:500;letter-spacing:-.07em;margin-top:12px }}
.kpi small {{ color:var(--muted);font:12px ui-monospace,SFMono-Regular,monospace }}
.chart-wrap {{ background:#e9eee7;border:1px solid var(--line);padding:30px 28px 20px;margin-top:28px }}
.chart-top {{ display:flex;justify-content:space-between;gap:20px;align-items:start }} .legend {{ display:flex;gap:18px;font:12px ui-monospace,SFMono-Regular,monospace }}
.legend i {{ display:inline-block;width:14px;height:3px;vertical-align:middle;margin-right:6px;background:var(--accent) }} .legend .benchmark {{ background:var(--green) }}
svg {{ display:block;width:100%;height:auto;overflow:visible;margin-top:30px }} .chart-caption {{ display:flex;justify-content:space-between;color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace;margin-top:8px }}
.grid {{ display:grid;grid-template-columns:1.3fr .7fr;gap:45px;margin-top:55px }} .method {{ border-top:1px solid var(--ink);padding-top:22px }}
.method ol {{ list-style:none;padding:0;margin:20px 0 0 }} .method li {{ display:grid;grid-template-columns:35px 1fr;gap:10px;padding:13px 0;border-bottom:1px solid var(--line);font-size:16px;line-height:1.35 }}
.method li span {{ color:var(--accent);font:600 12px ui-monospace,SFMono-Regular,monospace;padding-top:4px }}
.notes {{ background:var(--ink);color:var(--paper);padding:28px }} .notes h2 {{ color:var(--paper) }} .notes p {{ color:#c5d0c8;line-height:1.5;font-size:15px;overflow-wrap:anywhere }}
table {{ border-collapse:collapse;width:100%;font:13px ui-monospace,SFMono-Regular,monospace }} th,td {{ padding:13px 10px;text-align:left;border-bottom:1px solid var(--line);white-space:nowrap }} th:first-child,td:first-child {{ padding-left:0 }} th {{ color:var(--muted) }}
.table-scroll {{ overflow:auto }} footer {{ display:flex;justify-content:space-between;gap:20px;color:var(--muted);border-top:2px solid var(--ink);margin-top:55px;padding-top:18px }}
.coverage-note {{ color:var(--muted);font-size:14px;line-height:1.5;max-width:800px;margin:15px 0 0 }}
@media(max-width:800px) {{ .shell {{ padding:22px }} .hero,.grid {{ grid-template-columns:1fr;gap:25px }} .hero {{ padding:45px 0 }} .kpis {{ grid-template-columns:repeat(2,1fr) }} .kpi:nth-child(2) {{ border:0 }} .legend {{ flex-direction:column;gap:4px }} }}
@media(max-width:500px) {{ .kpis {{ grid-template-columns:1fr 1fr }} .kpi {{ margin-right:8px;padding-right:8px }} .kpi b {{ font-size:27px }} .chart-wrap {{ padding:18px 13px }} footer {{ flex-direction:column }} }}
</style></head><body><div class="shell">
<header><div class="brand">SIGNAL<span> / </span>MERIDIAN</div><div class="stamp">RESEARCH NOTE 001<br>{escape(sample_label)}</div></header>
<section class="hero"><div><div class="eyebrow">Alternative data / signal evaluation</div><h1>Attention<br>under test.</h1>
<p class="dek">A point-in-time examination of {escape(source)} {escape(metric.replace('_', ' '))} for {escape(rows[0].symbol)}. Results are split before and after {test_start.isoformat()}, with delayed execution and explicit trading costs.</p></div>
<aside class="issue"><div class="label">Research question</div><strong>Does attention survive the next close?</strong><p>Signal values are observed before a decision; a trade executes at the following close and earns the subsequent close-to-close return.</p></aside></section>
<section class="rule"><div class="section-head"><h2>Out-of-sample readout</h2><div class="eyebrow">Test period only · {test_strategy['periods']} intervals</div></div>
<div class="kpis"><div class="kpi"><span class="label">Strategy return</span><b>{_percent(test_strategy['total_return'])}</b><small>After costs</small></div>
<div class="kpi"><span class="label">Benchmark return</span><b>{_percent(test_benchmark['total_return'])}</b><small>Same intervals</small></div>
<div class="kpi"><span class="label">Strategy drawdown</span><b>{_percent(test_strategy['max_drawdown'])}</b><small>Peak to trough</small></div>
<div class="kpi"><span class="label">Trade cost</span><b>{cost_bps:.0f} bp</b><small>Per position change</small></div></div></section>
<section class="chart-wrap"><div class="chart-top"><div><div class="label">01 / Full-sample equity trajectory</div><h2>Strategy versus market</h2></div><div class="legend"><span><i></i>Signal strategy</span><span><i class="benchmark"></i>Buy and hold</span></div></div>
<svg viewBox="-5 -5 950 280" role="img" aria-label="Cumulative equity for strategy and benchmark"><path d="M 0 270 H 940" stroke="#bcc8bd" stroke-width="1" fill="none"/><path d="{chart_path(benchmark)}" stroke="#0d746a" stroke-width="2.5" fill="none"/><path d="{chart_path(strategy)}" stroke="#d44b32" stroke-width="3.2" fill="none"/></svg>
<div class="chart-caption"><span>{rows[0].session_date}</span><span>Starts at 1.00 · both curves use one scale</span><span>{rows[-1].period_end_session_date}</span></div></section>
{coverage_section}
<section class="grid"><div class="method"><div class="label">02 / Method</div><h2>One clock for every claim.</h2><ol>
<li><span>01</span>Use only source records with an availability time at or before the market close.</li>
<li><span>02</span>Score the latest value against {history} earlier values. The latest value never enters its own baseline.</li>
<li><span>03</span>Enter at the next market close when the score reaches {threshold:.2f}; otherwise hold cash.</li>
<li><span>04</span>Deduct {cost_bps:.0f} basis points for each position change and compare identical return windows.</li></ol></div>
<aside class="notes"><div class="label">Interpretation</div><h2>Read the test first.</h2><p>Training results help diagnose the method. They do not establish predictive power. A useful result can be negative if the signal fails under realistic timing and costs.</p><p>{provenance_note}</p></aside></section>
<section class="rule" style="margin-top:55px"><div class="section-head"><h2>Performance ledger</h2><div class="eyebrow">252 sessions / year for annualized statistics</div></div><div class="table-scroll"><table><thead><tr><th>Split</th><th>Series</th><th>Periods</th><th>Total return</th><th>Volatility</th><th>Sharpe</th><th>Max drawdown</th></tr></thead><tbody>{''.join(table_rows)}</tbody></table></div>{f'<p class="eyebrow">Price momentum: long when the latest close is at least the close {momentum_lookback} sessions ago, with the same execution lag and costs. It starts in cash on the first report period; period price inputs and returns are in periods.csv.</p>' if momentum_rows is not None else ''}{f'<p class="coverage-note">Delayed attention control: trade a score from {control_lag_sessions} earlier executable decisions, using the same return intervals and costs. It starts in cash and remains cash when that earlier score is missing. This temporal check may still carry a persistent signal and is not a formal null test. Inspect the control columns in periods.csv for source decision and availability times.</p>' if control_rows is not None else ''}</section>
<section class="rule" style="margin-top:55px"><div class="section-head"><h2>Position activity</h2><div class="eyebrow">Matched executable return periods</div></div><div class="table-scroll"><table><thead><tr><th>Split</th><th>Rule</th><th>Long periods</th><th>Exposure</th><th>Entries</th><th>Exits</th><th>Changes</th><th>Charged cost (bp)</th></tr></thead><tbody>{''.join(activity_rows)}</tbody></table></div><p class="coverage-note">Exposure is the share of return periods held long. Entries and exits count position changes, including the transition from the train period into the test period. Charged cost sums per-period basis-point charges; it is not compounded return drag. Buy and hold is always long and has no charged trading costs in this report.</p></section>
<section class="rule" style="margin-top:55px"><div class="section-head"><h2>Recent periods</h2><div class="eyebrow">Last 12 executable intervals</div></div><div class="table-scroll"><table><thead><tr><th>Executed</th><th>Split</th><th>Position</th><th>Score</th><th>Net return</th><th>Benchmark</th></tr></thead><tbody>{recent_rows}</tbody></table></div></section>
<footer><span>Signal Meridian · reproducible local report</span><span>Summary JSON and full period CSV accompany this page.</span></footer></div></body></html>""", encoding="utf-8")
    payload["dashboard_sha256"] = sha256_file(html_path)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return tuple(path for path in (json_path, csv_path, html_path, coverage_path,
                                   market_path, observation_path)
                 if path is not None)

