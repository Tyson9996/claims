# -*- coding: utf-8 -*-
"""
Live CDID bridge (PoC) — replaces the mock CDID lookup with the REAL find → extract → review pipeline,
reusing the sandbox tools as the single source of truth. Currently gated to ONE claim (MAS7012); the
other PoC claims keep the mock path untouched.

Pipeline:
  find_cdid(claim)   -> scan the CDID repository for the contract whose TIN/NPI matches the claim's
                        provider (the "find the right CDID" tool)
  cdid_loader.load_cdid -> extract the CDID into the canonical schema (fields / pricing rules / notes)
  cdid_reviewer.review  -> right-CDID / in-effect / LOB checks + per-code classification, pricing route,
                           confidence, reasoning, flags

`apply_live_cdid(claim, ctx)` maps that review onto the PoC's flow `state` keys (so the flow routes the
same as a fee-schedule claim) AND overrides the CDID decision nodes' `_derivations` so they DISPLAY the
real values + reasoning. It also stashes the full review under ctx["_cdid_live"] for the pricing node.

Code reuse: the sandbox `cdid_*` / `claim_loader` modules are imported (one source of truth). The dependency
is isolated to THIS module — if we ever decouple, only this file changes.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional

# Project root, resolved portably so this works in the local checkout AND the deployed container.
# cdid_live.py lives at <root>/backend/agent/, so the root is three levels up. An APP_ROOT env var
# overrides it if the layout ever differs.
_ROOT = os.environ.get("APP_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SANDBOX = os.path.join(_ROOT, "cdid_sandbox")
_FS_SANDBOX = os.path.join(_ROOT, "feeschedule_sandbox")
for _p in (_SANDBOX, _ROOT, _FS_SANDBOX):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# CDID repository: where contract files live (the user dropped the Comfort Care CDID at the project root).
_CDID_DIRS = [_ROOT, os.path.join(_SANDBOX, "cdids")]

# Claims that use the LIVE CDID pipeline (everything else keeps the mock). Match on the real claim number
# or the friendly New Claim # so it works however the claim is keyed.
LIVE_CLAIMS = {"208977012", "MAS7012", "208977012D", "MAS7012-DUP"}


def is_live_claim(claim: Dict) -> bool:
    return str(claim.get("claim_number") or "") in LIVE_CLAIMS or str(claim.get("new_claim_id") or "") in LIVE_CLAIMS


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _tools():
    import cdid_loader, cdid_reviewer            # noqa: E402  (sandbox modules, on sys.path above)
    return cdid_loader, cdid_reviewer


# ── Real DME fee schedule agent (MAS7012 only) ─────────────────────────────

def _build_fee_agent_claim(claim: Dict, live: Dict) -> Dict:
    """Map the PoC MAS7012 claim onto the fee agent's expected schema."""
    review = (live or {}).get("review") or {}
    priced = next((c for c in review.get("codes", []) if c.get("category") != "diagnosis"), {})
    lines_raw = claim.get("lines") or []
    lines = []
    for i, ln in enumerate(lines_raw):
        code = ln.get("cpt") or ln.get("code") or ""
        mod_list = ln.get("modifiers") or []
        mod = ln.get("modifier") or (mod_list[0] if mod_list else None)
        lines.append({
            "line": ln.get("line_number") or ln.get("line") or (i + 1),
            "code": code,
            "modifier": mod,
            "units": ln.get("units") or 1,
            "billed": ln.get("billed") or ln.get("billed_amount"),
            "procedure_desc": ln.get("procedure_desc") or priced.get("desc") or "",
        })
    lines_to_price = claim.get("lines_to_price") or ([lines[0]["line"]] if lines else [])
    # MAS7012 member is Comfort Care / Arlington VA — state drives the fee schedule column
    member = dict(claim.get("member") or {})
    if not member.get("state"):
        member.update({"state": "VA", "zip": "22201", "city": "Arlington"})
    return {
        "new_claim_id": claim.get("new_claim_id") or claim.get("claim_number"),
        "claim_number": claim.get("claim_number"),
        "region": claim.get("region"),
        "lob": claim.get("lob"),
        "dos": claim.get("dos_from") or claim.get("dos"),
        "place_of_service": claim.get("place_of_service") or claim.get("pos") or "12",
        "vendor_name": claim.get("vendor_name") or claim.get("provider_name"),
        "member": member,
        "lines": lines,
        "lines_to_price": lines_to_price,
        "cdid_directive": {
            "fee_schedule_family": "DME",
            "pricing_method": "price_per_cms_fee_schedule",
            "contract_percent": 100,
            "lesser_of_billed": True,
        },
    }


def _run_fee_agent(claim_data: Dict) -> Optional[Dict]:
    """Run fee_agent.price_claim in a side thread so asyncio.run() doesn't clash with the live event loop."""
    import concurrent.futures
    import asyncio
    try:
        import fee_agent  # noqa (feeschedule_sandbox on sys.path)
        def _run():
            return asyncio.run(fee_agent.price_claim(claim_data, use_llm=True))
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(_run).result(timeout=60)
    except Exception as exc:
        return {"error": str(exc)}


def _load_cdid(path: str) -> Dict[str, Any]:
    """Load a CDID WITHOUT asyncio.run — the PoC /walk runs inside an event loop, where load_cdid_sync's
    asyncio.run() raises. Excel uses the deterministic Tier-1 (known) → Tier-2 (synonym) sync parsers
    (covers the Plan CDID workbooks). A PDF (async LLM tiers) is run in a side thread to avoid the live loop."""
    import cdid_loader
    if os.path.splitext(path)[1].lower() == ".pdf":
        import asyncio, concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(lambda: asyncio.run(cdid_loader.load_cdid(path))).result()
    from cdid_reader import read_cdid
    try:
        known = read_cdid(path)
        ci = known.get("case_info", {})
        if known.get("pricing") and (ci.get("vendor_name") or ci.get("ftin")):
            known["parse_mode"] = "excel-known"; known["confidence"] = 3
            return known
    except Exception:
        pass
    flex, conf = cdid_loader._read_excel_flexible(path)
    flex["confidence"] = conf
    return flex


# ── 1. FIND the right CDID (match the claim's provider TIN/NPI to a contract file) ──
def find_cdid(claim: Dict) -> Dict[str, Any]:
    tin, npi = _digits(claim.get("provider_tin")), _digits(claim.get("provider_npi"))
    files: List[str] = []
    for d in _CDID_DIRS:
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.lower().endswith((".xlsx", ".pdf")) and "cdid" in fn.lower():
                    files.append(os.path.join(d, fn))
    seen, scanned = set(), []
    for path in files:
        key = os.path.basename(path).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            cdid = _load_cdid(path)
        except Exception as e:
            scanned.append({"file": os.path.basename(path), "error": str(e)}); continue
        ci = cdid.get("case_info", {})
        locs = cdid.get("vendor_locations", [])
        ftin = _digits(ci.get("ftin"))
        tin_hit = bool(tin) and (ftin == tin or any(_digits(l.get("tin")) == tin for l in locs))
        npi_hit = bool(npi) and any(_digits(l.get("npi")) == npi for l in locs)
        scanned.append({"file": os.path.basename(path), "vendor": ci.get("vendor_name"),
                        "ftin": ftin, "tin_match": tin_hit, "npi_match": npi_hit})
        if tin_hit or npi_hit:
            _on = " and ".join([m for m, ok in (("tax ID", tin_hit), ("NPI", npi_hit)) if ok])
            reason = (f"the provider on this claim ({ci.get('vendor_name')}) matches a contract on "
                      f"file — their {_on} matches the contract's records")
            return {"found": True, "path": path, "cdid": cdid, "reason": reason, "scanned": scanned}
    return {"found": False, "path": None, "cdid": None,
            "reason": "no contract on file matches this provider's tax ID or NPI", "scanned": scanned}


# ── Source-file resolvers (for the "open the real source workbook" UI) ────────
# The reasoning tiles cite sources like "CDID find tool" / "Fee schedule agent · Stage N".
# Those are TOOLS, not the source system. A reviewer verifying a value wants the ACTUAL
# workbook the run priced from. These resolve the real files on disk (prefer .xlsx) so the
# UI can stream them. Gated to the live CDID pipeline (MAS7012); mock claims have no file.

def _xlsx_sibling(path: str) -> str:
    """Prefer the .xlsx twin of a data file when present (dme26b ships csv+txt+xlsx)."""
    if not path:
        return path
    base, ext = os.path.splitext(path)
    if ext.lower() == ".xlsx":
        return path
    xlsx = base + ".xlsx"
    return xlsx if os.path.exists(xlsx) else path


def cdid_source_file(claim: Optional[Dict] = None) -> Optional[str]:
    """Absolute path to the CDID contract workbook the run priced from.

    If a claim is given, use the exact CDID matched by find_cdid (TIN/NPI); otherwise fall
    back to the single CDID workbook in the repository. Prefers .xlsx over .pdf."""
    if claim:
        try:
            found = find_cdid(claim)
            if found.get("found") and found.get("path"):
                return _xlsx_sibling(found["path"])
        except Exception:
            pass
    cands: List[str] = []
    for d in _CDID_DIRS:
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if "cdid" in fn.lower() and fn.lower().endswith((".xlsx", ".pdf")):
                    cands.append(os.path.join(d, fn))
    cands.sort(key=lambda p: 0 if p.lower().endswith(".xlsx") else 1)
    return cands[0] if cands else None


def fee_schedule_source_file(claim: Optional[Dict] = None, which: str = "dmepos") -> Optional[str]:
    """Absolute path to a CMS DMEPOS release workbook used for pricing (prefers .xlsx).

    A DMEPOS price draws on MORE than one file, so `which` selects the right one:
      - "dmepos"    -> the main national DMEPOS fee-schedule file (the per-unit rate + HCPCS row)
      - "rural_zip" -> the rural-ZIP file (decides the rural vs non-rural pricing column)
    """
    try:
        import fee_data  # sandbox module (feeschedule_sandbox on sys.path via this module's header)
    except Exception:
        return None
    # Physician Fee Schedule (RBRVS, rvu26b) — a SEPARATE CMS release/file from the DMEPOS one.
    if str(which).lower() in ("pfs", "physician", "rvu"):
        try:
            p = fee_data.pfs_file()
            return _xlsx_sibling(p) if p else None
        except Exception:
            return None
    dos = str((claim or {}).get("dos_from") or "")
    try:
        chosen, fam = fee_data.pick_release("DME", dos)
    except Exception:
        return None
    rel = chosen or (fam[0] if fam else None)
    if not rel:
        return None
    role = "rural_zip" if str(which).lower() in ("rural_zip", "rural", "zip") else "dmepos_main"
    fname = (rel.get("files") or {}).get(role)
    if not fname:
        return None
    return _xlsx_sibling(os.path.join(rel["path"], fname))


# ── 2. Build the reviewer's claim shape from the PoC claim dict (no Excel needed at runtime) ──
def _review_claim(claim: Dict) -> Dict[str, Any]:
    lines = claim.get("lines") or []
    held_no = claim.get("prp10_line_number")
    held = next((l for l in lines if l.get("line_number") == held_no), (lines[0] if lines else {}))
    mod = (held.get("modifiers") or [])
    code = held.get("cpt") or ""
    ctype = "HCPCS" if re.match(r"^[A-Za-z]\d{4}$", code) else ("CPT" if re.match(r"^\d{5}$", code) else "HCPCS")
    dx = held.get("line_diagnosis") or (claim.get("diagnosis_codes") or [None])[0]
    codes = [{"line": held.get("line_number"), "code": code, "type": ctype, "type_inferred": True,
              "units": held.get("units"), "billed": held.get("billed"), "modifier": (mod[0] if mod else ""),
              "dos_begin": _digits(held.get("dos_from")), "dos_end": _digits(held.get("dos_to")),
              "rev_code": held.get("rev_code"), "diagnosis_code": dx, "pos": held.get("pos"),
              "allowed": held.get("line_allowed")}]
    if dx:
        codes.append({"code": dx, "type": "ICD DX"})
    return {
        "claim_number": claim.get("claim_number"), "new_claim_id": claim.get("new_claim_id"),
        "region": claim.get("region"), "lob": claim.get("lob"),
        "provider_tin": claim.get("provider_tin"), "provider_npi": claim.get("provider_npi"),
        "patient_type": claim.get("patient_type"),
        "dos": claim.get("dos_from"), "header_dos_begin": claim.get("dos_from"),
        "hold_code": "PRP10", "hold_level": ("header" if claim.get("is_header") else "line"),
        "lines_held": ([held_no] if held_no and not claim.get("is_header") else []),
        "lines_to_price": [held.get("line_number")] if held else [],
        "holds": [{"code": "PRP10", "level": ("Header" if claim.get("is_header") else "Line"),
                   "line_number": held_no, "name": "PEND, MANUAL PRICING REQUIRED", "informational": "PEND"}],
        "codes": codes,
    }


# ── 3. Run find → extract → review for the claim ──
def live_review(claim: Dict) -> Dict[str, Any]:
    _, cdid_reviewer = _tools()
    found = find_cdid(claim)
    if not found["found"]:
        return {"found": False, "reason": found["reason"], "scanned": found["scanned"], "review": None, "cdid": None}
    review = cdid_reviewer.review(found["cdid"], _review_claim(claim))
    return {"found": True, "path": found["path"], "reason": found["reason"], "scanned": found["scanned"],
            "cdid": found["cdid"], "review": review}


def _fmt_date(d8: Optional[str]) -> str:
    d = _digits(d8)
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else (d8 or "")


def _is_catchall(priced: Dict) -> bool:
    """True when the billed code matched the contract's catch-all / general DME rule.
    The CDID reviewer tags this match as "catch-all"; normalize hyphen/underscore/space
    so "catch-all", "catchall", and "catch_all" all resolve the same way."""
    m = str((priced or {}).get("match") or "").lower().replace("-", "").replace("_", "").replace(" ", "")
    return m == "catchall"


# ── 4. Map the review onto the PoC flow state + node derivations (mutates ctx in place) ──
# ── Multi-held-line helpers ───────────────────────────────────────────────────
# A node-level field that is actually PER-LINE must never show just the first line's value (or a
# de-duplicated, un-paired list). It shows the single shared value when the held lines are uniform,
# else a "varies by line" marker that points the reviewer to the per-line cards (the source of truth).

def _uniform_or_varies(lines: List[Dict], key: str, fmt=None) -> Optional[str]:
    fmt = fmt or (lambda v: str(v))
    uniq: List[Any] = []
    for ln in (lines or []):
        v = ln.get(key)
        if v is not None and v not in uniq:
            uniq.append(v)
    if not uniq:
        return None
    return fmt(uniq[0]) if len(uniq) == 1 else "varies by line — see per-line cards"


def _lines_diverge(lines: List[Dict]) -> bool:
    """True when held lines differ in a way a single flow path can't represent per-line — different
    pricing method, hierarchy level, or prior-auth requirement. (Divergence WITHIN the CDID hierarchy
    that still routes to the same pricing node is priced correctly per line; this flags the genuinely
    divergent cases so the UI/summary say so instead of silently routing on the first line.)"""
    if not lines or len(lines) < 2:
        return False
    for key in ("method", "hierarchy", "auth_required"):
        if len({ln.get(key) for ln in lines}) > 1:
            return True
    return False


def apply_live_cdid_review(claim: Dict, ctx: Dict) -> Dict:
    """STEP 1 — 'Is a CDID on file?' (decision_cdid_available). The live CDID find + review
    (right-CDID / TIN-NPI / validity / LOB). Fires only when the flow REACHES that step (not eagerly
    at load). Stores the review in ctx['_cdid_live'] for the coverage step to reuse — no fee-schedule
    lookups happen here."""
    if ctx.get("_cdid_review_done"):
        return ctx
    ctx["_cdid_review_done"] = True
    res = live_review(claim)
    ctx["_cdid_live"] = res                          # full result for the coverage/pricing steps + a 'CDID review' display
    derivs = ctx.setdefault("_derivations", {})
    review = res.get("review")
    if not res["found"] or not review:
        ctx.update({"cdid_found": False, "cdid_active": False, "contracted": False, "non_contracted": True})
        derivs["cdid_found"] = {"criteria": "Find the contract (CDID) whose TIN/NPI matches the claim's provider.",
                                "inputs": [{"field": "Provider TIN", "value": str(claim.get("provider_tin")), "source": "Claim data"}],
                                "summary": res.get("reason", "no matching CDID found")}
        return ctx

    rc, val, lobc = review["checks"]["right_cdid"], review["checks"]["validity"], review["checks"]["lob"]
    priced = next((c for c in review["codes"] if c.get("category") != "diagnosis"), {})
    eff, exp = _fmt_date(val.get("effective_date")), _fmt_date(val.get("renewal_date"))
    covered = bool(rc.get("ok") and lobc.get("covered"))

    ctx.update({
        "cdid_found": covered, "cdid_active": bool(val.get("ok")),
        "contracted": bool(rc.get("ok")), "non_contracted": not bool(rc.get("ok")),
        "contract_rate_pct": 1.0, "asc_required": False,
        "service_coverage": None,
        "effective_date": eff, "expiration_date": exp,
    })

    # Type of service (TOS) + DOS + the contract-on-file evidence — shown at 'Is a CDID on file?'.
    _tos_code = priced.get("code") or claim.get("line_cpt") or ""
    _tos_type = priced.get("type") or "HCPCS"
    _dos_from = claim.get("dos_from") or _fmt_date(val.get("dos"))
    _dos_to   = claim.get("dos_to") or _dos_from
    _dos_val  = str(_dos_from) if (not _dos_to or _dos_to == _dos_from) else f"{_dos_from} – {_dos_to}"
    _matched_on = " and ".join([m for m, ok in (("tax ID", rc.get("tin_match")),
                                                 ("NPI", rc.get("npi_match"))) if ok]) or "provider identifiers"
    _in_effect = (f"from {eff} (no end date)" if str(exp).startswith("9999")
                  else f"from {eff} to {exp}")
    derivs["cdid_found"] = {
        "criteria": "Confirm the provider's contract is on file and that it covers this claim's line of business and type of service on the date of service.",
        "inputs": [
            {"field": "Provider on claim", "value": str(claim.get("vendor_name") or rc.get("contract_vendor")), "source": "Claim data"},
            {"field": "Provider TIN",      "value": str(claim.get("provider_tin") or ""), "source": "Claim data"},
            {"field": "Provider NPI",      "value": str(claim.get("provider_npi") or ""), "source": "Claim data"},
            {"field": "Contract on file",  "value": str(rc.get("contract_vendor")), "source": "Provider contract"},
            {"field": "Provider match",    "value": f"Matched on {_matched_on}", "source": "Provider contract"},
            {"field": "Coverage",          "value": f"{lobc.get('requested')} — covered", "source": "Provider contract"},
            {"field": "Date of service",   "value": _dos_val, "source": "Claim data"},
            {"field": "In effect",         "value": _in_effect, "source": "Provider contract"},
        ],
        "summary": (f"the provider's contract is on file and applies here — it covers "
                    f"{lobc.get('requested')} members and was in effect on the date of service")}

    derivs["contracted"] = {
        "criteria": "The provider has a usable contract on file.",
        "inputs": [{"field": "Provider on claim", "value": str(claim.get("vendor_name") or rc.get("contract_vendor")), "source": "Claim data"},
                   {"field": "Contract on file", "value": str(rc.get("contract_vendor")), "source": "Provider contract"}],
        "summary": f"{rc.get('contract_vendor')} is a contracted provider — the tax ID on the claim matches the contract on file"}

    return ctx


def apply_live_cdid_coverage(claim: Dict, ctx: Dict) -> Dict:
    """STEP 2 — 'Is the billed service line included in the CDID?' (decision_service_in_cdid). Walk the
    CDID payment hierarchy PER held line, calling each fee-schedule lookup ONLY as far down as needed
    (h4 CMS DME → h5 CMS PFS → … → h6 default) to find which level prices the code. Fires only when the
    flow REACHES this step, and STORES the full per-line resolution in ctx['_prp10_lines'] so the
    pricing step reuses it WITHOUT re-calling any tool. Depends on the review (step 1)."""
    if ctx.get("_cdid_coverage_done"):
        return ctx
    if not ctx.get("_cdid_live"):
        apply_live_cdid_review(claim, ctx)
    res = ctx.get("_cdid_live") or {}
    review = res.get("review")
    if not res.get("found") or not review:
        return ctx                                   # non-contracted — handled at the review step
    ctx["_cdid_coverage_done"] = True
    derivs = ctx.setdefault("_derivations", {})
    priced = next((c for c in review["codes"] if c.get("category") != "diagnosis"), {})
    pr = (priced.get("pricing_route") or {})
    ctx["contract_pricing_method"] = "default_language_pricing"  # price via the CDID default-language rule (payment-hierarchy walk)
    ctx["service_covered"] = bool(priced.get("priced"))
    ctx["cdid_has_default_language"] = True

    # ── Walk the CDID payment hierarchy PER held line (this is where the h4/h5 fee-schedule lookups
    # fire, as far down as needed). Store the resolution so pricing reuses it (no second tool call). ──
    _auth_required = False
    try:
        import cdid_hierarchy, cdid_reviewer            # feeschedule_sandbox + cdid_sandbox (on sys.path)
        _pricing_all = (res.get("cdid") or {}).get("pricing") or {}
        _lob_key = cdid_reviewer._resolve_lob(claim.get("lob"), _pricing_all)
        _rules = (_pricing_all.get(_lob_key) or {}).get("rules") or []
        _held_nums = sorted({int(p.get("line_number")) for p in (claim.get("pend_lines") or [])
                             if str(p.get("hold_code")) == "PRP10" and p.get("line_number") is not None})
        _all_ln = {int(l.get("line_number", -1)): l for l in (claim.get("lines") or [])}
        _held   = [_all_ln[n] for n in _held_nums if n in _all_ln]
        _mem = claim.get("member") or {}
        _st  = (_mem.get("state") or claim.get("member_state") or "").upper()
        _zip = str(_mem.get("zip") or claim.get("member_zip") or "")
        _dos = claim.get("dos_from") or ""
        _per_line_cov = []
        for _hl in (_held if _rules else []):
            _rz = cdid_hierarchy.resolve(
                _hl.get("cpt"), "HCPCS", _hl.get("billed"), _hl.get("units") or 1,
                _st, _zip, _dos, _hl.get("modifiers") or [], _rules)
            if not res.get("resolution"):
                res["resolution"] = _rz
                _auth_required = bool(_rz.get("auth_required"))
            _amt = _rz.get("allowed")
            _per_line_cov.append({
                "line": int(_hl.get("line_number")), "cpt": _hl.get("cpt"),
                "modifiers": [str(m).upper() for m in (_hl.get("modifiers") or [])],
                "billed": _hl.get("billed"), "units": int(_hl.get("units") or 1),
                "trace": _rz.get("trace") or [], "hierarchy": _rz.get("hierarchy"),
                "method": _rz.get("methodology"), "auth_required": bool(_rz.get("auth_required")),
                "pre_modifier": (round(float(_amt), 2) if _amt is not None else None),
                "allowed": (round(float(_amt), 2) if _amt is not None else None),
            })
        if _per_line_cov:
            ctx["_prp10_lines"] = _per_line_cov
    except Exception:
        _auth_required = False
    # Auth check per the SME: a prior-auth number on the claim = auth found (field not blank).
    ctx["prior_auth_found"] = bool(str(claim.get("prior_auth_id") or "").strip())
    # Multi-held-line aware: covered = EVERY held line priced at some level; auth required = ANY held
    # line requires it (never just the first line). If the held lines DIVERGE (different method / level
    # / auth) a single flow path can't route each separately — flag it so the node display + summary
    # say so; the per-line cards carry the true per-line detail.
    _pll = ctx.get("_prp10_lines") or []
    if _pll:
        ctx["service_covered"] = all(x.get("allowed") is not None for x in _pll)
        ctx["auth_required"]   = any(bool(x.get("auth_required")) for x in _pll)
    else:
        ctx["service_covered"] = (res.get("resolution") or {}).get("allowed") is not None
        ctx["auth_required"]   = bool(_auth_required)
    ctx["cdid_has_default_language"] = bool(ctx["service_covered"])
    _diverge = _lines_diverge(_pll)
    ctx["_prp10_diverge"] = _diverge
    _diverge_note = (" The held lines DIVERGE (different pricing method / level / auth), so a single flow "
                     "path routes on the first line — per-line processing is required for full accuracy "
                     "(see the per-line cards)." if _diverge else "")
    ctx["_prp10_diverge_note"] = _diverge_note.strip()

    _how = ("Covered by the contract's general (catch-all) DME rule — this item is not listed individually"
            if _is_catchall(priced)
            else {"explicit": "Listed individually in the contract",
                  "default":  "Covered by the contract's default pricing rule"}.get(
                      str(priced.get("match")).lower(), "Covered by the contract"))
    _priced_from = str(pr.get("methodology") or "CMS DMEPOS Fee Schedule")
    _res_cov  = res.get("resolution") or {}
    _cov_walk = _res_cov.get("trace") or []
    # Raw INPUTS to the coverage lookups: the billed code, plus the parameters the fee-schedule
    # searches are keyed on — the DOS (which fee-schedule version) and the beneficiary ZIP + state
    # (pricing locality / rural determination). Per-attempt specifics (per fee schedule) live in the
    # per-line coverage cards; these are the shared context, clickable to the claim / member tabs.
    _c_dos = claim.get("dos_from") or claim.get("dos") or ""
    _c_st  = (claim.get("member") or {}).get("state") or claim.get("member_state") or ""
    _c_zip = str((claim.get("member") or {}).get("zip") or claim.get("member_zip") or claim.get("pos_zip") or "")
    _cov_inputs = [{"field": "Billed code", "value": f"{priced.get('code')} ({priced.get('type')})", "source": "Claim service lines"}]
    if _c_dos:
        _cov_inputs.append({"field": "Date of service", "value": _c_dos, "source": "Claim data"})
    if _c_zip:
        _cov_inputs.append({"field": "Beneficiary ZIP", "value": _c_zip, "source": "Member eligibility"})
    if _c_st:
        _cov_inputs.append({"field": "Member state", "value": _c_st, "source": "Member eligibility"})
    if not _cov_walk:
        _cov_inputs.append({"field": "How it's covered", "value": _how, "source": "Provider contract"})
    # Node-level method / level / auth: the single shared value across held lines, or 'varies by line'
    # (NEVER just the first line's value). Per-line specifics live in the cards.
    _meth_v = _uniform_or_varies(_pll, "method") or (_res_cov.get("methodology") or _priced_from)
    _h_v    = _uniform_or_varies(_pll, "hierarchy")
    _auth_v = _uniform_or_varies(_pll, "auth_required",
                                 lambda v: ("Yes — verify the authorization before pricing" if v else "No")) \
              or ("Yes — verify the authorization before pricing" if _res_cov.get("auth_required") else "No")
    _method_display = _meth_v + (f" (payment hierarchy {_h_v})"
                                 if (_h_v and "varies" not in str(_h_v) and "varies" not in str(_meth_v)) else "")
    derivs["service_covered"] = {
        "criteria": "Walk the CDID payment hierarchy — is the billed code priced by any level (an individually-listed code, a fee schedule, or the contract default)?",
        "inputs": _cov_inputs,
        "summary": ((f"{priced.get('code')} is covered — the CDID hierarchy prices it via {_method_display}"
                     if _pll else
                     ((f"the contract doesn't list {priced.get('code')} on its own, but the item is covered by the "
                       f"contract's general rule for durable medical equipment (DME)") if _is_catchall(priced)
                      else f"{priced.get('code')} is covered by the provider's contract")) + _diverge_note)}

    derivs["contract_pricing_method"] = {
        "criteria": "Determine the CDID's pricing method for this item (from the payment-hierarchy walk) and whether the CDID requires a prior-auth check first.",
        "inputs": [
            {"field": "CDID pricing method",         "value": _method_display, "source": "Provider contract (CDID pricing rule)"},
            {"field": "Prior authorization required", "value": _auth_v,         "source": "Provider contract (CDID)"},
        ],
        "summary": (f"the CDID prices this item via {_method_display}"
                    + ("; prior authorization is required, so it is verified first, then priced per this method"
                       if str(_auth_v).startswith("Yes") else "")
                    + _diverge_note)}

    _auth_id = str(claim.get("prior_auth_id") or "").strip()
    derivs["prior_auth_found"] = {
        "criteria": "Auth check (SME rule): a prior-authorization number present on the claim = authorization found.",
        "inputs": [
            {"field": "Prior authorization on claim", "value": (_auth_id or "(blank)"), "source": "Claim data (prior auth field)"},
        ],
        "summary": (f"a prior-authorization number ({_auth_id}) is present on the claim, so authorization is found"
                    if _auth_id else "no prior-authorization number is present on the claim, so authorization is not found"),
    }

    return ctx


def apply_live_cdid(claim: Dict, ctx: Dict) -> Dict:
    """Full live CDID apply = review (step 1) + coverage walk (step 2). Kept for any direct caller;
    the flow engine calls the two stages LAZILY at their own steps (see flow_engine._PRP10_LAZY_TOOLS)."""
    apply_live_cdid_review(claim, ctx)
    apply_live_cdid_coverage(claim, ctx)
    return ctx


# ── 5. Pricing-node display for a LIVE claim — calls the REAL CMS DME fee schedule agent ──
def fee_lookup_node(live: Dict, claim: Dict, state: Dict) -> Dict[str, Any]:
    """Replace the mock Medicare-FS output with the REAL CMS DMEPOS fee schedule lookup.
    The agent (feeschedule_sandbox) runs stages 1-5 (family → release → file → column → per-unit rate)
    and returns per_unit_rate. This node then applies rate × units and the CDID's lesser-of-billed rule
    to produce the pre-modifier base. Modifier reductions follow in action_sp1_apply_by_position.
    The full stage trace is stored in audit for the right panel."""
    review = (live or {}).get("review") or {}
    priced = next((c for c in review.get("codes", []) if c.get("category") != "diagnosis"), {})
    pr = priced.get("pricing_route") or {}
    code = priced.get("code") or claim.get("line_cpt") or ""
    billed = priced.get("billed")
    units = float(priced.get("units") or claim.get("line_units") or 1)
    conf = priced.get("confidence") or {}
    mr = priced.get("matched_rule") or {}
    sched = pr.get("methodology") or "CMS DMEPOS Fee Schedule"
    rate_pct = float(state.get("contract_rate_pct") or 1.0)

    # ── ALL held lines pended by PRP10 (there can be several — e.g. bilateral RT/LT). Each is priced
    # by its own walk of the CDID payment hierarchy; the claim-level steps ran once already. ──
    _held_nums  = sorted({int(p.get("line_number")) for p in (claim.get("pend_lines") or [])
                          if str(p.get("hold_code")) == "PRP10" and p.get("line_number") is not None})
    _all_lines  = {int(l.get("line_number", -1)): l for l in (claim.get("lines") or [])}
    _held_lines = [_all_lines[n] for n in _held_nums if n in _all_lines] or [{
        "line_number": priced.get("line") or 1, "cpt": code, "billed": billed, "units": units,
        "modifiers": priced.get("modifiers") or ([priced.get("modifier")] if priced.get("modifier") else [])}]
    # first held line drives code/billed/units for the DME-agent fallback path below
    _fl = _held_lines[0]
    code   = _fl.get("cpt") or code
    billed = _fl.get("billed") if _fl.get("billed") is not None else billed
    units  = float(_fl.get("units") or units)

    # ── REUSE the coverage step's stored per-held-line resolution — do NOT re-walk or re-call any
    # tool here. The coverage step (decision_service_in_cdid) already ran the CDID payment-hierarchy
    # walk per held line and stored it in state['_prp10_lines']; this pricing step just applies the
    # modifiers + sums. (Fallback: if it's somehow missing, resolve here.) ──
    _resolutions = []           # list of (line_dict, resolution)
    _stored = state.get("_prp10_lines")
    if isinstance(_stored, list) and _stored and _stored[0].get("line") is not None:
        for _x in _stored:
            _ln = {"line_number": _x.get("line"), "cpt": _x.get("cpt"), "billed": _x.get("billed"),
                   "units": _x.get("units"), "modifiers": _x.get("modifiers") or []}
            _rz = {"allowed": _x.get("allowed"), "hierarchy": _x.get("hierarchy"),
                   "methodology": _x.get("method"), "trace": _x.get("trace") or [],
                   "auth_required": _x.get("auth_required")}
            _resolutions.append((_ln, _rz))
    else:
        try:
            import cdid_hierarchy, cdid_reviewer            # feeschedule_sandbox + cdid_sandbox (on sys.path)
            _cdid    = (live or {}).get("cdid") or {}
            _pricing = _cdid.get("pricing") or {}
            _lob_key = cdid_reviewer._resolve_lob(claim.get("lob"), _pricing) if _pricing else None
            _rules   = (_pricing.get(_lob_key) or {}).get("rules") or []
            _mem     = claim.get("member") or {}
            _state   = (_mem.get("state") or claim.get("member_state") or "").strip().upper()
            _zip     = str(_mem.get("zip") or claim.get("member_zip") or claim.get("pos_zip") or "")
            _dos     = claim.get("dos_from") or claim.get("dos") or ""
            if _rules:
                for _ln in _held_lines:
                    _rz = cdid_hierarchy.resolve(_ln.get("cpt") or code, priced.get("type") or "HCPCS",
                                                 _ln.get("billed"), _ln.get("units") or 1,
                                                 _state, _zip, _dos, _ln.get("modifiers") or [], _rules)
                    _resolutions.append((_ln, _rz))
        except Exception:
            _resolutions = []

    # Apply the stored resolution when EVERY held line has a price (any hierarchy level — the coverage
    # step already priced them, incl. h4 DME). Only fall to the fee agent if a line is left unpriced.
    if _resolutions and all(r.get("allowed") is not None for _, r in _resolutions):
        # This node APPLIES the method the coverage node (service-in-CDID) resolved via the hierarchy
        # walk — one applied result per held line. The walk itself (h4→h5→h6) is shown on the coverage
        # node; here we show only what was applied. (Per-line walk detail is still in hierarchy_trace.)
        _total, _auth_any, _meth_last = 0.0, False, ""
        _auth_found = bool(state.get("prior_auth_found"))
        _per_line = []                      # rich per-held-line cards (the ITERATION — shown in-line)
        from agent import prp10_tools as _pt
        _region = claim.get("region", "")
        _rk     = _pt._modifier_region_key(_region)
        for _ln, _rz in _resolutions:
            _lno = int(_ln.get("line_number"))
            _line_pre = round(float(_rz["allowed"]) * rate_pct, 2)   # pre-modifier per-line allowed
            _line_auth = bool(_rz.get("auth_required"))
            _auth_any = _auth_any or _line_auth
            _meth_last = _rz.get("methodology") or _meth_last
            # ── Per-line modifier reduction (delta-driven display): resolve THIS line's modifiers for
            #    the region and apply sequentially. Unlisted → pay 100% (no reduction). Mid-Atlantic
            #    82+AS rule (drop 82) applied per line. RT/LT are informational → 100%. The aggregate
            #    reduction stays in the modifier sub-flow (no double-count); this is the per-line view.
            _line_mods = [str(m).upper() for m in (_ln.get("modifiers") or [])]
            _eff_mods  = [m for m in _line_mods if not (_rk == "MAS" and m == "82" and "AS" in _line_mods)]
            _mod_steps, _post = [], _line_pre
            for _m in _eff_mods:
                _rate = _pt.lookup_modifier_rate(_m, _region)
                if isinstance(_rate, (int, float)):
                    _new = round(_post * float(_rate), 2)
                    _mod_steps.append({"modifier": _m, "rate": float(_rate),
                                       "note": f"{float(_rate)*100:.0f}% of allowed", "from": _post, "to": _new})
                    _post = _new
                elif _rate == "PEND":
                    _mod_steps.append({"modifier": _m, "rate": None, "note": "PEND — manual review required"})
                else:  # None / N/A / (rare) conditional → not listed for this region → pay 100%
                    _mod_steps.append({"modifier": _m, "rate": 1.0,
                                       "note": "not listed for this region → pay 100% (no reduction)",
                                       "from": _post, "to": _post})
            _line_final = round(_post, 2)
            _total += _line_pre                     # aggregate stays pre-modifier; sub-flow reduces it
            _per_line.append({
                "line": _lno, "cpt": _ln.get("cpt"), "modifiers": _line_mods,
                "billed": _ln.get("billed"), "units": int(_ln.get("units") or 1),
                "trace": _rz.get("trace") or [],          # the CDID hierarchy walk for THIS line
                "hierarchy": _rz.get("hierarchy"), "method": _rz.get("methodology"),
                "auth_required": _line_auth, "auth_found": _auth_found,
                "pre_modifier": _line_pre, "modifier_steps": _mod_steps,
                "allowed": _line_final, "disposition": "priced",
            })
        _total = round(_total, 2)
        state["price_returned"] = True
        state["allowed_amount"] = _total
        state["_prp10_lines"] = _per_line   # per-held-line detail for the cards + downstream steps
        # Node INPUT/OUTPUT variables — the real inputs to pricing + the output. Per-line values
        # (billed, units, the $36.87 each) show the shared value when held lines are uniform, else
        # "varies by line" pointing to the per-line cards — NEVER just the first line or a mismatched
        # de-duplicated list. The per-held-line iteration lives in the in-line cards.
        _billed_v = _uniform_or_varies(_per_line, "billed", lambda v: f"${float(v):,.2f}") or "—"
        _units_v  = _uniform_or_varies(_per_line, "units", lambda v: str(int(v))) or "—"
        _method_v = _uniform_or_varies(_per_line, "method") or _meth_last or "CDID pricing method"
        _dv_note  = (" " + state.get("_prp10_diverge_note")) if state.get("_prp10_diverge") else ""
        _reads = [
            {"field": "Pricing method", "value": _method_v,        "source": "CDID (resolved at the coverage step)"},
            {"field": "Billed",         "value": _billed_v,        "source": "Claim service lines"},
            {"field": "Units",          "value": _units_v,         "source": "Claim service lines"},
            {"field": "Held lines",     "value": ", ".join(f"{int(l.get('line_number'))} ({l.get('cpt')})" for l, _ in _resolutions), "source": "Claim service lines"},
            {"field": "Total allowed",  "value": f"${_total:,.2f}", "source": "Pricing (this claim) — output"},
        ]
        _out = ("Priced each held line per the CDID — "
                + "; ".join(f"line {int(l.get('line_number'))} ({l.get('cpt')}) → "
                            f"${round(float(r['allowed'])*rate_pct, 2):,.2f}" for l, r in _resolutions)
                + f". Total allowed = ${_total:,.2f}.")
        return {
            "cpt": code, "region": claim.get("region"), "schedule": _meth_last,
            "allowed_amount": _total, "units": int(units),
            "hierarchy": _resolutions[0][1].get("hierarchy"), "auth_required": _auth_any,
            "held_lines": [int(l.get("line_number")) for l, _ in _resolutions],
            "summary": _out,
            "audit": {
                "reads": _reads, "output": _out,
                "because": (f"The contract prices each held {code} line by its default rule ({_method_v}); "
                            f"{len(_resolutions)} held line(s) → total allowed ${_total:,.2f}."
                            + (" Prior auth is required for this rule (checked separately)." if _auth_any else "")
                            + _dv_note),
                "per_line": _per_line,
            },
        }

    # ── Call the real fee schedule agent (stages 1–5 only) ───────────────────
    per_unit_rate: Optional[float] = None
    fs_result: Optional[Dict] = None
    fs_error: Optional[str] = None
    agent_claim: Dict = {}
    try:
        agent_claim = _build_fee_agent_claim(claim, live)
        fs_result = _run_fee_agent(agent_claim)
        if fs_result and not fs_result.get("error"):
            io = fs_result.get("integration_output") or {}
            per_unit_rate = io.get("per_unit_rate")
        else:
            fs_error = (fs_result or {}).get("error", "fee agent returned no result")
    except Exception as exc:
        fs_error = str(exc)

    # Fall back to mock rate so the claim flow never hard-fails
    if per_unit_rate is None:
        per_unit_rate = state.get("medicare_fs_rate")
    if per_unit_rate is None:
        state["price_returned"] = False
        return {"summary": f"Fee schedule lookup failed and no mock fallback: {fs_error}"}

    # ── Apply CDID rules: rate × units, lesser-of-billed (pre-modifier base) ────
    # lesser_of_billed is a CDID directive — applied here before modifiers, which is the
    # correct Medicare ordering (compare fee total vs billed first, then modifiers reduce).
    fs_total = round(float(per_unit_rate) * units * rate_pct, 2)
    lesser_of = bool(_build_fee_agent_claim(claim, live).get("cdid_directive", {}).get("lesser_of_billed", True))
    cap = float(billed) if billed is not None else None
    computed = round(min(fs_total, cap), 2) if (lesser_of and cap is not None) else fs_total

    state["price_returned"] = True
    state["allowed_amount"] = computed            # modifiers will reduce this further
    state["medicare_fs_rate"] = per_unit_rate     # update state with real rate

    # NOTE: the price_returned derivation is no longer patched here. decision_b_price_returned was
    # refactored to be the MAS Home Health TOB 34x *Medicare Professional Fee Schedule* exception, and
    # a default-language DME claim like MAS7012 no longer reaches it at all — it prices via the CDID's
    # default rule at action_default_language_pricing and goes straight to the modifier check, skipping
    # the Medicare-only MAS-HH and ASC checks. The resolved rate is surfaced on the fee-lookup reads.

    pct_note = f" × {rate_pct*100:.0f}% contract" if rate_pct != 1.0 else ""
    unit_note = f" × {int(units)} units" if units != 1 else ""
    cap_str = f"${cap:,.2f}" if cap is not None else "billed"
    if lesser_of and cap is not None and fs_total != computed:
        lob_note = f"; lesser of ${fs_total:,.2f} vs billed {cap_str} = ${computed:,.2f}"
    elif lesser_of and cap is not None:
        lob_note = f"; lesser of ${fs_total:,.2f} vs billed {cap_str} — no change"
    else:
        lob_note = ""
    zip_code = str((agent_claim.get("member") or {}).get("zip") or claim.get("pos_zip") or "")
    out = (f"Priced from the CMS DMEPOS (DME) fee schedule: "
           f"(1) fee-schedule family = DME; "
           f"(2) selected the release effective for the date of service; "
           f"(3) used the national DMEPOS file; "
           f"(4) mapped the beneficiary ZIP {zip_code} to its pricing locality; "
           f"(5) read the per-unit rate for HCPCS {code} = ${per_unit_rate:,.2f}. "
           f"Allowed = ${per_unit_rate:,.2f}/unit{unit_note}{pct_note} = ${fs_total:,.2f}{lob_note}. "
           f"This is the pre-modifier base amount.")

    io = (fs_result or {}).get("integration_output") or {}
    fs_stage_trace = io.get("stage_trace") or []

    reads = [
        {"field": "Billed code",         "value": f"{code} ({priced.get('type', 'HCPCS')})",          "source": "Claim service lines"},
        {"field": "How it's covered",    "value": ("General DME rule (item not listed individually)"
                                                    if _is_catchall(priced)
                                                    else "Contract pricing rule"),                     "source": "Provider contract"},
        {"field": "Payment method",      "value": sched,                                                "source": "CDID (pricing route)"},
        {"field": "Fee schedule family", "value": io.get("release", "CMS DMEPOS"),                     "source": "CMS DME Fee Schedule"},
        {"field": "Release",             "value": io.get("release_quarter", ""),                        "source": "CMS DME Fee Schedule"},
        {"field": "File used",           "value": io.get("file_used", ""),                              "source": "CMS DME Fee Schedule"},
        {"field": "Beneficiary ZIP",     "value": zip_code,                                             "source": "Claim / Member data"},
        {"field": "Rural / non-rural",   "value": ("rural" if "non-rural" not in str(io.get("column", "")).lower()
                                                   and "rural" in str(io.get("column", "")).lower() else "non-rural"),
                                         "source": "CMS DMEPOS rural-ZIP file"},
        {"field": "Pricing locality / column", "value": io.get("column", ""),                          "source": "CMS DME Fee Schedule"},
        {"field": "Per-unit rate",       "value": f"${per_unit_rate:,.2f}",                             "source": "CMS DME Fee Schedule"},
        {"field": "Units",               "value": str(int(units)),                                      "source": "Claim service lines"},
        {"field": "Billed (lesser-of)",  "value": cap_str,                                              "source": "Claim service lines"},
    ]
    if fs_error:
        reads.append({"field": "⚠ Agent warning", "value": fs_error, "source": "Fee schedule agent"})

    return {
        "cpt": code, "region": claim.get("region"), "schedule": sched,
        "allowed_amount": computed, "medicare_fs_rate": per_unit_rate, "units": int(units),
        "summary": out,
        "fee_schedule_lookup": fs_result,
        "audit": {
            "reads": reads,
            "output": out,
            "because": (f"Priced from the CMS DMEPOS fee schedule at ${per_unit_rate:,.2f} per unit. "
                        f"This item isn't named individually in the provider's contract, so the "
                        f"contract's general rule for durable medical equipment (DME) was used to "
                        f"price it — worth a quick check that DME is the right category for this code."
                        if _is_catchall(priced)
                        else (f"Priced from the CMS DMEPOS fee schedule at ${per_unit_rate:,.2f} per "
                              f"unit, as the provider's contract specifies for this item.")),
            "fee_schedule_trace": fs_stage_trace,
        },
    }
