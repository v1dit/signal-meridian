"""Point-in-time source coverage across every executable decision session."""

import csv
import json
from datetime import date, datetime, timedelta
from html import escape
from math import isclose, isfinite
from pathlib import Path

from .io import parse_timestamp
from .models import MarketBar, Observation, Signal
from .observation_trace import (audit_coverage_against_trace,
                                select_available_observations, write_observation_trace)
from .provenance import sha256_file
from .signals import SIGNAL_POLICY
from .timeline import ObservationTimeline


STATUSES = ("usable", "insufficient_history", "stale", "no_observation")
COVERAGE_FIELDS = ("decision_at", "executed_at", "session_date", "split", "status",
                   "available_observations", "latest_observed_at",
                   "latest_available_at", "age_days")


def analyze_coverage(
    bars: list[MarketBar],
    observations: list[Observation],
    signals: list[Signal],
    *,
    symbol: str,
    source: str,
    metric: str,
    history: int,
    max_age_days: int,
    test_start: date,
    session_dates: dict[datetime, date] | None = None,
) -> dict:
    """Classify only records available by each decision close.

    Decisions are included when a next-close execution and a subsequent
    close-to-close return are possible. The split follows the execution
    session, exactly as in the backtest.
    """
    if history < 2 or max_age_days < 0:
        raise ValueError("history must be >=2 and max_age_days must be nonnegative")
    symbol, source, metric = symbol.upper(), source.lower(), metric.lower()
    selected = sorted((bar for bar in bars if bar.symbol == symbol),
                      key=lambda bar: bar.close_at)
    if len(selected) < 3:
        raise ValueError("coverage needs at least three market bars")
    if session_dates is not None and any(bar.close_at not in session_dates for bar in selected):
        raise ValueError("session dates do not cover every market bar")
    timeline = ObservationTimeline([
        item for item in observations
        if (item.symbol, item.source, item.metric) == (symbol, source, metric)
    ])
    signal_times = {item.decision_at for item in signals if item.symbol == symbol
                    and item.source == source and item.metric == metric}
    rows = []
    for decision, execution in zip(selected[:-2], selected[1:-1]):
        timeline.advance(decision.close_at)
        latest = timeline.latest
        age = decision.close_at - latest.observed_at if latest else None
        if latest is None:
            status = "no_observation"
        elif timeline.count <= history:
            status = "insufficient_history"
        elif age > timedelta(days=max_age_days):
            status = "stale"
        else:
            status = "usable"
        if (decision.close_at in signal_times) != (status == "usable"):
            raise ValueError("coverage classification disagrees with built signals")
        session = (session_dates[execution.close_at] if session_dates is not None
                   else execution.close_at.date())
        rows.append({
            "decision_at": decision.close_at.isoformat(),
            "executed_at": execution.close_at.isoformat(),
            "session_date": session.isoformat(),
            "split": "test" if session >= test_start else "train",
            "status": status,
            "available_observations": timeline.count,
            "latest_observed_at": latest.observed_at.isoformat() if latest else "",
            "latest_available_at": latest.available_at.isoformat() if latest else "",
            "age_days": age.total_seconds() / 86_400 if age is not None else "",
        })
    summary = {}
    for split in ("all", "train", "test"):
        selected_rows = [row for row in rows if split == "all" or row["split"] == split]
        counts = {status: sum(row["status"] == status for row in selected_rows)
                  for status in STATUSES}
        summary[split] = {
            "decisions": len(selected_rows),
            "usable_share": counts["usable"] / len(selected_rows) if selected_rows else None,
            "statuses": counts,
        }
    return {
        "definition": "all executable decision sessions; source records available by decision close; newest observed period determines freshness; split by execution session",
        "summary": summary,
        "rows": rows,
    }


def validate_coverage_result(result: dict, *, history: int,
                             max_age_days: int, test_start: date) -> None:
    """Audit an in-memory coverage ledger before publishing its summary."""
    if (type(history) is not int or history < 2 or type(max_age_days) is not int
            or not 0 <= max_age_days <= timedelta.max.days):
        raise ValueError("invalid coverage history or freshness setting")
    if (not isinstance(result, dict) or not isinstance(result.get("rows"), list)
            or not result["rows"]):
        raise ValueError("coverage needs executable decisions")
    previous = None
    for item in result["rows"]:
        if not isinstance(item, dict):
            raise ValueError("invalid coverage decision")
        decision = parse_timestamp(item["decision_at"])
        execution = parse_timestamp(item["executed_at"])
        session = date.fromisoformat(item["session_date"])
        count = item["available_observations"]
        if execution <= decision or item["split"] != ("test" if session >= test_start else "train"):
            raise ValueError("coverage decision time or split is invalid")
        if type(count) is not int or count < 0:
            raise ValueError("coverage available-observation count is invalid")
        if count:
            observed = parse_timestamp(item["latest_observed_at"])
            available = parse_timestamp(item["latest_available_at"])
            if observed > available or available > decision:
                raise ValueError("coverage uses a source unavailable at decision")
            age = item["age_days"]
            expected_age = (decision - observed).total_seconds() / 86_400
            if (type(age) not in (int, float) or not isfinite(age) or age < 0
                    or not isclose(age, expected_age, rel_tol=1e-9, abs_tol=1e-9)):
                raise ValueError("coverage freshness age disagrees with source time")
            expected_status = ("insufficient_history" if count <= history else
                               "stale" if decision - observed > timedelta(days=max_age_days)
                               else "usable")
        else:
            if any(item[field] != "" for field in
                   ("latest_observed_at", "latest_available_at", "age_days")):
                raise ValueError("coverage without observations has source fields")
            observed = available = None
            expected_status = "no_observation"
        if item["status"] != expected_status:
            raise ValueError("coverage status disagrees with history or freshness")
        if previous is not None:
            if decision != previous["execution"] or session <= previous["session"]:
                raise ValueError("coverage decisions are not chronological and continuous")
            if count < previous["count"]:
                raise ValueError("coverage available-observation count decreased")
            if count == previous["count"] and (observed, available) != (
                    previous["observed"], previous["available"]):
                raise ValueError("coverage source changed without a new observation")
            if previous["observed"] is not None and observed < previous["observed"]:
                raise ValueError("coverage newest measured period moved backward")
            if observed == previous["observed"] and available != previous["available"]:
                raise ValueError("coverage newest measured period changed availability")
            if observed != previous["observed"] and available is not None and (
                    available <= previous["decision"]):
                raise ValueError("coverage newer measured period was already available")
        previous = {"decision": decision, "execution": execution, "session": session,
                    "count": count, "observed": observed, "available": available}
    summary = result.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("coverage summary is missing")
    for split in ("all", "train", "test"):
        selected = [item for item in result["rows"] if split == "all" or item["split"] == split]
        counts = {status: sum(item["status"] == status for item in selected)
                  for status in STATUSES}
        expected_share = counts["usable"] / len(selected) if selected else None
        item = summary.get(split)
        if (not isinstance(item, dict) or type(item.get("decisions")) is not int
                or item["decisions"] != len(selected)
                or not isinstance(item.get("statuses"), dict)
                or set(item["statuses"]) != set(STATUSES)
                or any(type(item["statuses"][status]) is not int
                       or item["statuses"][status] != value
                       for status, value in counts.items())):
            raise ValueError("coverage summary counts disagree with decisions")
        share = item.get("usable_share")
        if expected_share is None:
            valid_share = share is None
        else:
            valid_share = (type(share) in (int, float) and isfinite(share)
                           and isclose(share, expected_share, rel_tol=1e-12, abs_tol=1e-12))
        if not valid_share:
            raise ValueError("coverage summary usable share disagrees with decisions")


def write_coverage_csv(result: dict, path: str | Path) -> str:
    """Write the auditable decision ledger and return its SHA-256 digest."""
    if not result["rows"]:
        raise ValueError("coverage contains no executable decisions")
    path = Path(path)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COVERAGE_FIELDS)
        writer.writeheader()
        writer.writerows(result["rows"])
    return sha256_file(path)


def write_coverage_diagnostic(
    result: dict,
    directory: str | Path,
    *,
    symbol: str,
    source: str,
    metric: str,
    history: int,
    max_age_days: int,
    test_start: date,
    provenance: dict | None = None,
    synthetic: bool = False,
    observations: list[Observation] | None = None,
) -> tuple[Path, ...]:
    """Produce a coverage-only report even when no signal can be backtested."""
    if not synthetic and provenance is None:
        raise ValueError("imported-data coverage requires provenance")
    validate_coverage_result(result, history=history,
                             max_age_days=max_age_days, test_start=test_start)
    trace = None
    through_decision_at = parse_timestamp(result["rows"][-1]["decision_at"])
    if observations is not None:
        trace = select_available_observations(
            observations, source=source, symbol=symbol, metric=metric,
            through_decision_at=through_decision_at, allow_empty=True,
        )
        audit_coverage_against_trace(trace, [
            (parse_timestamp(item["decision_at"]), item["available_observations"],
             parse_timestamp(item["latest_observed_at"])
             if item["latest_observed_at"] else None,
             parse_timestamp(item["latest_available_at"])
             if item["latest_available_at"] else None)
            for item in result["rows"]
        ])
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "coverage.json"
    csv_path = directory / "coverage.csv"
    html_path = directory / "index.html"
    trace_path = directory / "observations_trace.csv" if trace is not None else None
    digest = write_coverage_csv(result, csv_path)
    trace_metadata = (write_observation_trace(
        trace, trace_path, through_decision_at=through_decision_at,
        source=source, symbol=symbol, metric=metric,
    ) if trace is not None else None)
    payload = {
        "config": {"symbol": symbol.upper(), "source": source.lower(),
                   "signal_policy": SIGNAL_POLICY,
                   "metric": metric.lower(), "history": history,
                   "max_age_days": max_age_days, "test_start": test_start.isoformat()},
        "definition": result["definition"],
        "summary": result["summary"],
        "ledger_sha256": digest,
        "observation_trace": trace_metadata,
        "provenance": provenance,
        "synthetic": synthetic,
        "backtest_performed": False,
    }
    tables = []
    for split in ("train", "test"):
        item = result["summary"][split]
        statuses = item["statuses"]
        share = f"{item['usable_share']:.1%}" if item["usable_share"] is not None else "—"
        tables.append(
            f"<tr><td>{split.title()}</td><td>{item['decisions']}</td>"
            f"<td>{statuses['usable']}</td><td>{share}</td>"
            f"<td>{statuses['insufficient_history']}</td><td>{statuses['stale']}</td>"
            f"<td>{statuses['no_observation']}</td></tr>"
        )
    recent = "".join(
        f"<tr><td>{row['session_date']}</td><td>{row['split'].title()}</td>"
        f"<td>{row['status'].replace('_', ' ')}</td><td>{row['available_observations']}</td>"
        f"<td>{row['latest_available_at'] or '—'}</td></tr>"
        for row in result["rows"][-16:]
    )
    all_counts = result["summary"]["all"]["statuses"]
    headline = ("No usable signal decisions" if all_counts["usable"] == 0
                else "Source availability by session")
    label = ("SYNTHETIC DIAGNOSTIC · NOT MARKET EVIDENCE" if synthetic
             else "IMPORTED DATA · VERIFY SOURCE CLAIMS")
    provider = ("Deterministic synthetic inputs" if synthetic else
                escape(provenance["observations"]["provider"]))
    html_path.write_text(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Signal Meridian · Source coverage</title>
<style>
:root {{ --paper:#f6f3ea;--ink:#172624;--muted:#68756d;--line:#c8d0c7;--accent:#d44b32 }}
* {{ box-sizing:border-box }} body {{ margin:0;background:var(--paper);color:var(--ink);font-family:Georgia,'Times New Roman',serif }}
main {{ max-width:1120px;margin:auto;padding:32px 42px 80px }} header {{ display:flex;justify-content:space-between;gap:20px;border-bottom:2px solid var(--ink);padding-bottom:16px }}
.brand,.stamp,.eyebrow,th,td,footer {{ font-family:ui-monospace,SFMono-Regular,monospace }}
.brand {{ font-size:18px;font-weight:700;letter-spacing:-.07em }} .brand em {{ color:var(--accent);font-style:normal }}
.stamp,.eyebrow {{ color:var(--muted);font-size:11px;letter-spacing:.08em;text-transform:uppercase }} .stamp {{ text-align:right }}
.hero {{ padding:65px 0 48px;display:grid;grid-template-columns:1.4fr .6fr;gap:50px;align-items:end }}
h1 {{ font-size:clamp(48px,7vw,88px);font-weight:500;line-height:.92;letter-spacing:-.07em;margin:18px 0 0 }}
.hero p,.note {{ font-size:16px;line-height:1.5;color:#40504b }} .hero p {{ border-left:2px solid var(--accent);padding-left:20px;margin:0 }}
h2 {{ font-size:28px;font-weight:500;letter-spacing:-.04em;margin:0 0 18px }} section.rule {{ border-top:1px solid var(--ink);padding-top:24px;margin-top:30px }}
table {{ width:100%;border-collapse:collapse }} th,td {{ text-align:left;padding:13px 12px;border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap }}
th {{ color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em }} th:first-child,td:first-child {{ padding-left:0 }}
.scroll {{ overflow:auto }} .note {{ max-width:800px;margin:18px 0 0 }} footer {{ border-top:2px solid var(--ink);margin-top:55px;padding-top:18px;color:var(--muted);font-size:11px }}
@media(max-width:760px) {{ main {{ padding:22px }} .hero {{ grid-template-columns:1fr;gap:25px;padding:50px 0 30px }} header {{ flex-direction:column }} .stamp {{ text-align:left }} }}
</style></head><body><main><header><div class="brand">SIGNAL<em> / </em>MERIDIAN</div><div class="stamp">SOURCE DIAGNOSTIC<br>{label}</div></header>
<div class="hero"><div><div class="eyebrow">{escape(symbol.upper())} / {escape(source.lower())} / {escape(metric.lower())}</div><h1>{headline}.</h1></div>
<p>Every executable decision is classified using only source values available by that close. No strategy or return was backtested in this report.</p></div>
<section class="rule"><h2>Signal coverage</h2><div class="scroll"><table><thead><tr><th>Split</th><th>Decisions</th><th>Usable</th><th>Usable share</th><th>Warm-up</th><th>Stale</th><th>No observation</th></tr></thead><tbody>{''.join(tables)}</tbody></table></div>
<p class="note">Source: {provider}. History: {history} prior observations; freshness limit: {max_age_days} days. The split begins with the execution session on {test_start.isoformat()}. An absent row in the supplied capture does not establish zero platform activity.</p></section>
<section class="rule"><h2>Recent decisions</h2><div class="scroll"><table><thead><tr><th>Execution session</th><th>Split</th><th>Status</th><th>Available rows</th><th>Latest available at</th></tr></thead><tbody>{recent}</tbody></table></div></section>
<footer>Signal Meridian · full decision ledger and source hashes accompany this page.</footer></main></body></html>""", encoding="utf-8")
    payload["dashboard_sha256"] = sha256_file(html_path)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return tuple(path for path in (json_path, csv_path, html_path, trace_path)
                 if path is not None)
