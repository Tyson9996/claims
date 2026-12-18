# CDID Sandbox — Reviewing CDID (standalone, pre-integration)

A small, self-contained tool that reads a **real CDID contract-pricing Excel** and reviews a claim
against it. It is deliberately **separate from the PoC app** for now; later it replaces the mock CDID
lookup (`backend/agent/mock_systems.py` → `Mockdata/PRP10/mock_cdid.json`) with the actual workbook.

There are conceptually **two tools**:
1. **Find the right CDID** — given claim data (TIN/market/LOB/DOS), pick which CDID workbook applies. *(future — for now the CDID is supplied.)*
2. **Review the CDID** — the focus here. ⬇

## What "Review the CDID" does
Given a parsed CDID + a claim it checks:
1. **Right CDID?** — claim provider **TIN/NPI** vs the contract FTIN + vendor locations.
2. **In effect?** — claim **DOS** within `[effective_date, renewal_date]`.
3. **LOB covered?** — claim **line of business** is priced in the CDID (+ timely-filing days).
4. **Classify & price each code** — for every claim line (procedure / HCPCS / rev / diagnosis), find the
   applicable pricing rule and render the **payment verbiage** in plain language:
   - priority: **exact code rule → catch-all (All HCPCS / DME / All Procedures) → default-reimbursement row**, ties broken by **payment hierarchy**;
   - flags **TERMED** codes (+ cross-ref), **DEFAULT-row** pricing, **AUTH-required / manual** pricing, patient-type mismatch;
   - diagnosis (ICD DX/PX) lines are classified as informational (not separately priced under a DME pricing contract).

## Files
- `cdid_reader.py` — parse a CDID workbook → structured dict (`case_info`, `vendor_locations`, `pricing[lob] = {sheet, rules[]}`). This is the part that will replace the mock-json lookup.
- `cdid_reviewer.py` — `review(cdid, claim)` → the checks above as a structured result.
- `review_cdid.py` — CLI demo: loads a CDID + a sample claim and prints a readable review.
- `cdids/` — drop CDID Excel files here.

## Run
```
backend\.venv\Scripts\python.exe cdid_sandbox\review_cdid.py
backend\.venv\Scripts\python.exe cdid_sandbox\review_cdid.py "cdid_sandbox\cdids\<other CDID>.xlsx"
```
(Needs `openpyxl`, already in the backend venv. Any Python 3 with `openpyxl` works — no PoC backend import.)

## CDID workbook layout this reader understands
- **MIRA Case Info** — key/value header (vendor, contract name, effective/renewal dates, CDID #, FTIN, specialty) + a **Lines-of-Business** table (LOB + timely-filing days).
- **Vendor Info** — one row per vendor location (Vendor ID, TIN, NPI, MIRA ID).
- **Per-LOB pricing sheets** (`COM`, `VA Medicaid (HMV)`, `MD Medicaid (HMM)`, `Medicare Adv (SRA)`): columns
  `Effective Date | Service Name | Patient Type | Code | Code Type | Payment Methodology | Amount | Lesser of | Hierarchy | Default Reimbursement | comments…`. Columns are matched by header text, so column shifts are tolerated.
- **Sheet1** — controlled vocab (code types, methodologies); not parsed.

## Assumptions / known limits (first cut — refine as needed)
- `Amount` interpretation by methodology: *Percent of Billed* → `amount×100`%; *Custom Fee Schedule* → `$amount`; *…Fee Schedule* (CMS/VA/MD) → `amount×100`% of that schedule (the actual schedule $ is not in the workbook).
- LOB aliases handled: Commercial/COM, Medicare Advantage/MCR/SRA, VA Medicaid/HMV, MD Medicaid/HMM.
- Diagnosis (ICD) lines are not priced (informational). Rev-code-specific rules aren't present in this CDID; a rev code would fall to catch-all/default like any other.
- The CDID number cell is blank in this sample workbook — identity is confirmed via FTIN/NPI instead.

## Integration path (later)
`cdid_reader.read_cdid()` output maps onto what `mock_systems._cdid_data()` returns today (vendor TIN/NPI,
LOB, effective/expiration, pricing). To wire in: have the CDID lookup read the workbook (selected by the
"find the right CDID" tool) instead of `mock_cdid.json`, and feed `pricing[lob].rules` to the pricing step.
