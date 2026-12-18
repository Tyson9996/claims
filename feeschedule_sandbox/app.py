# -*- coding: utf-8 -*-
r"""
Fee Schedule Pricing Sandbox — local web interface.

A single-page UI for the fee-schedule pricing AGENT. The claim is pre-fed (already extracted +
CDID-reviewed upstream); the CDID has routed a held line to a generic "price per Medicare/CMS fee
schedule". This tool shows the agent deciding, step by step: which fee-schedule FAMILY, which
RELEASE (by DOS), which FILE (competitive-bidding / rural checks), which ROW + VALUE, and the final
price — with the input, decision and reasoning at every stage.

Self-contained: serves its own HTML, reuses the backend venv + .env (for Azure), runs on its own
port so it never touches the PoC backend (:8003) or the other sandboxes (:8009 / :8010).

Run:
  backend\.venv\Scripts\python.exe -m uvicorn feeschedule_sandbox.app:app --port 8011
  # then open http://localhost:8011
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", ".env"))
except Exception:
    pass

import fee_agent  # noqa: E402
import fee_data   # noqa: E402

app = FastAPI(title="Fee Schedule Pricing Sandbox")

_PREFED: Dict[str, Dict[str, Any]] = {}


def _load_prefed() -> None:
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_claim.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
        _PREFED.update(d.get("claims") or {})
    except Exception:
        pass


_load_prefed()


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return _PAGE


@app.get("/api/prefed")
async def api_prefed() -> JSONResponse:
    rel = fee_data.discover_releases()
    return JSONResponse({
        "claims": [{"claim_id": cid, "region": c.get("region"), "lob": c.get("lob"),
                    "held": c.get("lines_to_price"),
                    "directive": (c.get("cdid_directive") or {}).get("pricing_method")}
                   for cid, c in _PREFED.items()],
        "releases": [{"folder": r["folder"], "family": r["family"], "quarter": r["quarter"],
                      "year": r["year"], "effective": f"{r['effective_start']}…{r['effective_end']}",
                      "files": {k: os.path.basename(v) for k, v in r["files"].items()}} for r in rel],
    })


@app.post("/api/prefed_load")
async def api_prefed_load(req: Request) -> JSONResponse:
    body = await req.json()
    c = _PREFED.get(body.get("claim_id"))
    if not c:
        return JSONResponse({"error": "claim not pre-loaded"}, status_code=404)
    return JSONResponse(c)


@app.post("/api/price")
async def api_price(req: Request) -> JSONResponse:
    body = await req.json()
    claim = body.get("claim") or _PREFED.get(body.get("claim_id"))
    if not claim:
        return JSONResponse({"error": "no claim — supply claim_id or claim"}, status_code=400)
    try:
        result = await fee_agent.price_claim(claim, use_llm=body.get("explain", True))
    except Exception as e:
        return JSONResponse({"error": f"pricing failed: {e}"}, status_code=500)
    return JSONResponse(result)


_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fee Schedule Pricing Sandbox</title>
<style>
  :root{--bg:#0b1220;--card:#1e293b;--mut:#94a3b8;--ok:#22c55e;--bad:#ef4444;--warn:#f59e0b;--acc:#38bdf8;--pur:#a78bfa;}
  *{box-sizing:border-box} body{margin:0;font:14px/1.55 system-ui,Segoe UI,Roboto,sans-serif;background:var(--bg);color:#e2e8f0}
  header{padding:16px 22px;background:var(--card);border-bottom:1px solid #334155}
  header h1{margin:0;font-size:18px} header span{color:var(--mut);font-size:12px}
  main{max-width:1180px;margin:0 auto;padding:22px;display:grid;grid-template-columns:380px 1fr;gap:18px;align-items:start}
  .card{background:var(--card);border:1px solid #334155;border-radius:10px;padding:16px}
  .card h2{margin:0 0 12px;font-size:13px;text-transform:uppercase;letter-spacing:.5px;color:var(--acc)}
  label{display:block;font-size:12px;color:var(--mut);margin:8px 0 3px}
  select,button{font:inherit;width:100%;padding:8px 10px;border-radius:7px;border:1px solid #475569;background:#0b1220;color:#e2e8f0}
  button{background:var(--acc);color:#06283d;border:none;font-weight:700;cursor:pointer;margin-top:14px}
  button:hover{filter:brightness(1.08)} button:disabled{opacity:.5;cursor:default}
  .pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:600}
  .pill.ok{background:rgba(34,197,94,.18);color:var(--ok)} .pill.bad{background:rgba(239,68,68,.18);color:var(--bad)}
  .pill.warn{background:rgba(245,158,11,.18);color:var(--warn)} .pill.acc{background:rgba(56,189,248,.18);color:var(--acc)}
  .pill.pur{background:rgba(167,139,250,.18);color:var(--pur)}
  .kv{display:flex;justify-content:space-between;gap:10px;border-bottom:1px solid #243044;padding:5px 0;font-size:13px}
  .kv b{color:var(--mut);font-weight:500} .mut{color:var(--mut)} code{color:var(--acc)}
  .step{position:relative;border:1px solid #334155;border-radius:9px;padding:12px 14px;margin:10px 0;background:#172033}
  .step .t{font-size:12px;text-transform:uppercase;letter-spacing:.4px;color:var(--pur);font-weight:700}
  .step .d{font-size:15px;font-weight:600;margin:4px 0 6px}
  .step .r{font-size:13px;color:#cbd5e1}
  .step details{margin-top:8px} .step summary{cursor:pointer;color:var(--mut);font-size:12px}
  .step pre{white-space:pre-wrap;word-break:break-word;background:#0b1220;border:1px solid #243044;border-radius:6px;padding:8px;font:12px/1.45 ui-monospace,Consolas,monospace;color:#9fb3c8;margin:6px 0 0}
  .flag{color:var(--warn);font-size:12px;margin-top:5px}
  .lcard{border:1px solid #334155;border-radius:8px;padding:11px 13px;margin:9px 0;background:#11233a}
  .lcard.out{opacity:.62;background:#141b29}
  .big{font-size:26px;font-weight:800;color:var(--ok)}
  table{width:100%;border-collapse:collapse;font-size:12px;margin-top:6px} td,th{text-align:left;padding:4px 6px;border-bottom:1px solid #243044}
  th{color:var(--mut);font-weight:600;text-transform:uppercase;font-size:10px}
  ul.asm{margin:8px 0 0;padding-left:18px;color:var(--mut);font-size:12px} ul.asm li{margin:4px 0}
  .narr{white-space:pre-wrap;font-size:13px;background:#11233a;border:1px solid #1e4060;border-radius:8px;padding:12px;margin-top:8px}
  .tool-out{border:2px solid #22c55e;border-radius:10px;padding:14px 16px;margin:14px 0;background:#0d2318}
  .tool-out .label{font-size:10px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#22c55e;margin-bottom:6px}
  .tool-out .rate{font-size:28px;font-weight:800;color:#22c55e}
  .tool-out .meta{font-size:12px;color:#94a3b8;margin-top:4px;line-height:1.6}
  .ds-stage{border:1px dashed #475569!important;background:#111827!important;opacity:.85}
  .ds-stage .t{color:#f59e0b!important}
  .ds-banner{border:1px dashed #f59e0b;border-radius:9px;padding:11px 14px;margin:12px 0;background:#1a1200;font-size:13px;color:#fbbf24}
  .ds-banner b{font-weight:700}
</style></head><body>
<header><h1>⚙️ Fee Schedule Pricing Agent</h1>
  <span>CDID routed a held line to a generic Medicare/CMS fee schedule. The agent decides family → release → file → column → row → value → price.</span>
</header>
<main>
  <section class="card">
    <h2>Claim <span class="mut" style="text-transform:none;letter-spacing:0;font-weight:400">(pre-fed; CDID-reviewed)</span></h2>
    <label>Claim</label><select id="claimSel"></select>
    <div id="claimOut" style="margin-top:10px"></div>
    <button id="go">▶ Run pricing agent</button>
    <div id="rel" style="margin-top:14px"></div>
  </section>

  <section class="card">
    <h2>Agent decision trace</h2>
    <div id="empty" class="mut">Pick a claim and run the agent — each stage shows its input, decision and reasoning.</div>
    <div id="finalWrap" class="hide"></div>
    <div id="steps"></div>
    <div id="linesWrap"></div>
    <div id="narrWrap"></div>
    <div id="asmWrap"></div>
  </section>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>(s==null?'':String(s)).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const pill=(s,t)=>`<span class="pill ${s}">${t}</span>`;
let CLAIM=null;

async function init(){
  const d=await (await fetch('/api/prefed')).json();
  $('claimSel').innerHTML=(d.claims||[]).map(c=>`<option value="${c.claim_id}">${c.claim_id} — ${c.region||''} ${c.lob||''} (held line ${(c.held||[]).join(',')})</option>`).join('');
  $('rel').innerHTML=`<div class="mut" style="font-size:11px;border-top:1px solid #334155;padding-top:8px">Fee-schedule releases loaded in this sandbox:</div>`+
    (d.releases||[]).map(r=>`<div class="kv"><b>${r.folder}</b><span>${pill('acc',r.family)} ${r.quarter} ${r.year} · ${r.effective}</span></div>`).join('')||'<div class="flag">no releases found</div>';
  $('claimSel').onchange=loadClaim; loadClaim();
}
async function loadClaim(){
  const r=await fetch('/api/prefed_load',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({claim_id:$('claimSel').value})});
  CLAIM=await r.json();
  const dir=CLAIM.cdid_directive||{}, m=CLAIM.member||{};
  const held=(CLAIM.lines||[]).filter(l=>(CLAIM.lines_to_price||[]).includes(l.line));
  $('claimOut').innerHTML=
    `<div class="kv"><b>Claim</b><span>${CLAIM.new_claim_id} (${CLAIM.claim_number})</span></div>`+
    `<div class="kv"><b>Vendor</b><span>${esc(CLAIM.vendor_name)}</span></div>`+
    `<div class="kv"><b>Region / LOB</b><span>${CLAIM.region} · ${CLAIM.lob}</span></div>`+
    `<div class="kv"><b>Member</b><span>${esc(m.city)}, ${m.state} ${m.zip}</span></div>`+
    `<div class="kv"><b>DOS</b><span>${CLAIM.dos}</span></div>`+
    `<div class="kv"><b>POS</b><span>${CLAIM.place_of_service}</span></div>`+
    held.map(l=>`<div class="kv"><b>Held line ${l.line}</b><span><code>${l.code}</code> ${l.modifier||''} ×${l.units} · billed $${l.billed}</span></div>`).join('')+
    `<div class="kv"><b>CDID directive</b><span>${pill('pur',dir.fee_schedule_family||'?')} ${esc(dir.pricing_method)}</span></div>`+
    `<div class="mut" style="font-size:11px;margin-top:4px">${esc((CLAIM.lines.find(x=>1)||{}).procedure_desc||'')}</div>`;
}

$('go').onclick=async()=>{
  if(!CLAIM) return;
  $('go').textContent='Running agent…'; $('go').disabled=true;
  $('empty').classList.add('hide');
  try{
    const r=await fetch('/api/price',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({claim_id:$('claimSel').value,explain:true})});
    render(await r.json());
  }catch(e){ alert('Error: '+e); }
  $('go').textContent='▶ Run pricing agent'; $('go').disabled=false;
};

function render(d){
  if(d.error){ alert(d.error); return; }
  const s=d.summary||{}, io=d.integration_output||{};

  // ── Tool output box (what the PoC flow receives)
  $('finalWrap').classList.remove('hide');
  if(io.per_unit_rate!=null){
    $('finalWrap').innerHTML=
      `<div class="tool-out">`+
      `<div class="label">Tool output → returned to claim flow</div>`+
      `<div class="rate">$${Number(io.per_unit_rate).toFixed(2)} <span style="font-size:14px;font-weight:400;color:#94a3b8">per unit</span></div>`+
      `<div class="meta">`+
      `<b>${esc(io.hcpcs)}</b> · ${esc(io.short_desc)}<br>`+
      `${esc(io.release)} (${esc(io.release_quarter)}) · ${esc(io.file_used)} · column: ${esc(io.column)}`+
      `</div></div>`;
  } else {
    const statusPill=s.status==='out_of_scope'?pill('warn','OUT OF SANDBOX SCOPE'):pill('warn',(s.status||'review').toUpperCase());
    $('finalWrap').innerHTML=`<div class="step"><div class="t">Result</div><div class="d">${statusPill}</div></div>`;
  }

  // ── Stage cards
  $('steps').innerHTML=(d.stages||[]).map(st=>{
    const isDs=!!st._downstream;
    const detail={}; ['inputs','checks','llm','deterministic'].forEach(k=>{if(st[k]!=null)detail[k]=st[k];});
    const flags=(st.flags||[]).map(f=>`<div class="flag">⚠ ${esc(f)}</div>`).join('');
    const conf=st.confidence?` ${pill(st.confidence==='High'?'ok':st.confidence==='Medium'?'warn':'bad',st.confidence)}`:'';
    const agree=st.agreement===false?' '+pill('warn','LLM/rule differ'):st.agreement===true?' '+pill('ok','LLM+rule agree'):'';
    return `<div class="step${isDs?' ds-stage':''}">`+
      (isDs?`<div style="font-size:10px;font-weight:700;letter-spacing:.05em;color:#f59e0b;margin-bottom:4px">NOT RETURNED BY TOOL — CLAIM FLOW HANDLES THIS</div>`:'')+
      `<div class="t">${esc(st.title)}${conf}${agree}</div>`+
      `<div class="d">${esc(st.decision)}</div>`+
      `<div class="r">${esc(st.reasoning||'')}</div>${flags}`+
      (Object.keys(detail).length?`<details><summary>inputs / checks</summary><pre>${esc(JSON.stringify(detail,null,2))}</pre></details>`:'')+
      `</div>`;
  }).join('');

  // ── Downstream preview table (shown for reference only)
  const lines=(d.lines||[]).filter(p=>p.in_scope && p.allowed!=null);
  $('linesWrap').innerHTML = lines.length
    ? `<div class="ds-banner"><b>Downstream calculation preview</b> — shown for reference only; this is what the claim flow computes using the per-unit rate above.<br>`+
      lines.map(p=>`$${p.per_unit_rate}/unit × ${p.units} units = $${p.fs_total} → billed $${p.billed} → <b>allowed $${p.allowed}</b> [${esc(p.pricing_basis)}]`).join('<br>')+
      `</div>` : '';

  $('narrWrap').innerHTML = d.narrative
    ? `<h2 style="margin:18px 0 0;font-size:13px;text-transform:uppercase;letter-spacing:.5px;color:#38bdf8">Examiner walkthrough <span class="mut" style="text-transform:none;letter-spacing:0;font-weight:400">(AI narration of the trace)</span></h2><div class="narr">${esc(d.narrative)}</div>` : '';

  $('asmWrap').innerHTML = (d.assumptions||[]).length
    ? `<h2 style="margin:18px 0 0;font-size:13px;text-transform:uppercase;letter-spacing:.5px;color:#f59e0b">Assumptions</h2><ul class="asm">${d.assumptions.map(a=>`<li>${esc(a)}</li>`).join('')}</ul>` : '';
}
init();
</script></body></html>"""
