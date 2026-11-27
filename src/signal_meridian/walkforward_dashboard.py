"""Self-contained, offline walk-forward research dashboard."""

from html import escape
from pathlib import Path


def _h(value: object) -> str:
    return escape(str(value), quote=True)


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return "0.00%" if abs(value) < 0.00005 else f"{value:+.2%}"


def _equity_chart(periods: list[dict]) -> str:
    strategy, benchmark = [1.0], [1.0]
    for period in periods:
        strategy.append(strategy[-1] * (1 + period["net_return"]))
        benchmark.append(benchmark[-1] * (1 + period["benchmark_return"]))
    low, high = min(strategy + benchmark), max(strategy + benchmark)
    padding = max((high - low) * 0.08, 0.005)
    low, high = low - padding, high + padding

    def y(value: float) -> float:
        return 263 - (value - low) / (high - low) * 222

    def path(values: list[float]) -> str:
        return " ".join(
            f"{'M' if index == 0 else 'L'} {76 + index * 884 / (len(values) - 1):.1f} {y(value):.1f}"
            for index, value in enumerate(values)
        )

    grid = "".join(
        f'<line x1="76" x2="960" y1="{y(level):.1f}" y2="{y(level):.1f}" '
        f'stroke="#c8d4cc" stroke-dasharray="3 6"/>'
        f'<text x="65" y="{y(level) + 4:.1f}" text-anchor="end" '
        f'fill="#62766c" font-size="12">{level:.2f}×</text>'
        for level in (low, (low + high) / 2, high)
    )
    return (
        '<svg viewBox="0 0 1000 305" role="img" '
        'aria-label="Cumulative out-of-sample equity for the selected strategy and benchmark">'
        f'{grid}<path d="{path(benchmark)}" fill="none" stroke="#08746d" '
        'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="{path(strategy)}" fill="none" stroke="#c35431" '
        'stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    )


def write_walk_forward_dashboard(result: dict, payload: dict, path: str | Path) -> Path:
    """Render fold timing, out-of-sample returns, and provenance without a CDN."""
    periods, folds, config = result["periods"], result["folds"], result["config"]
    if not periods or not folds:
        raise ValueError("walk-forward dashboard requires complete test folds")
    synthetic = payload["synthetic"]
    label = ("SYNTHETIC DEMO · NOT MARKET EVIDENCE" if synthetic
             else "IMPORTED DATA · VERIFY SOURCE CLAIMS")
    threshold_options = "".join(
        f"<span>{threshold:g}</span>" for threshold in config["thresholds"]
    )
    fold_cards = "".join(
        '<article class="fold">'
        f'<div class="fold-rail"><span>FOLD {fold["fold"]:02d}</span>'
        f'<strong>{fold["chosen_threshold"]:g}</strong><small>score threshold</small></div>'
        '<div class="fold-body">'
        f'<div class="fold-title"><h3>{_h(fold["test_first_session"])} → '
        f'{_h(fold["test_last_period_end"])}</h3>'
        f'<span>{fold["test_strategy"]["periods"]} test intervals</span></div>'
        '<div class="fold-timing">'
        f'<div><span>Threshold chosen at</span><b>{_h(fold["threshold_chosen_at"])}</b></div>'
        f'<div><span>Latest completed training return</span>'
        f'<b>{_h(fold["latest_training_period_end"])}</b></div>'
        f'<div><span>Completed training intervals</span>'
        f'<b>{fold["train_completed_periods"]}</b></div></div>'
        '<div class="fold-returns">'
        f'<div><span>Test strategy, after costs</span>'
        f'<strong>{_pct(fold["test_strategy"]["total_return"])}</strong></div>'
        f'<div><span>Same-window benchmark</span>'
        f'<strong>{_pct(fold["test_benchmark"]["total_return"])}</strong></div>'
        f'<div><span>Training selection score</span>'
        f'<strong>{_pct(fold["train_total_return"])}</strong></div></div>'
        '</div></article>'
        for fold in folds
    )
    recent_rows = "".join(
        '<tr>'
        f'<td>{period["fold"]:02d}</td>'
        f'<td>{_h(period["executed_at"])}</td>'
        f'<td>{_h(period["period_end"])}</td>'
        f'<td>{period["chosen_threshold"]:g}</td>'
        f'<td>{period["position"]}</td>'
        f'<td>{_pct(period["net_return"])}</td>'
        f'<td>{_pct(period["benchmark_return"])}</td>'
        f'<td>{period["trading_cost"] * 10_000:.1f} bp</td>'
        '</tr>'
        for period in periods[-16:]
    )
    if synthetic:
        provenance_section = (
            '<p>These inputs are deterministic synthetic fixtures. The chart '
            'and fold returns verify the pipeline and say nothing about real markets.</p>'
        )
    else:
        provenance = payload["provenance"]
        market, observations, calendar = (provenance[key] for key in ("market", "observations", "calendar"))
        provenance_section = (
            '<dl class="source-list">'
            f'<div><dt>Market</dt><dd>{_h(market["provider"])} · '
            f'{_h(market["exchange"])} · {_h(market["currency"])} · adjusted close<br>'
            f'Retrieved {_h(market["retrieved_at"])}</dd></div>'
            f'<div><dt>Attention</dt><dd>{_h(observations["provider"])} · '
            f'{_h(observations["availability_basis"])}<br>'
            f'Retrieved {_h(observations["retrieved_at"])}</dd></div>'
            f'<div><dt>Sessions</dt><dd>{_h(calendar["provider"])} · '
            f'{_h(calendar["timezone"])}<br>'
            f'Retrieved {_h(calendar["retrieved_at"])}</dd></div></dl>'
            '<p>Provider claims, price adjustments, licensing, and survivorship '
            'still require independent review.</p>'
        )
    if payload["experiment_spec"] is None:
        spec_note = "No experiment spec attached. Treat this analysis as exploratory."
    else:
        spec = payload["experiment_spec"]
        spec_note = (
            f'Experiment spec SHA-256: <code>{_h(spec["sha256"])}</code><br>'
            f'Recorded at {_h(spec["payload"]["created_at"])}. '
            'A local timestamp does not prove the test outcomes were unseen.'
        )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Meridian · Walk-forward evaluation</title>
<style>
:root {{ --paper:#f3f0e8; --ink:#18342e; --muted:#5d7268; --line:#bbc9bd; --orange:#c35431; --teal:#08746d; --dark:#102b27; }}
* {{ box-sizing:border-box }} html {{ scroll-behavior:smooth }} body {{ margin:0;background:var(--paper);color:var(--ink);font-family:Georgia,'Times New Roman',serif }}
main {{ max-width:1240px;margin:auto;padding:28px 40px 90px }} .mono,nav,.tag,.eyebrow,th,td,.fold-rail,.fold-timing,.fold-returns span,.kpi-label,footer,code {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace }}
header {{ display:flex;justify-content:space-between;align-items:center;gap:24px;border-bottom:2px solid var(--ink);padding:0 0 18px }} .brand {{ font:700 18px ui-monospace,SFMono-Regular,monospace;letter-spacing:-.075em }} .brand em {{ color:var(--orange);font-style:normal }} nav {{ display:flex;gap:22px;font-size:11px;text-transform:uppercase;letter-spacing:.08em }} a {{ color:inherit;text-decoration:none }} a:hover,a:focus-visible {{ color:var(--orange);text-decoration:underline }}
.hero {{ display:grid;grid-template-columns:1.4fr .6fr;gap:65px;padding:70px 0 55px;align-items:end }} .eyebrow,.tag {{ font-size:11px;font-weight:700;letter-spacing:.1em;text-transform:uppercase }} .eyebrow {{ color:var(--orange) }} h1 {{ font-size:clamp(55px,7.9vw,104px);line-height:.89;letter-spacing:-.075em;font-weight:500;margin:16px 0 25px }} .dek {{ max-width:680px;font-size:20px;line-height:1.48;margin:0;color:#3e5c51 }} .hero-aside {{ border-left:3px solid var(--orange);padding:5px 0 5px 23px }} .hero-aside strong {{ display:block;font-size:28px;font-weight:500;line-height:1.13;margin:12px 0 }} .hero-aside p {{ color:var(--muted);line-height:1.5;margin:0 }}
.banner {{ background:var(--dark);color:#ecf3e7;display:flex;justify-content:space-between;gap:25px;padding:18px 24px;align-items:center }} .banner b {{ color:#f0b397 }} .banner span {{ color:#b8cfc0;font:12px ui-monospace,SFMono-Regular,monospace }}
.section {{ border-top:1px solid var(--ink);margin-top:62px;padding-top:24px }} .section-head {{ display:flex;justify-content:space-between;align-items:baseline;gap:25px;margin-bottom:24px }} h2 {{ font-size:32px;font-weight:500;letter-spacing:-.045em;margin:0 }} .section-head p {{ color:var(--muted);font:12px ui-monospace,SFMono-Regular,monospace;margin:0 }}
.kpis {{ display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--ink);border-bottom:1px solid var(--ink) }} .kpi {{ padding:25px 25px 27px 0;border-right:1px solid var(--line);margin-right:25px }} .kpi:last-child {{ border:0;margin-right:0 }} .kpi-label {{ display:block;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em }} .kpi strong {{ display:block;font-size:clamp(30px,3.4vw,47px);font-weight:500;letter-spacing:-.065em;margin:13px 0 7px }} .kpi small {{ color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace }}
.chart-panel {{ background:#e6ede5;border:1px solid var(--line);padding:30px 30px 22px;margin-top:28px }} .chart-top {{ display:flex;justify-content:space-between;gap:25px;align-items:start }} .legend {{ display:flex;gap:19px;font:12px ui-monospace,SFMono-Regular,monospace }} .legend i {{ display:inline-block;width:16px;height:3px;vertical-align:middle;margin-right:7px;background:var(--orange) }} .legend .bench {{ background:var(--teal) }} svg {{ display:block;width:100%;height:auto;margin-top:18px }} .chart-caption {{ display:flex;justify-content:space-between;color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace }}
.method-band {{ display:grid;grid-template-columns:1fr 1fr;gap:30px;margin-top:24px }} .method-band article {{ padding:20px 0;border-top:1px solid var(--line) }} .method-band b {{ font-size:16px;font-weight:500 }} .method-band p {{ color:var(--muted);font-size:14px;line-height:1.5;margin:8px 0 0 }}
.candidate-list {{ display:flex;flex-wrap:wrap;gap:8px }} .candidate-list span {{ border:1px solid var(--line);padding:7px 10px;font:12px ui-monospace,SFMono-Regular,monospace;background:#faf8f2 }}
.folds {{ border-top:2px solid var(--ink) }} .fold {{ display:grid;grid-template-columns:175px 1fr;border-bottom:1px solid var(--line);min-height:195px }} .fold-rail {{ border-right:1px solid var(--line);padding:23px 20px 23px 0 }} .fold-rail span {{ color:var(--orange);font-size:11px;letter-spacing:.1em }} .fold-rail strong {{ display:block;font:500 60px Georgia,serif;letter-spacing:-.075em;margin:10px 0 0 }} .fold-rail small {{ font-size:11px;color:var(--muted) }} .fold-body {{ padding:22px 0 22px 28px }} .fold-title {{ display:flex;justify-content:space-between;gap:20px;align-items:baseline }} .fold-title h3 {{ font-size:25px;font-weight:500;letter-spacing:-.045em;margin:0 }} .fold-title span {{ color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace;white-space:nowrap }} .fold-timing,.fold-returns {{ display:grid;grid-template-columns:1.2fr 1.2fr .8fr;gap:20px;margin-top:20px }} .fold-timing span,.fold-returns span {{ display:block;color:var(--muted);font-size:10px;line-height:1.3;text-transform:uppercase;letter-spacing:.045em;margin-bottom:7px }} .fold-timing b {{ font-size:11px;font-weight:500;overflow-wrap:anywhere }} .fold-returns {{ border-top:1px solid var(--line);padding-top:17px }} .fold-returns strong {{ font-size:22px;font-weight:500 }}
.table-scroll {{ overflow-x:auto }} table {{ border-collapse:collapse;width:100% }} th,td {{ text-align:left;white-space:nowrap;padding:13px 12px;border-bottom:1px solid var(--line);font-size:11px }} th {{ color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.055em }} th:first-child,td:first-child {{ padding-left:0 }} tbody tr:hover {{ background:#e7ede5 }} .table-note {{ color:var(--muted);font-size:13px;line-height:1.5 }}
.source-grid {{ display:grid;grid-template-columns:1fr 1fr;gap:40px }} .source-panel {{ background:var(--dark);color:#edf1e8;padding:28px }} .source-panel h3 {{ font-size:23px;font-weight:500;margin:0 0 16px }} .source-panel p {{ color:#bdcec1;line-height:1.5;font-size:14px }} .source-list {{ margin:0 }} .source-list div {{ border-top:1px solid #49645a;padding:12px 0 }} .source-list dt {{ color:#e7a588;font:11px ui-monospace,SFMono-Regular,monospace;text-transform:uppercase;margin-bottom:5px }} .source-list dd {{ margin:0;color:#e8efe5;font-size:13px;line-height:1.5;overflow-wrap:anywhere }} .audit-panel {{ padding:8px 0 }} .audit-panel p {{ color:var(--muted);font-size:15px;line-height:1.6;max-width:500px;overflow-wrap:anywhere }} .audit-panel code {{ font-size:11px;overflow-wrap:anywhere;color:var(--ink) }}
footer {{ border-top:2px solid var(--ink);display:flex;justify-content:space-between;gap:25px;margin-top:60px;padding-top:18px;font-size:11px;color:var(--muted);text-transform:uppercase }}
@media(max-width:850px) {{ main {{ padding:22px }} .hero {{ grid-template-columns:1fr;gap:28px;padding:52px 0 38px }} .kpis {{ grid-template-columns:repeat(2,1fr) }} .kpi:nth-child(2) {{ border-right:0;margin-right:0 }} .fold-timing,.fold-returns {{ grid-template-columns:1fr 1fr }} .source-grid {{ grid-template-columns:1fr }} }}
@media(max-width:580px) {{ header,nav,.banner,.section-head,.chart-top,.chart-caption,.fold-title,footer {{ flex-direction:column;align-items:start }} nav {{ gap:12px }} .banner {{ align-items:start }} .kpi {{ margin-right:10px;padding-right:10px }} .fold {{ grid-template-columns:1fr }} .fold-rail {{ display:flex;align-items:baseline;gap:12px;border-right:0;border-bottom:1px solid var(--line);padding-bottom:12px }} .fold-rail strong {{ display:inline-block;font-size:40px;margin:0 }} .fold-body {{ padding-left:0 }} .fold-timing,.fold-returns,.method-band {{ grid-template-columns:1fr }} .chart-panel {{ padding:18px 12px }} }}
</style></head><body><main>
<header><div class="brand">SIGNAL<em> / </em>MERIDIAN</div><nav aria-label="Report sections"><a href="#results">Results</a><a href="#folds">Fold ledger</a><a href="#periods">Intervals</a><a href="#sources">Sources</a></nav></header>
<section class="hero"><div><div class="eyebrow">Research note / walk-forward evaluation</div><h1>Rules chosen<br>in sequence.</h1><p class="dek">A fixed set of {_h(config['source'])} {_h(config['metric'])} thresholds for {_h(config['symbol'])}, selected from completed training returns and tested on later market intervals.</p></div><aside class="hero-aside"><div class="tag">The rule of the clock</div><strong>Train first.<br>Trade later.</strong><p>Every fold records when its threshold was chosen and when the last eligible training return ended. Fills occur at the next close.</p></aside></section>
<div class="banner"><b class="tag">{label}</b><span>{_h(config['symbol'])} · {len(folds)} complete folds · {len(periods)} out-of-sample intervals</span></div>
<section class="section" id="results"><div class="section-head"><h2>Out-of-sample readout</h2><p>Completed test folds only · costs included</p></div><div class="kpis">
<div class="kpi"><span class="kpi-label">Selected strategy</span><strong>{_pct(result['test_strategy']['total_return'])}</strong><small>Compounded net return</small></div>
<div class="kpi"><span class="kpi-label">Same-window market</span><strong>{_pct(result['test_benchmark']['total_return'])}</strong><small>Buy-and-hold benchmark</small></div>
<div class="kpi"><span class="kpi-label">Strategy drawdown</span><strong>{_pct(result['test_strategy']['max_drawdown'])}</strong><small>Peak to trough</small></div>
<div class="kpi"><span class="kpi-label">Test folds</span><strong>{len(folds)}</strong><small>{len(periods)} return intervals</small></div></div>
<div class="chart-panel"><div class="chart-top"><div><div class="eyebrow">01 / Only later test intervals</div><h2>Equity through the folds</h2></div><div class="legend"><span><i></i>Selected strategy</span><span><i class="bench"></i>Market benchmark</span></div></div>
{_equity_chart(periods)}<div class="chart-caption"><span>{_h(periods[0]['session_date'])}</span><span>Both start at 1.00× · one shared scale</span><span>{_h(periods[-1]['period_end_session_date'])}</span></div></div>
<div class="method-band"><article><b>Prespecified candidates</b><p>Thresholds were compared on each fold's completed training windows. Ties choose the lower threshold.</p><div class="candidate-list">{threshold_options}</div></article><article><b>Execution and exclusions</b><p>Decision at close; execution at the next close; return earned through the following close. {config['cost_bps']:g} bp per position change. {result['unused_tail_periods']} incomplete tail intervals excluded.</p></article></div></section>
<section class="section" id="folds"><div class="section-head"><h2>Selection ledger</h2><p>All complete folds · timestamps include UTC offset</p></div><div class="folds">{fold_cards}</div><p class="table-note">The training selection score is the chosen candidate's compounded, after-cost training return. It is not an out-of-sample result.</p></section>
<section class="section" id="periods"><div class="section-head"><h2>Recent test intervals</h2><p>Last {min(len(periods), 16)} of {len(periods)} · full ledger in CSV</p></div><div class="table-scroll"><table><caption class="table-note" style="text-align:left;padding-bottom:12px">Execution and return end times are explicit; returns include the listed position-change cost.</caption><thead><tr><th>Fold</th><th>Executed at</th><th>Return ended at</th><th>Threshold</th><th>Position</th><th>Net return</th><th>Market</th><th>Cost</th></tr></thead><tbody>{recent_rows}</tbody></table></div></section>
<section class="section" id="sources"><div class="section-head"><h2>Source & audit trail</h2><p>Inputs and plan require independent review</p></div><div class="source-grid"><div class="source-panel"><h3>Data provenance</h3>{provenance_section}</div><div class="audit-panel"><div class="eyebrow">02 / Experiment record</div><p>{spec_note}</p><div class="eyebrow">03 / Exact interval ledger</div><p>Period CSV SHA-256:<br><code>{_h(payload['periods_sha256'])}</code></p><p>Signal policy: <code>{_h(config['signal_policy'])}</code>. Source availability gates each decision; measured period end determines freshness. No result here establishes predictive power or statistical significance.</p></div></div></section>
<footer><span>Signal Meridian · reproducible local report</span><span>JSON and full period CSV accompany this page.</span></footer>
</main></body></html>"""
    path = Path(path)
    path.write_text(html, encoding="utf-8")
    return path
