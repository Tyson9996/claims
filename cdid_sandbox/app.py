# -*- coding: utf-8 -*-
r"""
CDID Review Sandbox — local web interface.

A single-page UI to test the adaptive CDID reader/reviewer:
  1) Upload a CDID (Excel or PDF) -> load_cdid() picks the adapter (known / synonym / LLM / pdf-llm)
     and returns the canonical schema; the page shows the parse summary.
  2) Enter a claim (LOB, DOS, TIN, NPI, codes) -> review() runs against the loaded CDID.

Self-contained: serves its own HTML, reuses the backend venv (fastapi/openpyxl/pypdf), and runs on its
own port so it never touches the PoC backend (:8003). Does NOT modify cdid_reader / cdid_reviewer.

Run:
  backend\.venv\Scripts\python.exe -m uvicorn cdid_sandbox.app:app --port 8009
  # then open http://localhost:8009
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from typing import Any, Dict

from fastapi import FastAPI, UploadFile, File, Request
from fastapi.responses import HTMLResponse, JSONResponse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Load the backend's .env so the LLM-backed paths (explainer, loader's llm/pdf tiers) have Azure creds.
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", ".env"))
except Exception:
    pass
from cdid_loader import load_cdid          # adaptive: excel known/synonym/llm + pdf
from cdid_reviewer import review
from cdid_explainer import explain_review   # LLM plain-language summary of the deterministic review

app = FastAPI(title="CDID Review Sandbox")

# In-memory cache: token (content hash) -> parsed canonical CDID. Lets you review many claims against the
# same upload without re-parsing (and without re-paying for the LLM/PDF tiers).
_CACHE: Dict[str, Dict[str, Any]] = {}

# PRE-FED claim data — the claim is already extracted upstream (a separate step), so this tool does NOT
# upload it. It ships with the in-scope claim(s) in sample_claims.json (PRP10-scoped by claim_loader) and
# references the right fields itself when reviewing the CDID.
_PREFED: Dict[str, Dict[str, Any]] = {}
_PREFED_HOLD = "PRP10"


def _load_prefed() -> None:
    import json
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_claims.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
        _PREFED.update(d.get("claims") or {})
        globals()["_PREFED_HOLD"] = d.get("hold_code") or "PRP10"
    except Exception:
        pass


_load_prefed()


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return _PAGE


@app.post("/api/load")
async def api_load(file: UploadFile = File(...)) -> JSONResponse:
    """Parse an uploaded CDID -> canonical schema. Cached by content hash; returns a summary + token."""
    data = await file.read()
    token = hashlib.sha1(data).hexdigest()[:16]
    if token not in _CACHE:
        suffix = os.path.splitext(file.filename or "")[1].lower() or ".xlsx"
        fd, path = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        try:
            with open(path, "wb") as fh:
                fh.write(data)
            cdid = await load_cdid(path)
            cdid["file"] = file.filename or cdid.get("file")
            _CACHE[token] = cdid
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    c = _CACHE[token]
    ci = c.get("case_info") or {}
    return JSONResponse({
        "token": token,
        "file": c.get("file"),
        "parse_mode": c.get("parse_mode"),
        "confidence": c.get("confidence"),
        "error": c.get("error"),
        "case_info": {k: ci.get(k) for k in
                      ("vendor_name", "ftin", "primary_specialty", "effective_date",
                       "renewal_date", "agreement_type", "cdid_number")},
        "lobs": list((c.get("pricing") or {}).keys()),
        "rule_counts": {k: len((v or {}).get("rules") or []) for k, v in (c.get("pricing") or {}).items()},
        "vendor_locations": c.get("vendor_locations") or [],
    })


@app.get("/api/prefed")
async def api_prefed() -> JSONResponse:
    """The pre-loaded, already-extracted claim(s) this tool reviews (no upload needed)."""
    return JSONResponse({"hold_code": _PREFED_HOLD, "claims": [
        {"claim": cid, "region": c.get("region"), "lob": c.get("lob"),
         "hold_level": c.get("hold_level"), "lines_to_price": c.get("lines_to_price")}
        for cid, c in _PREFED.items()]})


@app.post("/api/prefed_load")
async def api_prefed_load(req: Request) -> JSONResponse:
    """Return the full pre-fed, PRP10-scoped claim for a claim id."""
    body = await req.json()
    c = _PREFED.get(body.get("claim_id"))
    if not c:
        return JSONResponse({"error": "claim not pre-loaded"}, status_code=404)
    return JSONResponse(c)


@app.post("/api/review")
async def api_review(req: Request) -> JSONResponse:
    """Review a claim against a previously loaded CDID (by token)."""
    body = await req.json()
    token = body.get("token")
    claim = body.get("claim") or {}
    cdid = _CACHE.get(token)
    if not cdid:
        return JSONResponse({"error": "CDID not loaded — upload a file first."}, status_code=400)
    try:
        result = review(cdid, claim)
    except Exception as e:  # surface, never 500-crash the sandbox
        return JSONResponse({"error": f"review failed: {e}"}, status_code=500)
    if body.get("explain", True):                       # LLM narrative (fail-safe; deterministic stands alone)
        result["explanation"] = await explain_review(result)
    return JSONResponse(result)


_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CDID Review Sandbox</title>
<style>
  :root{--bg:#0f172a;--card:#1e293b;--mut:#94a3b8;--ok:#22c55e;--bad:#ef4444;--warn:#f59e0b;--acc:#38bdf8;}
  *{box-sizing:border-box} body{margin:0;font:14px/1.5 system-ui,Segoe UI,Roboto,sans-serif;background:#0b1220;color:#e2e8f0}
  header{padding:16px 22px;background:var(--card);border-bottom:1px solid #334155}
  header h1{margin:0;font-size:18px} header span{color:var(--mut);font-size:12px}
  main{max-width:1100px;margin:0 auto;padding:22px;display:grid;grid-template-columns:1fr 1fr;gap:18px}
  .card{background:var(--card);border:1px solid #334155;border-radius:10px;padding:16px}
  .card h2{margin:0 0 12px;font-size:14px;text-transform:uppercase;letter-spacing:.5px;color:var(--acc)}
  label{display:block;font-size:12px;color:var(--mut);margin:8px 0 3px}
  input,textarea,button{font:inherit;width:100%;padding:8px 10px;border-radius:7px;border:1px solid #475569;background:#0b1220;color:#e2e8f0}
  textarea{min-height:84px;font-family:ui-monospace,Consolas,monospace;font-size:13px}
  .row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  button{background:var(--acc);color:#06283d;border:none;font-weight:600;cursor:pointer;margin-top:12px}
  button:hover{filter:brightness(1.08)} button:disabled{opacity:.5;cursor:default}
  .pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:600}
  .pill.ok{background:rgba(34,197,94,.18);color:var(--ok)} .pill.bad{background:rgba(239,68,68,.18);color:var(--bad)}
  .pill.warn{background:rgba(245,158,11,.18);color:var(--warn)} .pill.acc{background:rgba(56,189,248,.18);color:var(--acc)}
  .kv{display:flex;justify-content:space-between;border-bottom:1px solid #243044;padding:5px 0;font-size:13px}
  .kv b{color:var(--mut);font-weight:500}
  table{width:100%;border-collapse:collapse;font-size:13px} th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #243044;vertical-align:top}
  th{color:var(--mut);font-weight:600;font-size:11px;text-transform:uppercase}
  .mut{color:var(--mut)} .full{grid-column:1/3} .hide{display:none} code{color:var(--acc)}
  .drop{border:1.5px dashed #475569;border-radius:8px;padding:14px;text-align:center;color:var(--mut);cursor:pointer}
  .drop:hover{border-color:var(--acc)} .flag{color:var(--warn);font-size:12px}
  .lcard{border:1px solid #334155;border-radius:8px;padding:11px 13px;margin:9px 0;background:#172033}
  .lcard .lhead{font-size:14px;margin-bottom:2px} .lcard .action{margin-top:7px;font-size:13px}
  .lcard ul.reasons{margin:7px 0 2px;padding-left:18px;color:var(--mut);font-size:12px}
  .lcard ul.reasons li{margin:2px 0}
  h2 .sub{font-size:11px;text-transform:none;letter-spacing:0;color:var(--mut);font-weight:400}
</style></head><body>
<header><h1>CDID Review Sandbox</h1>
  <span>Upload a CDID (Excel or PDF) &middot; enter a claim &middot; review against the contract. The reviewer is format-agnostic.</span>
</header>
<main>
  <section class="card">
    <h2>1 &middot; CDID</h2>
    <div id="drop" class="drop">Click to choose a CDID file (.xlsx / .xls / .pdf)</div>
    <input id="file" type="file" accept=".xlsx,.xls,.pdf" class="hide">
    <div id="cdidOut" class="hide" style="margin-top:12px"></div>
  </section>

  <section class="card">
    <h2>2 &middot; Claim <span class="mut" style="font-size:11px;text-transform:none;letter-spacing:0">— pre-loaded (already extracted upstream; no upload)</span></h2>
    <div class="row">
      <div><label>Claim (New Claim #)</label><select id="claimSel"></select></div>
      <div><label>Hold</label><input id="holdCode" value="PRP10" readonly></div>
    </div>
    <div id="intake" class="hide" style="margin:10px 0"></div>
    <div class="mut" style="font-size:12px;border-top:1px solid #334155;padding-top:10px;margin-top:6px">Claim fields (from the pre-fed data):</div>
    <div class="row">
      <div><label>Line of Business</label><input id="lob" value="Commercial"></div>
      <div><label>Date of Service (YYYYMMDD)</label><input id="dos" value="20220615"></div>
    </div>
    <div class="row">
      <div><label>Provider TIN</label><input id="tin" value="521326544"></div>
      <div><label>Provider NPI</label><input id="npi" value="1730184409"></div>
    </div>
    <div class="row">
      <div><label>Prior Auth on claim</label><input id="auth" value="1720918357"></div>
      <div><label>Patient Type</label><input id="ptype" value="Professional"></div>
    </div>
    <label>Service lines to price <span class="mut">— auto-filled from the claim data with ONLY the lines the hold scopes (line-level → the held line(s); header-level → all lines). Or type manually as <code>CODE, TYPE, UNITS, BILLED, MOD</code>.</span></label>
    <textarea id="codes" placeholder="Upload claim data above and pick a claim to auto-fill the PRP10-held line(s)…"></textarea>
    <button id="go" disabled>Review claim</button>
  </section>

  <section id="results" class="card full hide">
    <h2>Review</h2>
    <div id="explainOut"></div>
    <div id="checks" style="margin-top:12px"></div>
    <h2 style="margin-top:18px">Code classification &amp; pricing <span class="sub">— map each procedure / rev / diagnosis code to a CDID rule &amp; read the verbiage into a route (requirement c)</span></h2>
    <div id="codesOut"></div>
    <div id="summary" style="margin-top:14px"></div>
  </section>
</main>
<script>
let TOKEN=null;
const $=id=>document.getElementById(id);
const esc=s=>(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const pill=(state,txt)=>`<span class="pill ${state}">${txt}</span>`;
const yn=v=>v===true?pill('ok','YES'):v===false?pill('bad','NO'):pill('warn','?');

$('drop').onclick=()=>$('file').click();
$('file').onchange=async e=>{
  const f=e.target.files[0]; if(!f) return;
  $('drop').textContent='Loading '+f.name+' …';
  const fd=new FormData(); fd.append('file',f);
  try{
    const r=await fetch('/api/load',{method:'POST',body:fd}); const c=await r.json();
    if(c.error && !c.parse_mode){ $('drop').textContent='Load failed: '+c.error; return; }
    TOKEN=c.token; $('go').disabled=false;
    $('drop').textContent=f.name;
    const ci=c.case_info||{};
    const rc=Object.entries(c.rule_counts||{}).map(([k,v])=>`${k} (${v})`).join(', ')||'—';
    $('cdidOut').classList.remove('hide');
    $('cdidOut').innerHTML=
      `<div class="kv"><b>Adapter</b><span>${pill('acc',c.parse_mode||'?')} confidence ${c.confidence??'?'}</span></div>`+
      `<div class="kv"><b>Vendor</b><span>${ci.vendor_name||'—'}</span></div>`+
      `<div class="kv"><b>FTIN</b><span>${ci.ftin||'—'}</span></div>`+
      `<div class="kv"><b>Specialty</b><span>${ci.primary_specialty||'—'}</span></div>`+
      `<div class="kv"><b>Effective – Renewal</b><span>${ci.effective_date||'?'} – ${ci.renewal_date||'?'}</span></div>`+
      `<div class="kv"><b>LOBs priced</b><span>${rc}</span></div>`+
      `<div class="kv"><b>Vendor locations</b><span>${(c.vendor_locations||[]).length}</span></div>`+
      (c.error?`<div class="flag">note: ${c.error}</div>`:'');
  }catch(err){ $('drop').textContent='Load error: '+err; }
};

// ---- pre-fed claim (already extracted upstream; no upload) ----
let LOADED=null;
async function initPrefed(){
  try{
    const d=await (await fetch('/api/prefed')).json();
    $('holdCode').value=d.hold_code||'PRP10';
    $('claimSel').innerHTML=(d.claims||[]).map(c=>`<option value="${c.claim}">${c.claim} — ${c.region||''} ${c.lob||''} (${c.hold_level}-level)</option>`).join('')||'<option>(none)</option>';
    if((d.claims||[]).length) loadClaim();
  }catch(err){ $('intake').classList.remove('hide'); $('intake').innerHTML='<div class="flag">pre-fed claim unavailable: '+err+'</div>'; }
}
$('claimSel').onchange=loadClaim;
async function loadClaim(){
  const r=await fetch('/api/prefed_load',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({claim_id:$('claimSel').value})});
  const c=await r.json();
  $('intake').classList.remove('hide');
  if(c.error){ $('intake').innerHTML=`<div class="flag">${c.error}</div>`; return; }
  LOADED=c;
  $('lob').value=c.lob||''; $('dos').value=c.dos||''; $('tin').value=c.provider_tin||'';
  $('npi').value=c.provider_npi||''; $('auth').value=c.prior_auth||''; $('ptype').value=c.patient_type||'';
  $('codes').value=(c.codes||[]).map(x=>[x.code,x.type,x.units,x.billed,x.modifier].filter(v=>v!=null&&v!=='').join(', ')).join('\n');
  $('intake').innerHTML=
    `<div class="kv"><b>Claim</b><span>${c.new_claim_id} (${c.claim_number||'—'}) · region ${c.region||'—'} · ${c.lob_raw||c.lob||''}</span></div>`+
    `<div class="kv"><b>Hold ${c.hold_code}</b><span>${pill(c.hold_present?'acc':'mut',(c.hold_level||'none')+'-level')} held lines [${(c.lines_held||[]).join(', ')||'—'}] → price [${(c.lines_to_price||[]).join(', ')||'—'}]</span></div>`+
    `<div class="kv"><b>Lines</b><span>${(c.lines||[]).length} total, ${(c.lines_to_price||[]).length} held for pricing</span></div>`;
  if(TOKEN) $('go').disabled=false;
}

$('go').onclick=async()=>{
  if(!TOKEN) return;
  let claim;
  if(LOADED){     // real claim data — keep the rich per-line codes, reflect any field edits
    claim=Object.assign({},LOADED,{lob:$('lob').value,dos:$('dos').value,provider_tin:$('tin').value,
      provider_npi:$('npi').value,prior_auth:$('auth').value,patient_type:$('ptype').value});
  } else {
    const codes=$('codes').value.split('\n').map(l=>l.trim()).filter(Boolean).map((l,i)=>{
      const p=l.split(',').map(x=>x.trim());
      const o={line:i+1, code:p[0]||'', type:p[1]||''};
      if(p[2]) o.units=parseFloat(p[2]);
      if(p[3]) o.billed=parseFloat(p[3]);
      if(p[4]) o.modifier=p[4];
      return o;
    });
    claim={lob:$('lob').value,dos:$('dos').value,provider_tin:$('tin').value,provider_npi:$('npi').value,
           patient_type:$('ptype').value, prior_auth:$('auth').value, codes};
  }
  $('go').textContent='Reviewing…'; $('go').disabled=true;
  try{
    const r=await fetch('/api/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:TOKEN,claim})});
    const d=await r.json(); render(d);
  }catch(err){ alert('Review error: '+err); }
  $('go').textContent='Review claim'; $('go').disabled=false;
};

function render(d){
  if(d.error){ alert(d.error); return; }
  $('results').classList.remove('hide');
  $('explainOut').innerHTML = d.explanation
    ? `<div class="lcard" style="background:#11233a;border-color:#1e4060"><div class="lhead">📝 Reviewer summary <span class="sub">(AI explanation of the decision)</span></div><div style="white-space:pre-wrap;font-size:13px;margin-top:4px">${esc(d.explanation)}</div></div>`
    : '';
  const ch=d.checks||{}, rc=ch.right_cdid||{}, va=ch.validity||{}, lo=ch.lob||{}, intk=d.claim_intake||{};
  const intakeRow = intk.hold_code ?
    `<div class="kv"><b>Claim / hold scope</b><span>${intk.new_claim_id||''} · region ${intk.region||'—'} · ${pill('acc',(intk.hold_level||'none')+'-level '+intk.hold_code)} held lines [${(intk.lines_held||[]).join(', ')||'—'}] → pricing [${(intk.lines_to_price||[]).join(', ')||'—'}]</span></div>`+
    (intk.hold_reasoning?`<div class="mut" style="font-size:12px;margin:3px 0 9px">▸ ${intk.hold_reasoning}</div>`:'') : '';
  $('checks').innerHTML= intakeRow +
    `<div class="kv"><b>Right CDID</b><span>${yn(rc.ok)} TIN ${yn(rc.tin_match)} · NPI ${yn(rc.npi_match)} <span class="mut">(loc ${rc.matched_location||'—'})</span></span></div>`+
    `<div class="kv"><b>In effect for DOS</b><span>${yn(va.ok)} <span class="mut">${va.dos||''} within ${va.effective_date||'?'}–${va.renewal_date||'?'}</span></span></div>`+
    `<div class="kv"><b>LOB covered</b><span>${yn(lo.covered)} <span class="mut">${lo.requested||''} → ${lo.resolved_key||'—'} (sheet ${lo.pricing_sheet||'—'}, filing ${lo.timely_filing_days??'?'}d)</span></span></div>`;
  const cards=(d.codes||[]).map(c=>{
    if(c.category==='diagnosis'){
      return `<div class="lcard"><div class="lhead"><b>Diagnosis</b> <code>${c.code}</code> <span class="mut">${c.type||''}</span> · ${pill('mut','not priced')}</div>`+
             `<div class="mut" style="font-size:12px">${c.verbiage||'diagnosis — informational; drives coverage / medical necessity, not $'}</div></div>`;
    }
    const pr=c.pricing_route||{}, au=c.auth||{}, cf=c.confidence||{}, mr=c.matched_rule;
    const mp=pill(c.match==='exact'?'ok':c.match==='none'?'bad':'warn', c.match||'?');
    const cfp=pill(cf.label==='High'?'ok':cf.label==='Medium'?'warn':'bad', `${cf.label||'?'} ${Math.round((cf.score||0)*100)}%`);
    const route=pr.route_class?pill(pr.requires_external_lookup?'warn':'acc',pr.route_class):pill('mut','—');
    const authp=au.status==='present'?pill('ok','auth ✓'):au.status==='required_missing'?pill('bad','auth missing'):pill('mut','no auth required');
    const inEff=c.in_effect===false?' '+pill('bad','DOS out of contract'):c.in_effect===true?' '+pill('ok','DOS in effect'):'';
    const ruleLine=mr
      ? `Matched contract rule: <b>${mr.service_name||mr.code}</b> <span class="mut">(${mr.code_type||'?'}, hierarchy ${mr.hierarchy})</span> → ${mr.payment_methodology}${(mr.lesser_of&&String(mr.lesser_of).toLowerCase()==='yes')?' · lesser-of':''}${mr.comments?' · note: '+mr.comments:''}`
      : 'No matching contract rule — route to manual pricing.';
    const reasons=(cf.reasons||[]).map(r=>`<li>${r}</li>`).join('');
    const flags=(c.flags||[]).filter(f=>!/^AUTH|^external lookup|outside contract/.test(f)).map(f=>`<div class="flag">⚠ ${f}</div>`).join('');
    const head=`<b>Line ${c.line??'—'}</b> <code>${c.code}</code>`+
      `${c.modifier?' <span class="mut">'+c.modifier+'</span>':''}${c.units?' <span class="mut">×'+c.units+'</span>':''}`+
      ` · <span class="mut">${c.type||''}${c.type?' (type inferred)':''}</span>`+
      `${c.billed!=null?' · billed $'+Number(c.billed).toFixed(2):''}${c.dos_begin?' · DOS '+c.dos_begin:''}${inEff}`;
    return `<div class="lcard">
      <div class="lhead">${head}</div>
      <div style="margin:5px 0">Classification: ${mp} · Confidence: ${cfp} · Route: ${route} · Auth: ${authp}</div>
      <div style="font-size:13px">${ruleLine}</div>
      <ul class="reasons">${reasons}</ul>
      <div class="action">▸ <b>Action:</b> ${pr.action||c.verbiage||''}</div>
      ${flags}
    </div>`;
  }).join('');
  $('codesOut').innerHTML=(d.codes||[]).length ? cards
    : `<div class="flag">No service lines to price for this claim (no held lines in scope).</div>`;

  const s=d.summary||{};
  const att=(s.needs_attention||[]).length?`<div class="flag" style="margin-top:6px">needs attention: ${s.needs_attention.join('; ')}</div>`:'';
  $('summary').innerHTML=
    `<div class="kv"><b>Summary</b><span>${yn(s.right_cdid)} right CDID · ${yn(s.in_effect_for_dos)} in effect <span class="mut">(eff ${s.effective_date||'?'})</span> · ${yn(s.lob_covered)} LOB · ${s.lines_to_price} line(s) to price · ${s.external_lookups} fee-schedule lookup(s) · ${s.auth_required_missing} auth-missing</span></div>`+att;
}

initPrefed();   // pre-load the in-scope claim on page open (no upload)
</script></body></html>"""
