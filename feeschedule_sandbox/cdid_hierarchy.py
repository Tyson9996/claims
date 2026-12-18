# -*- coding: utf-8 -*-
r"""
CDID payment-hierarchy WALK (live pricing; MAS7012-scoped).

The CDID lists several pricing rules for a service, each tagged with a Payment Hierarchy number.
Pricing is NOT "pick the lowest-hierarchy rule and stop" — it is a WALK: try each applicable rule
in hierarchy order and stop at the first that ACTUALLY YIELDS A PRICE. A rule can "match" a code
yet fail to price it (the code isn't on that fee schedule, or is listed-but-not-payable), and then
the walk must FALL THROUGH to the next hierarchy level. Being present in a fee-schedule file is not
the same as being payable from it.

Comfort Care (Commercial) catch-all ladder:
  h4  CMS DME Fee Schedule   (dme26b)  -> look the HCPCS up on DMEPOS
  h5  CMS Fee Schedule       (rvu26b)  -> look it up on the Physician Fee Schedule (STATUS-aware)
  h6  Default 65% of billed            -> "Apply Modifiers", "Auth Required, Pend for Manual Pricing"
Specific codes (h1-3) are matched by exact HCPCS/CPT and priced by their own methodology.

A6593: no exact rule -> h4 DME miss -> h5 PFS status 'X' (not payable) -> h6 65% of billed.
A6583: h4 DME hit ($160.13/unit) -> priced there, never reaches h5/h6.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import fee_data as fd

_CATCHALL_CODES = {"DME", "ALL HCPCS", "ALL PROCEDURES", "ALL OTHER PROCEDURES", "DEFAULT"}
_CATCHALL_NAMES = {"all hcpcs", "default", "all procedures", "all other procedures"}


def _io(*items) -> List[Dict[str, str]]:
    """Reviewer-friendly [{label, value, source}] list of what a hierarchy level LOOKED UP — its
    lookup INPUTS (code, DOS, ZIP, locality, pricing column, PFS status, …), EACH tagged with the
    source system it came from (a claim/member field, a fee-schedule file, or the contract) so the UI
    can hyperlink the parameter to that source. Empty values dropped. Accepts (label, value) or
    (label, value, source) tuples. Generic: every level fills in whatever it searched on."""
    out: List[Dict[str, str]] = []
    for it in items:
        label, value = it[0], it[1]
        source = it[2] if len(it) > 2 else ""
        if value in (None, "", [], "None"):
            continue
        out.append({"label": str(label), "value": str(value), "source": str(source)})
    return out


def _h(rule: Dict[str, Any]) -> float:
    v = rule.get("hierarchy")
    return v if isinstance(v, (int, float)) else 999.0


def applicable_rules(rules: List[Dict[str, Any]], code: str) -> List[Dict[str, Any]]:
    """Rules that could price this code: an exact HCPCS/CPT match OR a catch-all/default rule,
    sorted by payment hierarchy (ascending — the order the walk tries them in)."""
    c = str(code or "").upper().strip()
    out: List[Dict[str, Any]] = []
    for r in rules or []:
        rcode = str(r.get("code") or "").upper().strip()
        name = str(r.get("service_name") or "").strip().lower()
        default = str(r.get("default_reimbursement") or "").strip().lower() in ("yes", "y", "true")
        if rcode == c or rcode in _CATCHALL_CODES or name in _CATCHALL_NAMES or default:
            out.append(r)
    return sorted(out, key=_h)


def _dme_price(code: str, mods: List[str], state: str, zip5: str, dos: str,
               root: Optional[str]) -> Dict[str, Any]:
    """h4 — CMS DMEPOS lookup. Returns priced=True + per_unit when found & payable, else a miss.
    Always returns `inputs` = the parameters this lookup searched on (HCPCS, DOS, state, ZIP, the
    fee-schedule release, locality, pricing column) so the walk can show them whether it hit or missed."""
    rel, _ = fd.pick_release("DME", dos, root)
    rel_id = (rel or {}).get("folder")
    inputs = _io(("HCPCS", code, "Claim service lines"), ("DOS", dos, "Claim data"),
                 ("State", state, "Member eligibility"), ("Beneficiary ZIP", zip5, "Member eligibility"),
                 ("Fee schedule", rel_id, "CMS DME Fee Schedule"))
    if not rel:
        return {"priced": False, "note": "no DMEPOS release covers the DOS", "inputs": inputs}
    row = fd.find_dmepos_row(rel["files"].get("dmepos_main"), code, mods)
    if not row.get("found"):
        return {"priced": False, "note": f"{code} not on the DMEPOS fee schedule", "inputs": inputs}
    rural = bool(fd.is_rural_zip(rel["files"].get("rural_zip"), zip5).get("present"))
    inputs = inputs + _io(("Locality", "rural" if rural else "non-rural", "CMS DMEPOS rural-ZIP file"))
    rate = fd.read_state_rate(row["row"], state, rural)
    if not rate.get("ok"):
        return {"priced": False, "note": rate.get("error"), "inputs": inputs}
    inputs = inputs + _io(("Pricing column", rate.get("column_name"), "CMS DME Fee Schedule"))
    amt = rate["amount"] if rate["amount"] > 0 else rate.get("nr_amount", 0.0)
    if amt <= 0:
        return {"priced": False, "note": "DMEPOS row is $0.00 for this locality", "inputs": inputs}
    return {"priced": True, "per_unit": amt, "column": rate.get("column_name"), "inputs": inputs}


def _result(h, rule, meth, allowed, auth_required, trace, note=""):
    return {"hierarchy": h, "rule": rule, "methodology": meth, "allowed": allowed,
            "auth_required": auth_required, "trace": trace, "note": note}


def resolve(code: str, code_type: str, billed: float, units: int, state: str, zip5: str,
            dos: str, mods: Optional[List[str]], rules: List[Dict[str, Any]],
            root: Optional[str] = None) -> Dict[str, Any]:
    """Walk the CDID hierarchy for one held line and return the resolved pricing + a step trace."""
    billed = float(billed or 0.0)
    units = int(units or 1) or 1
    mods = mods or []
    c = str(code or "").upper().strip()
    trace: List[Dict[str, Any]] = []

    # The CDID payment hierarchy is checked top-down: the contract's individually-listed service codes
    # come first, and only if the billed code isn't one of them does the walk fall to the contract's
    # general rules (fee schedules, then the default). applicable_rules() drops the specific codes that
    # don't match, so without this the walk looks like it started at the DME fee schedule with nothing
    # said about the listed-code check that came first. Record that first attempt explicitly (plain
    # language, no hierarchy numbers) so the walk reads as a complete traversal.
    has_specific_match = any(str(r.get("code") or "").upper().strip() == c for r in (rules or []))
    if not has_specific_match:
        trace.append({"hierarchy": None, "methodology": "Individually-listed contract codes",
                      "source": "Provider contract (CDID)",
                      "inputs": _io(("HCPCS", c, "Claim service lines")),
                      "result": f"{c} isn't listed on its own, so the contract's general rules apply"})

    for r in applicable_rules(rules, code):
        h = r.get("hierarchy")
        meth = str(r.get("payment_methodology") or "")
        low = meth.lower()
        amount = r.get("amount")
        lesser = str(r.get("lesser_of") or "").strip().lower() in ("yes", "y", "true")
        auth_required = bool(re.search(r"\bauth", str(r.get("comments") or ""), re.I))
        is_exact = str(r.get("code") or "").upper().strip() == c

        # h1-3 — specific listed code (exact match), priced by its own methodology
        if is_exact and amount is not None:
            if "percent of billed" in low:
                allowed = round(billed * float(amount), 2)
                trace.append({"hierarchy": h, "methodology": meth,
                              "source": "Provider contract (CDID)",
                              "inputs": _io(("HCPCS", c, "Claim service lines"),
                                            ("Contract rate", f"{float(amount)*100:.0f}% of billed", "Provider contract (CDID)"),
                                            ("Billed", f"${billed:,.2f}", "Claim service lines")),
                              "result": f"exact code → {float(amount)*100:.0f}% of billed = ${allowed:,.2f}"})
                return _result(h, r, meth, allowed, auth_required, trace)
            if "fee schedule" in low:  # custom/specific fee-schedule dollar amount
                fs = round(float(amount) * units, 2)
                allowed = round(min(fs, billed), 2) if (lesser and billed) else fs
                trace.append({"hierarchy": h, "methodology": meth,
                              "source": "Provider contract (CDID)",
                              "inputs": _io(("HCPCS", c, "Claim service lines"),
                                            ("Contract fee", f"${amount}/unit", "Provider contract (CDID)"),
                                            ("Units", units, "Claim service lines")),
                              "result": f"exact code → custom fee ${amount}/unit × {units} = ${allowed:,.2f}"})
                return _result(h, r, meth, allowed, auth_required, trace)

        # h4 — CMS DME Fee Schedule
        if "dme fee schedule" in low or ("dme" in low and "fee schedule" in low):
            d = _dme_price(c, mods, state, zip5, dos, root)
            _dme_inputs = d.get("inputs", [])
            if d.get("priced"):
                fs = round(d["per_unit"] * units, 2)
                allowed = round(min(fs, billed), 2) if (lesser and billed) else fs
                trace.append({"hierarchy": h, "methodology": meth, "source": "CMS DME Fee Schedule", "inputs": _dme_inputs,
                              "result": f"CMS DME FS ${d['per_unit']:,.2f}/unit ({d.get('column')}) × {units} = ${allowed:,.2f}"})
                return _result(h, r, meth, allowed, auth_required, trace)
            trace.append({"hierarchy": h, "methodology": meth, "source": "CMS DME Fee Schedule", "inputs": _dme_inputs,
                          "result": f"miss — {d.get('note')}"})
            continue

        # h5 — CMS (Physician) Fee Schedule — STATUS-aware: listed ≠ payable
        if "fee schedule" in low and "dme" not in low:
            p = fd.pfs_lookup(c, root)
            _pfs_inputs = _io(("HCPCS", c, "Claim service lines"), ("DOS", dos, "Claim data"),
                              ("PFS status", p.get("status_code"), "CMS Physician Fee Schedule"))
            if p.get("payable"):
                trace.append({"hierarchy": h, "methodology": meth, "source": "CMS Physician Fee Schedule", "inputs": _pfs_inputs,
                              "result": f"PFS payable (status {p.get('status_code')})"})
                return _result(h, r, meth, None, auth_required, trace,
                               note="PFS payable — RVU×GPCI×CF $ computation still to be built")
            trace.append({"hierarchy": h, "methodology": meth, "source": "CMS Physician Fee Schedule", "inputs": _pfs_inputs,
                          "result": f"miss — {p.get('note')}"})
            continue

        # h6 — default percent of billed
        if "percent of billed" in low and amount is not None:
            allowed = round(billed * float(amount), 2)
            _u = f" ({units} units)" if units and units != 1 else ""
            trace.append({"hierarchy": h, "methodology": meth,
                          "source": "Provider contract (CDID)",
                          "inputs": _io(("Billed", f"${billed:,.2f}", "Claim service lines"),
                                        ("Units", units, "Claim service lines"),
                                        ("Rate", f"{float(amount)*100:.0f}% of billed", "Provider contract (CDID)")),
                          "result": f"default {float(amount)*100:.0f}% of billed ${billed:,.2f}{_u} = ${allowed:,.2f}"})
            return _result(h, r, meth, allowed, auth_required, trace)

    trace.append({"hierarchy": None, "methodology": None, "inputs": [], "result": "no level produced a price"})
    return _result(None, None, None, None, False, trace, note="no hierarchy level produced a price")
