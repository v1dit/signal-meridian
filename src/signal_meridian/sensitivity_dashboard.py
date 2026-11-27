"""Offline matrix view of every prespecified sensitivity scenario."""

from html import escape
from itertools import product
from pathlib import Path


def _h(value: object) -> str:
    return escape(str(value), quote=True)


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return "0.00%" if abs(value) < 0.00005 else f"{value:+.2%}"


def _pp(value: float) -> str:
    return "0.00 pp" if abs(value) < 0.00005 else f"{value * 100:+.2f} pp"


def _matrix(result: dict) -> str:
    config, grid = result["config"], result["grid"]
    by_key = {(row["history"], row["threshold"], row["cost_bps"]): row for row in grid}
    expected = set(product(config["histories"], config["thresholds"], config["costs_bps"]))
    if len(by_key) != len(grid) or set(by_key) != expected:
        raise ValueError("sensitivity grid does not match its configured candidates")
    scale = max(abs(row["test_return_gap"]) for row in grid) or 1.0
    panels = []
    for cost in config["costs_bps"]:
        headings = "".join(f"<th scope='col'>{threshold:g}</th>" for threshold in config["thresholds"])
        rows = []
        for history in config["histories"]:
            cells = []
            for threshold in config["thresholds"]:
                gap = by_key[(history, threshold, cost)]["test_return_gap"]
                alpha = 0.07 + 0.30 * abs(gap) / scale
                color = f"rgba(8,116,109,{alpha:.3f})" if gap > 0 else f"rgba(195,84,49,{alpha:.3f})"
                if gap == 0:
                    color = "transparent"
                cells.append(f'<td style="background:{color}" aria-label="{_pp(gap)}">{_pp(gap)}</td>')
            rows.append(f"<tr><th scope='row'>{history}</th>{''.join(cells)}</tr>")
        panels.append(
            '<section class="matrix-panel">'
            f'<div class="matrix-heading"><h3>{cost:g} bp</h3><span>One-way position-change cost</span></div>'
            '<p class="scroll-hint">Scroll sideways for every threshold →</p>'
            '<div class="table-scroll"><table class="matrix"><caption>Test return gap by history and threshold'
            f' at {cost:g} basis points cost</caption><thead><tr><th scope="col">History ↓ / threshold →</th>'
            f'{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>'
        )
    return "".join(panels)


def write_sensitivity_dashboard(result: dict, payload: dict, path: str | Path) -> Path:
    """Show the complete grid with one color scale and no test-winner selection."""
    config, window, grid = result["config"], result["common_window"], result["grid"]
    if not grid:
        raise ValueError("sensitivity dashboard requires a nonempty grid")
    matrix = _matrix(result)
    breadth = result["breadth"]
    if breadth["scenario_count"] != len(grid) or breadth["unique_rules"] != (
        len(config["histories"]) * len(config["thresholds"])
    ):
        raise ValueError("sensitivity breadth does not match the grid")
    breadth_rows = "".join(
        '<tr>'
        f'<th scope="row">{item["cost_bps"]:g} bp</th>'
        f'<td>{item["above_benchmark"]}</td>'
        f'<td>{item["equal_to_benchmark"]}</td>'
        f'<td>{item["below_benchmark"]}</td>'
        '</tr>'
        for item in breadth["by_cost"]
    )
    synthetic = payload["synthetic"]
    label = ("SYNTHETIC DEMO · NOT MARKET EVIDENCE" if synthetic
             else "IMPORTED DATA · VERIFY SOURCE CLAIMS")
    benchmark_values = {row["test_benchmark_return"] for row in grid}
    if len(benchmark_values) != 1:
        raise ValueError("sensitivity grid must share one test benchmark")
    benchmark = next(iter(benchmark_values))
    ledger_rows = "".join(
        '<tr>'
        f'<td>{row["history"]}</td><td>{row["threshold"]:g}</td><td>{row["cost_bps"]:g}</td>'
        f'<td>{_pct(row["train_total_return"])}</td>'
        f'<td>{_pct(row["test_total_return"])}</td>'
        f'<td>{_pct(row["test_benchmark_return"])}</td>'
        f'<td>{_pp(row["test_return_gap"])}</td>'
        f'<td>{_pct(row["test_max_drawdown"])}</td>'
        f'<td>{row["test_exposure"]:.1%}</td>'
        f'<td>{row["test_turnover"]}</td>'
        f'<td>{_pct(row["test_total_cost"])}</td>'
        '</tr>'
        for row in grid
    )
    if synthetic:
        source_note = (
            '<p>Deterministic synthetic inputs verify that the grid, cost model, '
            'and reporting code run. They provide no real-market evidence.</p>'
        )
    else:
        provenance = payload["provenance"]
        market, observations, calendar = (provenance[key] for key in ("market", "observations", "calendar"))
        source_note = (
            '<dl class="sources">'
            f'<div><dt>Market</dt><dd>{_h(market["provider"])} · {_h(market["exchange"])} · '
            f'{_h(market["currency"])} · adjusted close<br>Retrieved {_h(market["retrieved_at"])}</dd></div>'
            f'<div><dt>Attention</dt><dd>{_h(observations["provider"])} · '
            f'{_h(observations["availability_basis"])}<br>'
            f'Retrieved {_h(observations["retrieved_at"])}</dd></div>'
            f'<div><dt>Sessions</dt><dd>{_h(calendar["provider"])} · '
            f'{_h(calendar["timezone"])}<br>Retrieved {_h(calendar["retrieved_at"])}</dd></div></dl>'
            '<p>Provider claims, licensing, corporate actions, and survivorship '
            'need independent verification.</p>'
        )
    if payload["experiment_spec"] is None:
        spec_note = "No experiment spec attached. Treat the grid as exploratory."
    else:
        spec = payload["experiment_spec"]
        spec_note = (
            f'Experiment spec SHA-256: <code>{_h(spec["sha256"])}</code><br>'
            f'Recorded at {_h(spec["payload"]["created_at"])}. '
            'A local timestamp does not prove prior commitment.'
        )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Meridian · Sensitivity grid</title><style>
:root {{ --paper:#f3f0e8;--ink:#18342e;--muted:#5d7268;--line:#bbc9bd;--orange:#c35431;--teal:#08746d;--dark:#102b27 }}
* {{ box-sizing:border-box }} html {{ scroll-behavior:smooth }} body {{ margin:0;background:var(--paper);color:var(--ink);font-family:Georgia,'Times New Roman',serif }} main {{ max-width:1240px;margin:auto;padding:28px 40px 90px }}
nav,.brand,.eyebrow,.banner,.micro,th,td,dt,code,footer,.matrix-heading span {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace }}
header {{ display:flex;justify-content:space-between;align-items:center;gap:20px;border-bottom:2px solid var(--ink);padding-bottom:18px }} .brand {{ font-size:18px;font-weight:700;letter-spacing:-.075em }} .brand em {{ color:var(--orange);font-style:normal }} nav {{ display:flex;gap:22px;font-size:11px;text-transform:uppercase;letter-spacing:.08em }} a {{ color:inherit;text-decoration:none }} a:hover,a:focus-visible {{ color:var(--orange);text-decoration:underline }}
.hero {{ padding:70px 0 52px;display:grid;grid-template-columns:1.3fr .7fr;gap:65px;align-items:end }} .eyebrow {{ color:var(--orange);font-size:11px;font-weight:700;letter-spacing:.1em;text-transform:uppercase }} h1 {{ font-size:clamp(56px,8vw,105px);line-height:.88;letter-spacing:-.075em;font-weight:500;margin:17px 0 26px }} .dek {{ font-size:20px;line-height:1.47;color:#3e5c51;max-width:660px;margin:0 }} .hero-note {{ border-left:3px solid var(--orange);padding:5px 0 5px 22px }} .hero-note strong {{ display:block;font-size:30px;line-height:1.14;font-weight:500;margin:10px 0 }} .hero-note p {{ color:var(--muted);line-height:1.5;margin:0 }}
.banner {{ background:var(--dark);color:#ecf3e7;display:flex;justify-content:space-between;gap:24px;padding:18px 24px;font-size:11px;letter-spacing:.06em;text-transform:uppercase }} .banner b {{ color:#f0b397 }} .banner span {{ color:#b8cfc0 }}
.section {{ border-top:1px solid var(--ink);margin-top:62px;padding-top:24px }} .section-head {{ display:flex;justify-content:space-between;align-items:baseline;gap:22px;margin-bottom:24px }} h2 {{ font-size:32px;font-weight:500;letter-spacing:-.045em;margin:0 }} .section-head p {{ color:var(--muted);font:12px ui-monospace,SFMono-Regular,monospace;margin:0 }}
.facts {{ display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--ink);border-bottom:1px solid var(--ink) }} .fact {{ border-right:1px solid var(--line);margin-right:24px;padding:24px 24px 25px 0 }} .fact:last-child {{ border:0;margin:0 }} .fact span {{ display:block;color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace;text-transform:uppercase;letter-spacing:.06em }} .fact strong {{ display:block;font-size:clamp(31px,3.5vw,46px);font-weight:500;letter-spacing:-.06em;margin:14px 0 7px }} .fact small {{ color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace }}
.method {{ display:grid;grid-template-columns:1fr 1fr;gap:35px;margin-top:26px }} .method article {{ border-top:1px solid var(--line);padding:18px 0 }} .method b {{ font-weight:500;font-size:17px }} .method p {{ color:var(--muted);font-size:14px;line-height:1.5;margin:8px 0 }}
.legend {{ display:flex;gap:16px;flex-wrap:wrap;color:var(--muted);font:12px ui-monospace,SFMono-Regular,monospace }} .swatch {{ display:inline-block;width:16px;height:12px;vertical-align:middle;margin-right:6px;border:1px solid #adc0b6 }} .swatch.positive {{ background:rgba(8,116,109,.3) }} .swatch.negative {{ background:rgba(195,84,49,.3) }}
.matrix-stack {{ display:grid;grid-template-columns:minmax(0,1fr);gap:24px }} .matrix-panel {{ min-width:0;border:1px solid var(--line);background:#faf8f2;padding:22px 25px 28px }} .matrix-heading {{ display:flex;align-items:baseline;justify-content:space-between;gap:22px;border-bottom:1px solid var(--ink);padding-bottom:14px;margin-bottom:12px }} .matrix-heading h3 {{ font-size:29px;font-weight:500;letter-spacing:-.045em;margin:0 }} .matrix-heading span {{ color:var(--muted);font-size:11px }} .table-scroll {{ max-width:100%;overflow-x:auto }} table {{ border-collapse:collapse;width:100% }} .matrix {{ table-layout:fixed }} .sr-only,.matrix caption {{ position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0 }} .scroll-hint {{ display:none }} th,td {{ text-align:left;border-bottom:1px solid var(--line);padding:12px 10px;font-size:11px;white-space:nowrap }} th {{ color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.055em }} .matrix th:first-child {{ min-width:185px;width:185px }} .matrix td {{ text-align:center;font-weight:700;color:var(--ink) }} .matrix thead th:not(:first-child) {{ text-align:center }} .matrix tbody th {{ font-size:13px;color:var(--ink) }} .matrix tr:last-child td,.matrix tr:last-child th {{ border-bottom:0 }} .ledger tbody tr:hover {{ background:#e8eee6 }}
.audit {{ display:grid;grid-template-columns:1fr 1fr;gap:40px }} .source-panel {{ background:var(--dark);color:#eaf0e6;padding:28px }} .source-panel h3 {{ font-size:24px;font-weight:500;margin:0 0 16px }} .source-panel p {{ color:#bdcec1;font-size:14px;line-height:1.5 }} .sources {{ margin:0 }} .sources div {{ border-top:1px solid #49645a;padding:12px 0 }} .sources dt {{ color:#e7a588;font-size:11px;text-transform:uppercase;margin-bottom:5px }} .sources dd {{ margin:0;font-size:13px;line-height:1.5;overflow-wrap:anywhere }} .audit-note p {{ color:var(--muted);font-size:15px;line-height:1.6;overflow-wrap:anywhere }} code {{ font-size:11px;overflow-wrap:anywhere;color:var(--ink) }} footer {{ border-top:2px solid var(--ink);display:flex;justify-content:space-between;gap:24px;margin-top:60px;padding-top:18px;color:var(--muted);font-size:11px;text-transform:uppercase }}
@media(max-width:850px) {{ main {{ padding:22px }} .hero {{ grid-template-columns:1fr;gap:30px;padding:52px 0 40px }} .facts {{ grid-template-columns:repeat(2,1fr) }} .fact:nth-child(2) {{ border:0;margin:0 }} .method,.audit {{ grid-template-columns:1fr }} .matrix {{ min-width:600px }} .scroll-hint {{ display:block;color:var(--muted);font:11px ui-monospace,SFMono-Regular,monospace;margin:0 0 12px }} }}
@media(max-width:580px) {{ header,nav,.banner,.section-head,.matrix-heading,footer {{ flex-direction:column;align-items:start }} nav {{ gap:12px }} .banner {{ line-height:1.5 }} .fact {{ margin-right:10px;padding-right:10px }} .matrix-panel {{ padding:18px 12px }} }}
</style></head><body><main>
<header><div class="brand">SIGNAL<em> / </em>MERIDIAN</div><nav aria-label="Report sections"><a href="#design">Design</a><a href="#matrix">Matrix</a><a href="#ledger">Full ledger</a><a href="#sources">Sources</a></nav></header>
<section class="hero"><div><div class="eyebrow">Research note / sensitivity analysis</div><h1>Every rule<br>under stress.</h1><p class="dek">A complete grid of {_h(config['source'])} {_h(config['metric'])} rules for {_h(config['symbol'])}, evaluated on the same train and test return intervals.</p></div><aside class="hero-note"><div class="eyebrow">The rule of the grid</div><strong>All cells shown.<br>No test winner.</strong><p>This is a descriptive stress check. Changing the grid after seeing test results would reuse the held-out data.</p></aside></section>
<div class="banner"><b>{label}</b><span>{len(grid)} grid scenarios · one matched test window</span></div>
<section class="section" id="design"><div class="section-head"><h2>Common evaluation window</h2><p>One benchmark and identical return intervals</p></div><div class="facts">
<div class="fact"><span>Rule combinations</span><strong>{len(grid)}</strong><small>{len(config['histories'])} histories × {len(config['thresholds'])} thresholds × {len(config['costs_bps'])} costs</small></div>
<div class="fact"><span>Training intervals</span><strong>{window['train_periods']}</strong><small>Same count in every cell</small></div>
<div class="fact"><span>Test intervals</span><strong>{window['test_periods']}</strong><small>Same count in every cell</small></div>
<div class="fact"><span>Market test return</span><strong>{_pct(benchmark)}</strong><small>Same benchmark in every cell</small></div></div>
<div class="method"><article><b>Return window</b><p>First fill {_h(window['first_execution'])}; final return end {_h(window['last_period_end'])}. Test begins on the exchange session dated {_h(config['test_start'])}.</p></article><article><b>Reading the gap</b><p>Each gap is the strategy's compounded test return minus the same-window market return, in percentage points. Color uses one symmetric scale across every cost panel.</p></article></div></section>
<section class="section" id="matrix"><div class="section-head"><h2>The full test matrix</h2><p>No sorting by test return</p></div><div class="legend"><span><i class="swatch negative"></i>Below market</span><span><i class="swatch positive"></i>Above market</span><span>Shade intensity shares one scale across all panels; numbers are shown to 0.01 pp.</span></div><div class="matrix-stack" style="margin-top:22px">{matrix}</div><p class="micro" style="color:var(--muted);font-size:12px;line-height:1.5">Rows are history lengths; columns are score thresholds. Each panel changes only the cost assumption. The grid is descriptive and does not correct for multiple testing.</p></section>
<section class="section" id="breadth"><div class="section-head"><h2>Pattern across the grid</h2><p>Counts of unique rules at each cost</p></div><div class="method"><article><b>Test gap sign by cost</b><p>Each history–threshold pair is counted once per cost. The gap compares compounded test returns on the same market intervals.</p><div class="table-scroll"><table><caption class="sr-only">Number of rules above, equal to, and below the market benchmark for each cost assumption</caption><thead><tr><th>Cost</th><th>Above market</th><th>Equal</th><th>Below market</th></tr></thead><tbody>{breadth_rows}</tbody></table></div></article><article><b>Across all costs</b><p>{breadth['above_benchmark_at_all_costs']} of {breadth['unique_rules']} rules are above the benchmark at every tested cost; {breadth['below_benchmark_at_all_costs']} are below at every cost.</p><p>Rules share a source and return windows, so these counts are correlated and are not p-values or a multiple-testing correction. A positive gap can come from holding cash in a falling market.</p></article></div></section>
<section class="section" id="ledger"><div class="section-head"><h2>Every scenario</h2><p>All {len(grid)} rows · ordered by candidate settings</p></div><p style="color:var(--muted);font:12px ui-monospace,SFMono-Regular,monospace;line-height:1.5">Training and test returns are separate. Cost sum is the sum of interval deductions, before compounding.</p><p class="scroll-hint">Scroll sideways for the complete ledger →</p><div class="table-scroll"><table class="ledger"><caption class="sr-only">Full sensitivity grid with train and test metrics</caption><thead><tr><th>History</th><th>Threshold</th><th>Cost bp</th><th>Train net</th><th>Test net</th><th>Market</th><th>Gap</th><th>Drawdown</th><th>Exposure</th><th>Turnover</th><th>Cost sum</th></tr></thead><tbody>{ledger_rows}</tbody></table></div></section>
<section class="section" id="sources"><div class="section-head"><h2>Source & audit trail</h2><p>Results require independent interpretation</p></div><div class="audit"><div class="source-panel"><h3>Data provenance</h3>{source_note}</div><div class="audit-note"><div class="eyebrow">01 / Experiment record</div><p>{spec_note}</p><div class="eyebrow">02 / Exact grid ledger</div><p>Grid CSV SHA-256:<br><code>{_h(payload['grid_sha256'])}</code></p><p>Signal policy: <code>{_h(config['signal_policy'])}</code>. Availability gates each source value; observed period end determines freshness. No cell alone establishes predictive power or statistical significance.</p></div></div></section>
<footer><span>Signal Meridian · reproducible local report</span><span>JSON and full grid CSV accompany this page.</span></footer>
</main></body></html>"""
    path = Path(path)
    path.write_text(html, encoding="utf-8")
    return path
