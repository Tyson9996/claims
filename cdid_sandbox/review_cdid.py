# -*- coding: utf-8 -*-
"""
CDID review — sandbox CLI.

Reads a real CDID Excel and reviews a claim against it (the "Reviewing CDID" tool). The CDID to use
is supplied here (the separate "find the right CDID" tool is future work).

Run:
  backend\.venv\Scripts\python.exe cdid_sandbox\review_cdid.py
  backend\.venv\Scripts\python.exe cdid_sandbox\review_cdid.py "path\to\some_CDID.xlsx"
"""
from __future__ import annotations

import io
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdid_loader import load_cdid_sync     # noqa: E402  (adaptive: Excel known/synonym/LLM + PDF)
from cdid_reviewer import review           # noqa: E402

_DEFAULT_CDID = os.path.join(os.path.dirname(__file__), "cdids",
                             "CDID_Master _ KAISER_010122  v1.xlsx")

# Sample claim (stand-in for the claim data + the already-found CDID). Exercises every path:
# exact rule, termed code, HCPCS-DME catch-all, CPT default, and a diagnosis line.
SAMPLE_CLAIM = {
    "lob": "Commercial",
    "dos": "20220615",
    "patient_type": "Professional",
    "provider_tin": "52-1326544",
    "provider_npi": "1730184409",
    "codes": [
        {"code": "L8210", "type": "CPT/HCPCS"},   # exact: 75% of billed
        {"code": "L8000", "type": "CPT/HCPCS"},   # exact: custom fee $37, lesser-of
        {"code": "L8100", "type": "CPT/HCPCS"},   # exact but TERMED 12/31/05 + cross-ref
        {"code": "E0601", "type": "HCPCS"},       # DME catch-all: CMS DME Fee Schedule
        {"code": "99213", "type": "CPT"},         # falls to DEFAULT row (65%, auth required)
        {"code": "Z12.31", "type": "ICD DX"},     # diagnosis — not priced
    ],
}


def _yn(v):
    return "YES" if v is True else "NO" if v is False else "?"


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_CDID
    if not os.path.exists(path):
        print("CDID not found:", path)
        return 1
    cdid = load_cdid_sync(path)
    ci = cdid["case_info"]
    print("=" * 90)
    print(f"CDID: {cdid['file']}   [adapter: {cdid.get('parse_mode')}  confidence: {cdid.get('confidence')}]")
    if cdid.get("error"):
        print("  load warning:", cdid["error"])
    print(f"  Vendor: {ci.get('vendor_name')}   FTIN: {ci.get('ftin')}   Specialty: {ci.get('primary_specialty')}")
    print(f"  Effective: {ci.get('effective_date')}   Renewal: {ci.get('renewal_date')}   Agreement: {ci.get('agreement_type')}")
    print(f"  LOBs priced: {', '.join(cdid['pricing'].keys())}   "
          f"Vendor locations: {len(cdid['vendor_locations'])}")
    print("=" * 90)

    claim = SAMPLE_CLAIM
    r = review(cdid, claim)
    print(f"\nCLAIM: LOB={claim['lob']}  DOS={claim['dos']}  Provider TIN={claim['provider_tin']} "
          f"NPI={claim['provider_npi']}  ({len(claim['codes'])} lines)")

    rc, va, lo = r["checks"]["right_cdid"], r["checks"]["validity"], r["checks"]["lob"]
    print("\n-- Review checks --")
    print(f"  [{_yn(rc['ok'])}] Right CDID    : TIN match={_yn(rc['tin_match'])} NPI match={_yn(rc['npi_match'])} "
          f"(location {rc['matched_location']}); cdid#={rc['cdid_number']}")
    print(f"  [{_yn(va['ok'])}] In effect     : DOS {va['dos']} within {va['effective_date']}–{va['renewal_date']}")
    print(f"  [{_yn(lo['covered'])}] LOB covered   : {lo['requested']} -> {lo['resolved_key']} "
          f"(sheet '{lo['pricing_sheet']}', timely filing {lo['timely_filing_days']} days)")

    print("\n-- Per-code classification & pricing verbiage --")
    for c in r["codes"]:
        flags = ("   ⚠ " + " | ".join(c["flags"])) if c["flags"] else ""
        print(f"  {c['code']:<8} {c['type']:<10} [{c['match']:<9}] {c['verbiage']}{flags}")

    s = r["summary"]
    print("\n-- Summary --")
    print(f"  right_cdid={_yn(s['right_cdid'])}  in_effect={_yn(s['in_effect_for_dos'])}  "
          f"lob_covered={_yn(s['lob_covered'])}  priced {s['codes_priced']}/{s['codes_total']} lines")
    if s["needs_attention"]:
        print("  needs attention: " + "; ".join(s["needs_attention"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
