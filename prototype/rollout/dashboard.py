"""Operator dashboard: what the Operator watches during a rollout (requirement 11).

Owner: Hao. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
import html
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from .core import DB, iso

router = APIRouter()


@router.get("/api/demo/dashboard", tags=["Demo helpers"], response_class=HTMLResponse,
         summary="HTML dashboard for the Operator, refreshes every 5 s (not part of the brief; no login in the demo)")
def dashboard(campaignId: Optional[str] = None):
    cs = list(DB["campaigns"].values())
    if not cs:
        return HTMLResponse("<p style='font-family:sans-serif'>No campaign yet. Create and start one in /docs.</p>")
    c = DB["campaigns"].get(campaignId or "") or cs[-1]
    p = _json(progress(c["id"]))["data"]
    o = p["observability"]
    e = html.escape
    color = {"RUNNING": "#0E9AA7", "PAUSED": "#E76F51", "COMPLETED": "#2A9D8F", "ABORTED": "#6C757D"}.get(p["status"], "#5C7A99")
    fr, thr = p["failureRatePercent"], p["failureThresholdPercent"]
    bar = min(100, (fr or 0) / thr * 100) if thr else 0
    cells = "".join(f"<th>{s}</th>" for s in STATUSES)
    rows = "".join(
        f"<tr><td>Wave {w['waveNo']} · {w['percent']}%</td><td>{e(w['status'])}</td>"
        + "".join(f"<td>{w['counts'][s] or ''}</td>" for s in STATUSES)
        + f"<td>{'' if w['successRatePercent'] is None else str(w['successRatePercent']) + '%'}</td>"
        + f"<td>{e(w['gate'][0] + ' · ' + str(w['gate'][1].get('reason', ''))) if w['gate'] else ''}</td></tr>"
        for w in p["waves"])
    strata = "".join(f"<tr><td>{e(s['fromVersion'])}</td><td>{s['tasks']}</td><td>{s['finished']}</td><td>{s['incidents']}</td>"
                     f"<td>{'' if s['failureRatePercent'] is None else str(s['failureRatePercent']) + '%'}</td></tr>"
                     for s in o["byFromVersion"])
    errs_ = "".join(f"<li><code>{e(x['code'])}</code> × {x['count']}</li>" for x in o["topErrors"]) or "<li>none yet</li>"
    sig = "".join(f"<li><b>{e(x['code'])}</b> – {e(x['detail'])}</li>" for x in o["stopSignals"]) or "<li class=ok>No stop signals</li>"
    opts = "".join(f"<option value='{e(x['id'])}' {'selected' if x['id'] == c['id'] else ''}>{e(x['name'])} ({e(x['id'])})</option>" for x in cs)
    page = f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta http-equiv=refresh content=5>
<title>Dashboard campaign</title><style>
body{{font-family:Arial,sans-serif;margin:24px;color:#0F2A43;background:#fff}} h1{{font-size:22px;margin:0 0 4px}}
.row{{display:flex;gap:14px;flex-wrap:wrap;margin:14px 0}} .card{{background:#EEF3F7;border-radius:6px;padding:12px 16px;min-width:150px}}
.big{{font-size:26px;font-weight:bold}} .lbl{{font-size:12px;color:#5C7A99}} table{{border-collapse:collapse;font-size:13px;margin-top:6px}}
th,td{{border-bottom:1px solid #D5DEE7;padding:4px 8px;text-align:center}} td:first-child,td:nth-child(2){{white-space:nowrap}} th{{background:#0F2A43;color:#fff;font-weight:normal}}
.meter{{height:10px;background:#D5DEE7;border-radius:5px;width:220px;margin-top:6px}} .meter div{{height:10px;border-radius:5px;background:{'#E76F51' if bar >= 70 else '#0E9AA7'}}}
.sig li{{color:#B23A1E}} .ok{{color:#2A9D8F!important}} .cols{{display:flex;gap:28px;flex-wrap:wrap}}
</style></head><body>
<form><select name=campaignId onchange=this.form.submit()>{opts}</select></form>
<h1>{e(c['name'])} <span style="color:{color}">● {e(p['status'])}</span></h1>
<div class=lbl>{e(p['campaignType'])} · firmware {e(DB['firmware'][c['firmwareId']]['versionNo'])} · group {e(c['targetGroupId'])}
{(' · paused because: <b>' + e(p['pausedReason']) + '</b>') if p['pausedReason'] else ''}</div>
<div class=row>
<div class=card><div class=lbl>Failure rate / threshold</div><div class=big>{'–' if fr is None else fr}% / {thr}%</div><div class=meter><div style="width:{bar:.0f}%"></div></div></div>
<div class=card><div class=lbl>Success</div><div class=big>{'–' if p['successRatePercent'] is None else str(p['successRatePercent']) + '%'}</div><div class=lbl>{p['finished']} tasks with a result</div></div>
<div class=card><div class=lbl>Current wave</div><div class=big>{p['currentWave'] or '–'}</div><div class=lbl>{len(p['waves'])} waves</div></div>
<div class=card><div class=lbl>Download slots in use</div><div class=big>{p['downloadSlots']['used']} / {p['downloadSlots']['max']}</div></div>
<div class=card><div class=lbl>Unreconciled TIMEOUTs</div><div class=big>{o['timeoutsUnresolved']}</div><div class=lbl>silent after install: {o['silentAfterInstall']}</div></div>
</div>
<h3>By wave</h3><table><tr><th>Wave</th><th>Status</th>{cells}<th>Success</th><th>Gate</th></tr>{rows}</table>
<div class=cols><div><h3>By source version (stratum)</h3><table><tr><th>Source</th><th>Tasks</th><th>With result</th><th>Incidents</th><th>Failure rate</th></tr>{strata}</table></div>
<div><h3>Top error codes</h3><ul>{errs_}</ul></div>
<div><h3>Stop signals</h3><ul class=sig>{sig}</ul></div></div>
<p class=lbl>Demo clock: {e(iso())} · every number derived from device_tasks, not stored</p></body></html>"""
    return HTMLResponse(page)


# Cross-module imports go last so the modules can call each other without circular-import errors.
from .campaigns import STATUSES, progress  # noqa: E402
from .demo import _json  # noqa: E402
