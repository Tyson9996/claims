# -*- coding: utf-8 -*-
r"""
Fee Schedule Pricing Agent.

The CDID routes a held line to a GENERIC "price per Medicare/CMS fee schedule" instruction. This
agent turns that into a concrete price by reasoning through the questions a claims examiner asks:

  Stage 1  WHICH fee schedule family?  (DME vs ASC vs Clinical-Lab vs Physician vs Medicaid …)
           -- the real judgment. LLM decides from the codes / POS / LOB / CDID hint; a deterministic
              HCPCS classifier runs alongside as a guardrail and the two are reconciled.
  Stage 2  WHICH release?              -- DOS selects the quarterly file whose window covers the DOS.
  Stage 3  WHICH file in the release?  -- mail-order DTS? competitively bid (Former CBA)? else the
                                          main national DMEPOS schedule.
  Stage 4  WHICH column?               -- beneficiary state + rural/non-rural (rural from a separate file).
  Stage 5  WHICH row + value?          -- the HCPCS row and the per-unit fee for that column.
  Stage 6  PRICE                       -- fee x units, lesser-of-billed, apply the contract %.

Stages 2-6 are DETERMINISTIC (every $ is read from the CMS public-use files, never invented). Stage 1
and the closing narrative use the LLM (fail-safe: the deterministic decision always stands alone).
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional

import fee_data as fd

# Resolve the backend dir portably (local checkout + deployed container). This file lives at
# <root>/feeschedule_sandbox/, so backend is one level up + "backend". APP_ROOT overrides if set.
_BACKEND = os.path.join(
    os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "backend")


def _pp():
    if _BACKEND not in sys.path:
        sys.path.insert(0, _BACKEND)
    from agent import pdf_parser
    return pdf_parser


# ----------------------------------------------------- Stage 1: deterministic family guardrail
def classify_family_deterministic(codes: List[Dict[str, Any]], pos: str = "") -> Dict[str, Any]:
    """HCPCS/CPT-shape based family guess (the LLM's guardrail). Looks at the held/billed codes."""
    fams: Dict[str, int] = {}
    why: List[str] = []
    for c in codes:
        code = str(c.get("code") or c.get("procedure_code") or "").strip().upper()
        if not code or (c.get("type") or "").upper().startswith("ICD"):
            continue
        if re.fullmatch(r"[A-Z]\d{4}", code):                       # HCPCS Level II
            letter = code[0]
            if letter == "B":
                fams["PEN"] = fams.get("PEN", 0) + 1; why.append(f"{code}: B-code → enteral/parenteral (PEN)")
            elif letter in "AEKL":
                fams["DME"] = fams.get("DME", 0) + 1; why.append(f"{code}: {letter}-code → DMEPOS supply/equipment/orthotic")
            else:
                fams["PFS"] = fams.get("PFS", 0) + 1; why.append(f"{code}: HCPCS {letter}-code → physician/other")
        elif re.fullmatch(r"\d{5}", code):                          # CPT
            n = int(code)
            if 80000 <= n <= 89999:
                fams["CLAB"] = fams.get("CLAB", 0) + 1; why.append(f"{code}: 8xxxx CPT → clinical laboratory")
            elif 10000 <= n <= 69999 and str(pos).strip() in ("24", "ASC"):
                fams["ASC"] = fams.get("ASC", 0) + 1; why.append(f"{code}: surgical CPT at POS 24 → ASC")
            else:
                fams["PFS"] = fams.get("PFS", 0) + 1; why.append(f"{code}: CPT → physician fee schedule")
    family = max(fams, key=fams.get) if fams else None
    return {"family": family, "votes": fams, "reasons": why}


_FAMILY_SYSTEM = (
    "You are a claims-pricing routing agent. A claim line was held for manual pricing and the contract "
    "(CDID) says to price it per a Medicare/CMS FEE SCHEDULE, but not which one. Decide WHICH fee-schedule "
    "FAMILY applies. Choose exactly one from: DME (CMS DMEPOS — durable medical equipment, prosthetics, "
    "orthotics & supplies), PEN (parenteral/enteral nutrition), ASC (ambulatory surgical center), CLAB "
    "(clinical laboratory), PFS (physician fee schedule / RBRVS), MEDICAID (state Medicaid e.g. Medi-Cal). "
    "Base it on the held procedure code(s) and their descriptions, the place of service, the line of "
    "business, and the CDID hint. HCPCS Level-II letter codes (A/E/K/L) are almost always DMEPOS; "
    "compression/dressing A-codes (A6xxx) are DMEPOS surgical-dressing/compression items. Respond with a "
    "STRICT JSON object: {\"family\":\"DME\",\"confidence\":\"High|Medium|Low\",\"reasoning\":\"one or two "
    "sentences\"}. No prose outside the JSON."
)


async def classify_family_llm(claim: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        pp = _pp()
        lines = claim.get("lines_to_price_detail") or claim.get("codes") or []
        rows = []
        for c in lines:
            rows.append(f"  code={c.get('code') or c.get('procedure_code')} "
                        f"desc={c.get('procedure_desc') or c.get('desc') or ''} "
                        f"mod={c.get('modifier')} units={c.get('units')} pos={c.get('pos') or claim.get('place_of_service')}")
        directive = claim.get("cdid_directive") or {}
        user = (f"CDID hint: pricing_method={directive.get('pricing_method')} "
                f"fee_schedule_family_hint={directive.get('fee_schedule_family')}\n"
                f"LOB: {claim.get('lob')} | region: {claim.get('region')} | POS: {claim.get('place_of_service')}\n"
                f"Held line(s):\n" + "\n".join(rows) + "\n\nReturn the family JSON.")
        raw, err, _ = await pp._call_azure_raw(_FAMILY_SYSTEM, user)
        obj = pp._parse_json_object(raw or "")
        if obj and obj.get("family"):
            obj["family"] = str(obj["family"]).upper().strip()
            return obj
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ resolve locality
def _resolve_locality(claim: Dict[str, Any]) -> Dict[str, Any]:
    """Beneficiary state (for the column) + ZIP (for the rural check). Member state field is
    authoritative; ZIP3 is an advisory cross-check."""
    member = claim.get("member") or {}
    zip5 = re.sub(r"\D", "", str(member.get("zip") or claim.get("member_zip") or ""))[:5]
    state_field = (member.get("state") or claim.get("member_state") or "").strip().upper()
    zip_state = fd.state_from_zip(zip5) if zip5 else None
    flags: List[str] = []
    if state_field and len(state_field) == 2:
        state = state_field
        if zip_state and zip_state != state:
            flags.append(f"member state '{state}' disagrees with ZIP3 cross-check '{zip_state}' — used member state")
    elif zip_state:
        state = zip_state
        flags.append(f"no member state field; derived state '{zip_state}' from ZIP {zip5}")
    else:
        state = ""
        flags.append("could not resolve beneficiary state (no state field, ZIP unmapped)")
    return {"state": state, "zip": zip5, "zip3_state": zip_state, "source": member.get("source"), "flags": flags}


# ----------------------------------------------------------------------- pricing math
def _to_float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _lookup_rate(line: Dict[str, Any], release: Dict[str, Any], state: str, rural: bool) -> Dict[str, Any]:
    """Stage 5 — tool boundary. Finds the HCPCS row and reads the per-unit rate from the CMS file.
    Returns per_unit_rate only. Does NOT multiply by units or apply contract logic."""
    hcpcs = str(line.get("code") or line.get("procedure_code") or "").upper()
    mods = [line.get("modifier")] if line.get("modifier") else (line.get("modifiers") or [])
    units = _to_float(line.get("units")) or 1.0
    billed = _to_float(line.get("billed") if line.get("billed") is not None else line.get("billed_amount"))
    dme_path = release["files"].get("dmepos_main")
    out: Dict[str, Any] = {"hcpcs": hcpcs, "modifier": line.get("modifier"), "units": units, "billed": billed}

    row = fd.find_dmepos_row(dme_path, hcpcs, mods)
    out["row_found"] = row.get("found")
    if not row.get("found"):
        out["status"] = "no_fee_schedule_amount"
        out["note"] = (f"{hcpcs} is not on the DMEPOS fee schedule for this release — examiner would "
                       f"check the contract for default pricing, else deny (e.g. PRD06).")
        return out
    out.update({"category": row["category"], "jurisdiction": row["jurisdiction"],
                "short_desc": row["short_desc"], "ceiling": row["ceiling"], "floor": row["floor"],
                "row_modifier": row["modifier_1"], "row_candidates": row["candidates"]})
    rate = fd.read_state_rate(row["row"], state, rural)
    out["rate_lookup"] = rate
    if not rate.get("ok"):
        out["status"] = "state_unresolved"; out["note"] = rate.get("error"); return out
    per_unit = rate["amount"]
    if per_unit <= 0 and rate.get("nr_amount", 0) > 0 and rural:
        per_unit = rate["nr_amount"]
        out["rural_fallback"] = "rural column $0.00 for this non-CBA code → used Non-Rural amount"
    out.update({"per_unit_rate": per_unit, "status": "rate_found"})
    return out


def _downstream_pricing(rate_result: Dict[str, Any], contract_pct: float, lesser_of: bool) -> Dict[str, Any]:
    """Stage 6 — handled by the claim flow, NOT this tool.
    Shown in the sandbox for reference. integration_output does not include this."""
    per_unit = rate_result.get("per_unit_rate", 0.0)
    units = rate_result.get("units", 1.0)
    billed = rate_result.get("billed")
    fs_total = round(per_unit * units, 2)
    allowed = fs_total
    basis = "fee schedule rate × units"
    if lesser_of and billed is not None:
        allowed = round(min(fs_total, billed), 2)
        basis = "lesser of (fee schedule × units) vs billed"
    if contract_pct and contract_pct != 100:
        allowed = round(allowed * contract_pct / 100.0, 2)
        basis += f", × {contract_pct}% contract rate"
    return {"fs_total": fs_total, "allowed": allowed, "pricing_basis": basis,
            "units": units, "per_unit_rate": per_unit, "billed": billed}


# ----------------------------------------------------------------------- orchestrator
async def price_claim(claim: Dict[str, Any], use_llm: bool = True) -> Dict[str, Any]:
    """Run the full agent and return the decision trace + per-line pricing + summary."""
    directive = claim.get("cdid_directive") or {}
    contract_pct = _to_float(directive.get("contract_percent")) or 100.0
    lesser_of = directive.get("lesser_of_billed", True)

    # which lines to price (PRP10 scope) + their detail
    scope = claim.get("lines_to_price") or []
    all_lines = claim.get("lines") or []
    scoped = [ln for ln in all_lines if ln.get("line") in scope] or all_lines[:1]
    claim = dict(claim, lines_to_price_detail=scoped)
    stages: List[Dict[str, Any]] = []

    # -- Stage 1: family
    det = classify_family_deterministic(scoped, claim.get("place_of_service", ""))
    llm = await classify_family_llm(claim) if use_llm else None
    hint = (directive.get("fee_schedule_family") or "").upper().strip() or None
    family = (llm or {}).get("family") or det.get("family") or hint or "DME"
    agree = len({x for x in [family, det.get("family"), hint] if x}) == 1
    stages.append({
        "id": "family", "title": "1 · Which fee schedule?",
        "decision": f"{family} — {fd.FEE_FAMILIES.get(family, family)}",
        "inputs": {"held_codes": [c.get("code") or c.get("procedure_code") for c in scoped],
                   "descriptions": [c.get("procedure_desc") or c.get("desc") for c in scoped],
                   "pos": claim.get("place_of_service"), "lob": claim.get("lob"),
                   "cdid_hint": hint},
        "llm": llm, "deterministic": det, "agreement": agree,
        "confidence": (llm or {}).get("confidence") or ("High" if agree else "Medium"),
        "reasoning": (llm or {}).get("reasoning")
        or f"Held code(s) classify as {family} ({'; '.join(det.get('reasons') or []) or 'by HCPCS shape'}).",
    })
    if family != "DME":
        stages.append({"id": "scope", "title": "Out of sandbox scope",
                       "decision": f"Would route to the {fd.FEE_FAMILIES.get(family, family)}",
                       "reasoning": "Only the CMS DMEPOS release (dme26b) is loaded in this sandbox; "
                                    "other families are recognized but their files are not present."})
        return {"claim_id": claim.get("new_claim_id") or claim.get("claim_number"), "family": family,
                "directive": directive, "stages": stages, "lines": [], "summary":
                {"status": "out_of_scope", "family": family}, "assumptions": _ASSUMPTIONS, "narrative": None}

    # -- Stage 2: release (DOS)
    dos = claim.get("dos") or (scoped[0].get("dos_begin") if scoped else "")
    chosen, fam_releases = fd.pick_release("DME", dos)
    stages.append({
        "id": "release", "title": "2 · Which release? (DOS-based)",
        "decision": (f"{chosen['folder']} — {chosen['quarter']} {chosen['year']} "
                     f"(effective {chosen['effective_start']} … {chosen['effective_end']})") if chosen else "no release covers this DOS",
        "inputs": {"dos": fd._norm_dos(dos), "releases_available": [r["folder"] for r in fam_releases]},
        "reasoning": (f"DOS {fd._norm_dos(dos)} falls inside the {chosen['quarter']} {chosen['year']} window "
                      f"→ use that quarterly file. The DMEPOS schedule is replaced quarterly, so the release "
                      f"is chosen by DOS.") if chosen else "DOS outside every loaded release window.",
    })
    if not chosen:
        return {"claim_id": claim.get("new_claim_id"), "family": "DME", "directive": directive,
                "stages": stages, "lines": [], "summary": {"status": "no_release"},
                "assumptions": _ASSUMPTIONS, "narrative": None}

    # -- Stage 3: file within release
    primary = scoped[0] if scoped else {}
    pmods = [primary.get("modifier")] if primary.get("modifier") else (primary.get("modifiers") or [])
    dts = fd.dme_is_mail_order_dts(primary.get("code") or primary.get("procedure_code"), pmods)
    cba = fd.dme_check_competitive_bid(chosen["files"].get("cba_fee"),
                                       primary.get("code") or primary.get("procedure_code"))
    if dts:
        file_decision, file_role = "Former CBA National Mail-Order DTS file", "cba_mailorder"
    elif cba.get("competitively_bid"):
        file_decision, file_role = "Former CBA Fee Schedule file", "cba_fee"
    else:
        file_decision, file_role = os.path.basename(chosen["files"].get("dmepos_main", "DMEPOS main")), "dmepos_main"
    stages.append({
        "id": "file", "title": "3 · Which file in the release?",
        "decision": file_decision,
        "checks": {"mail_order_dts": dts, "competitively_bid": cba},
        "inputs": {"files_in_release": {k: os.path.basename(v) for k, v in chosen["files"].items()}},
        "reasoning": ("Diabetic-testing supply billed mail-order (KL) → National Mail-Order DTS file." if dts
                      else "HCPCS is in the Former CBA fee file (competitively bid) → use that file." if cba.get("competitively_bid")
                      else "Not a mail-order DTS code and not present in the Former CBA fee file "
                           "(so not competitively bid) → the main national DMEPOS schedule."),
    })

    # -- Stage 4: locality / column
    loc = _resolve_locality(claim)
    rural_chk = fd.is_rural_zip(chosen["files"].get("rural_zip"), loc["zip"])
    rural = bool(rural_chk.get("present"))
    stages.append({
        "id": "locality", "title": "4 · Which column? (state + rural/non-rural)",
        "decision": f"{loc['state']} · {'RURAL' if rural else 'NON-RURAL'}",
        "inputs": {"member_zip": loc["zip"], "member_state": loc["state"], "zip3_crosscheck": loc["zip3_state"]},
        "checks": {"rural_zip_lookup": rural_chk},
        "reasoning": (f"Beneficiary residence resolves to {loc['state']}. ZIP {loc['zip']} is "
                      f"{'listed in' if rural else 'NOT in'} this release's rural-ZIP file → "
                      f"{'rural' if rural else 'non-rural'} column. (For non-CBA codes only the Non-Rural "
                      f"column is populated anyway.)"),
        "flags": loc["flags"],
    })
    if not loc["state"]:
        return {"claim_id": claim.get("new_claim_id"), "family": "DME", "directive": directive,
                "stages": stages, "lines": [], "summary": {"status": "no_state"},
                "assumptions": _ASSUMPTIONS, "narrative": None}

    # -- Stage 5: per-line row + per-unit rate  (TOOL BOUNDARY — returns here)
    rated: List[Dict[str, Any]] = []
    for ln in all_lines:
        res = _lookup_rate(ln, chosen, loc["state"], rural)
        res["line"] = ln.get("line")
        res["in_scope"] = ln.get("line") in scope
        rated.append(res)
    scoped_rated = [p for p in rated if p["in_scope"]]
    stages.append({
        "id": "row_rate", "title": "5 · Row + per-unit rate  ← tool returns here",
        "decision": "; ".join(
            f"{p['hcpcs']} row found in {file_decision} → per-unit rate ${p.get('per_unit_rate','?')}"
            for p in scoped_rated if p.get("status") == "rate_found") or "—",
        "reasoning": "Located the HCPCS row in the chosen file and read the per-unit fee for the "
                     "resolved state/rural column. This is the value the tool returns to the claim flow.",
    })

    # -- Stage 6: downstream calculation — CLAIM FLOW'S JOB, not returned by this tool
    downstream: List[Dict[str, Any]] = []
    for p in rated:
        if p.get("status") == "rate_found":
            ds = _downstream_pricing(p, contract_pct, lesser_of)
            ds["line"] = p["line"]
            ds["in_scope"] = p["in_scope"]
            ds["hcpcs"] = p["hcpcs"]
            ds["short_desc"] = p.get("short_desc", "")
            ds["modifier"] = p.get("modifier")
            ds["category"] = p.get("category", "")
            ds["jurisdiction"] = p.get("jurisdiction", "")
            ds["rural_fallback"] = p.get("rural_fallback")
            ds["row_found"] = p.get("row_found")
            downstream.append(ds)
        else:
            downstream.append(dict(p, status=p.get("status", "no_rate")))
    scoped_ds = [d for d in downstream if d.get("in_scope")]
    downstream_stage = {
        "id": "downstream", "title": "6 · Downstream: units × rate → lesser-of → contract %  (claim flow's job)",
        "_downstream": True,
        "decision": "; ".join(
            f"${d.get('per_unit_rate','?')}/unit × {d.get('units')} = ${d.get('fs_total','?')}"
            f" → allowed ${d.get('allowed','?')}"
            for d in scoped_ds if d.get("allowed") is not None) or "—",
        "reasoning": "This calculation is NOT performed by the fee schedule lookup tool. "
                     "It is shown here for reference only. The claim flow nodes handle: "
                     "rate × units, lesser-of-billed comparison, and contract % application.",
    }

    # integration_output: what the tool returns to the PoC claim flow
    integration_output = {
        "tool": "dme_fee_schedule_lookup",
        "per_unit_rate": scoped_rated[0].get("per_unit_rate") if scoped_rated else None,
        "hcpcs": scoped_rated[0].get("hcpcs") if scoped_rated else None,
        "short_desc": scoped_rated[0].get("short_desc") if scoped_rated else None,
        "release": chosen.get("folder"),
        "release_quarter": f"{chosen.get('quarter')} {chosen.get('year')}",
        "file_used": file_decision,
        "column": f"{loc['state']} {'RURAL' if rural else 'NON-RURAL'}",
        "status": "rate_found" if scoped_rated and all(p.get("status") == "rate_found" for p in scoped_rated) else "review",
        "stage_trace": [s for s in stages if not s.get("_downstream")],
    }

    in_scope_allowed = round(sum(d.get("allowed", 0) or 0 for d in scoped_ds), 2)
    result = {
        "claim_id": claim.get("new_claim_id") or claim.get("claim_number"),
        "family": "DME", "family_name": fd.FEE_FAMILIES["DME"],
        "directive": directive, "release": {k: chosen[k] for k in
                                             ("folder", "quarter", "year", "effective_start", "effective_end")},
        "file_used": file_decision, "locality": {"state": loc["state"], "rural": rural, "zip": loc["zip"]},
        "stages": stages + [downstream_stage],
        "lines": downstream,
        "integration_output": integration_output,
        "summary": {
            "status": "rate_found" if scoped_rated and all(p.get("status") == "rate_found" for p in scoped_rated) else "review",
            "in_scope_lines": [p["line"] for p in scoped_rated],
            "in_scope_per_unit_rate": scoped_rated[0].get("per_unit_rate") if scoped_rated else None,
            "downstream_allowed_preview": in_scope_allowed,
            "contract_percent": contract_pct, "lesser_of_billed": lesser_of,
        },
        "assumptions": _ASSUMPTIONS,
        "narrative": None,
    }
    if use_llm:
        result["narrative"] = await _narrate(result)
    return result


_ASSUMPTIONS = [
    "Locality basis = the BENEFICIARY's permanent residence (state for the column, ZIP for the rural "
    "check), per CMS DMEPOS rules — not the supplier's location. The PRP10 claim extract does not carry "
    "the member ZIP, so it is taken from member demographics (Arlington, VA 22201).",
    "Rate column = Non-Rural — (a) ZIP 22201 is not in the quarterly rural-ZIP file and (b) A6583 is a "
    "non-competitively-bid LC (compression) code, for which only the Non-Rural column is populated.",
    "Contract reimbursement = 100% of the fee schedule (the CDID states fee-schedule pricing with no "
    "stated reduction); lesser-of-billed is applied per the PRP10 manual-pricing convention.",
    "Anatomical modifier RT/LT does not change the DMEPOS row for A6583 (single fee, no NU/RR/UE split); "
    "it is informational. Units multiply the per-unit fee.",
    "Only the PRP10 line-level held line(s) are in pricing scope; other lines are priced for context and "
    "marked out-of-scope.",
]

_NARRATE_SYSTEM = (
    "You are a claims-pricing reviewer assistant. You are given the STRUCTURED decision trace of a "
    "fee-schedule pricing agent (family choice, release, file, locality column, row, value, final price). "
    "Write a tight, plain-language walkthrough a claims examiner can read to TRUST the number: for each "
    "stage say what was decided and WHY, then state the final allowed amount and how it was computed "
    "(rate × units, lesser-of-billed, contract %). Be faithful to the data — never invent amounts. Output "
    "PLAIN TEXT, short numbered points, no markdown headers."
)


async def _narrate(result: Dict[str, Any]) -> Optional[str]:
    try:
        pp = _pp()
        L = [f"Family: {result['family']} ({result.get('family_name')})"]
        for s in result.get("stages", []):
            L.append(f"{s['title']}: {s['decision']} — {s.get('reasoning','')}")
        io = result.get("integration_output") or {}
        L.append(f"Tool returns per_unit_rate: ${io.get('per_unit_rate')} for {io.get('hcpcs')} ({io.get('short_desc')})")
        for p in result.get("lines", []):
            if p.get("in_scope"):
                L.append(f"Line {p.get('line')} {p.get('hcpcs')} ({p.get('short_desc','')}): "
                         f"rate ${p.get('per_unit_rate')} × {p.get('units')} units = ${p.get('fs_total')}, "
                         f"billed ${p.get('billed')} → downstream allowed ${p.get('allowed')} [{p.get('pricing_basis')}]")
        L.append(f"Downstream allowed preview (claim flow): ${result['summary'].get('downstream_allowed_preview')}")
        raw, err, _ = await pp._call_azure_raw(_NARRATE_SYSTEM, "DECISION TRACE:\n" + "\n".join(L) +
                                               "\n\nWrite the examiner walkthrough.")
        return (raw or "").strip() or None
    except Exception:
        return None
