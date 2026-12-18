"""
Scenario Playground — pre-crafted claim fixtures for each DLP.

Each scenario is entirely self-contained (no CSV pollution, no queue changes).
The playground endpoint injects the claim into an ephemeral state, runs the
flow walk, and returns enriched results with human-readable summaries.
"""
from __future__ import annotations
import json
import os
from typing import Dict, List

SCENARIOS: List[Dict] = [
    # ── AUH12 ──────────────────────────────────────────────────────────────────
    {
        "id":          "auh12_happy_path",
        "dlp_id":      "DIN-01-200-115",
        "dlp_code":    "AUH12",
        "title":       "Auth Found — Claim Linked",
        "expected":    "linked",
        "description": (
            "A standard Commercial CMS-1500 claim where a valid, unexpired "
            "authorization is on file for the member's vendor and date of service. "
            "The engine locates the referral, confirms DOS and counters, links it, "
            "and clears the AUH12 hold."
        ),
        "claim": {
            "claim_id":      "PLAY-AUH12-LINKED",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-001",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-15",
            "dos_to":        "2026-04-15",
            "billed_amount": "850.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-A001",
            "member_name":   "Linda Martinez",
            "member_dob":    "1978-06-15",
            "vendor_id":     "VEND-001",
            "vendor_name":   "Bay Area Medical Group",
            "provider_id":   "PRV-001",
            "provider_name": "Dr. Anil Khanna",
            "pos_code":      "11",
            "pos_zip":       "94105",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["AUH12"],
            "line_cpt":      "99213",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "850.00",
        },
    },
    {
        "id":          "auh12_cigna_route",
        "dlp_id":      "DIN-01-200-115",
        "dlp_code":    "AUH12",
        "title":       "Cigna Pricing Flag — Auto-Routed",
        "expected":    "routed",
        "description": (
            "Claim carries the CGD01 Cigna pricing info code. Per DLP §4 Step 1, "
            "this short-circuits the authorization check entirely and routes the "
            "claim directly to the Cigna pricing pool for repricing."
        ),
        "claim": {
            "claim_id":      "PLAY-AUH12-CIGNA",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-002",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-20",
            "dos_to":        "2026-04-20",
            "billed_amount": "320.00",
            "region":        "SCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-A001",
            "member_name":   "Robert Chen",
            "member_dob":    "1965-03-22",
            "vendor_id":     "VEND-002",
            "vendor_name":   "Southern CA Specialists",
            "provider_id":   "PRV-002",
            "provider_name": "Dr. Maria Lopez",
            "pos_code":      "22",
            "pos_zip":       "90210",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-CIGNA",
            "info_codes":    ["CGD01"],
            "hold_codes":    ["AUH12"],
            "line_cpt":      "93000",
            "line_rev_code": "0730",
            "line_units":    "1",
            "line_charge":   "320.00",
        },
    },
    {
        "id":          "auh12_er_override",
        "dlp_id":      "DIN-01-200-115",
        "dlp_code":    "AUH12",
        "title":       "ER Admission — Auth Requirement Overridden",
        "expected":    "overridden",
        "description": (
            "Emergency room claim with revenue code 0451 (ER Visit). Per DLP §9 "
            "Watch-outs, ER claims may never be denied for lack of authorization — "
            "the auth requirement is overridden and the claim adjudicates in-network."
        ),
        "claim": {
            "claim_id":      "PLAY-AUH12-ER",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-003",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-22",
            "dos_to":        "2026-04-22",
            "billed_amount": "4200.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-B002",
            "member_name":   "James Nguyen",
            "member_dob":    "1990-11-08",
            "vendor_id":     "VEND-ER",
            "vendor_name":   "Northern California Emergency Medicine Group",
            "provider_id":   "PRV-001",
            "provider_name": "Dr. Anil Khanna",
            "pos_code":      "23",
            "pos_zip":       "94102",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["AUH12"],
            "line_cpt":      "99285",
            "line_rev_code": "0451",
            "line_units":    "1",
            "line_charge":   "4200.00",
        },
    },
    {
        "id":          "auh12_no_auth_deny",
        "dlp_id":      "DIN-01-200-115",
        "dlp_code":    "AUH12",
        "title":       "No Auth on File — Denied (AUD01)",
        "expected":    "denied",
        "description": (
            "No valid authorization exists for this member/vendor combination. "
            "The provider is non-contracted Commercial. Per DLP §7 Deny Matrix, "
            "non-contracted claims without auth receive denial code AUD01."
        ),
        "claim": {
            "claim_id":      "PLAY-AUH12-DENY",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-004",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-10",
            "dos_to":        "2026-04-10",
            "billed_amount": "1800.00",
            "region":        "SCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-NO-AUTH",
            "member_name":   "Patricia Walsh",
            "member_dob":    "1955-02-14",
            "vendor_id":     "VEND-OON",
            "vendor_name":   "Desert Valley Surgery Center",
            "provider_id":   "PRV-OON-001",
            "provider_name": "Dr. Kevin Park (Non-Contracted)",
            "pos_code":      "24",
            "pos_zip":       "85001",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["AUH12"],
            "line_cpt":      "27447",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "1800.00",
        },
    },

    # ── PRP10 ──────────────────────────────────────────────────────────────────
    {
        "id":          "prp10_standard",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "External Provider — Pricing Verification",
        "expected":    "routed",
        "description": (
            "Standard Commercial CMS-1500 from a non-Plan (external) provider. "
            "No CLP23 flag, non-encounter vendor. The pricing flow sends a "
            "Pricing Verification CRM to confirm contracted rates before adjudication."
        ),
        "claim": {
            "claim_id":      "PLAY-PRP10-STD",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-005",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-18",
            "dos_to":        "2026-04-18",
            "billed_amount": "2400.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-A001",
            "member_name":   "Linda Martinez",
            "member_dob":    "1978-06-15",
            "vendor_id":     "VEND-EXT-01",
            "vendor_name":   "Sutter Health Outpatient",
            "provider_id":   "PRV-EXT-01",
            "provider_name": "Dr. Sarah Kim",
            "pos_code":      "22",
            "pos_zip":       "94105",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["PRP10"],
            "pend_codes":    ["PRP10"],
            "line_cpt":      "29881",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "2400.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_clp23",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "CLP23 Pricing Flag — Expedited Pricing Review",
        "expected":    "priced",
        "description": (
            "Claim carries the CLP23 info code, flagging it for the expedited "
            "pricing review sub-flow. The engine branches to the CLP23-specific "
            "pricing path rather than the standard PVC CRM route."
        ),
        "claim": {
            "claim_id":      "PLAY-PRP10-CLP23",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-006",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-25",
            "dos_to":        "2026-04-25",
            "billed_amount": "5600.00",
            "region":        "SCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-A001",
            "member_name":   "Robert Chen",
            "member_dob":    "1965-03-22",
            "vendor_id":     "VEND-EXT-02",
            "vendor_name":   "Cedars-Sinai Outpatient",
            "provider_id":   "PRV-EXT-02",
            "provider_name": "Dr. Michael Torres",
            "pos_code":      "22",
            "pos_zip":       "90048",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["PRP10", "CLP23"],
            "pend_codes":    ["PRP10", "CLP23"],
            "line_cpt":      "43239",
            "line_rev_code": "0730",
            "line_units":    "1",
            "line_charge":   "5600.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_ub04_inpatient",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Subsequent Hospital Care — Medicare FS Pricing",
        "expected":    "priced",
        "description": (
            "Medicare LOB claim for subsequent hospital care (CPT 99233). The Medicare "
            "fee-schedule rate for the locality is on file, so the engine prices the line "
            "at the NCAL allowed amount ($116.75). Member MEM-MCR-001's $226 Part B "
            "deductible exceeds the allowed amount, so member cost share is $0 — the same "
            "below-deductible pattern as the coinsurance-close scenario."
        ),
        "claim": {
            "claim_id":      "PLAY-PRP10-UB04",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-007",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-28",
            "dos_to":        "2026-04-28",
            "billed_amount": "140.00",
            "region":        "NCAL",
            "lob":           "Medicare",
            "member_id":     "MEM-MCR-001",
            "member_name":   "Dorothy Hawkins",
            "member_dob":    "1942-07-04",
            "vendor_id":     "VEND-EXT-03",
            "vendor_name":   "SF General Hospital",
            "provider_id":   "PRV-EXT-03",
            "provider_name": "Dr. James Okafor",
            "pos_code":      "21",
            "pos_zip":       "94110",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-MEDICARE",
            "info_codes":    [],
            "hold_codes":    ["PRP10"],
            "pend_codes":    ["PRP10"],
            "line_cpt":      "99233",
            "line_rev_code": None,
            "line_units":    "1",
            "line_charge":   "140.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_scal_contract_rate_multiplier",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "SCAL Medicare FS — Contract Rate Multiplier (1.08×)",
        "expected":    "priced",
        "description": (
            "SCAL Commercial claim for CPT 33533 priced on the Medicare fee schedule. "
            "The engine looks up the SCAL fee-schedule rate, applies the vendor's "
            "contract_rate_pct of 1.08 (VEND-EXT-04 is contracted at 108% of Medicare FS), "
            "and carries the result through the standard pricing path to adjudication and "
            "member cost share."
        ),
        "claim": {
            "claim_id":      "PLAY-PRP10-HIGHDOLLAR",
            "bill_type":      "UB-04",
            "type_of_bill":   "UB-04",
            "service_type":   "inpatient",
            "claim_number":  "CLM-PLAY-008",
            "claim_form":    "UB-04",
            "dos_from":      "2026-04-30",
            "dos_to":        "2026-05-03",
            "billed_amount": "72000.00",
            "region":        "SCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-A001",
            "member_name":   "Victoria Patel",
            "member_dob":    "1958-09-17",
            "vendor_id":     "VEND-EXT-04",
            "vendor_name":   "Cedars-Sinai Medical Center",
            "provider_id":   "PRV-EXT-04",
            "provider_name": "Dr. Susan Hoffman",
            "pos_code":      "21",
            "pos_zip":       "90048",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["PRP10"],
            "pend_codes":    ["PRP10"],
            "line_cpt":      "33533",
            "line_rev_code": "0480",
            "line_units":    "1",
            "line_charge":   "72000.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },

    # ── DUP01 ──────────────────────────────────────────────────────────────────
    {
        "id":          "dup01_exact_match",
        "dlp_id":      "DIN-01-300-201",
        "dlp_code":    "DUP01",
        "title":       "Exact Duplicate — Claim Denied (DUP01)",
        "expected":    "denied",
        "description": (
            "Tapestry's duplicate detection algorithm matched this claim to a previously "
            "adjudicated claim on all key fields (member, vendor, DOS, CPT, amount). "
            "The DUP-EXACT system flag confirms the match. Per DLP §3, the duplicate is "
            "denied outright with code DUP01. Provider may appeal within 180 days."
        ),
        "claim": {
            "claim_id":      "PLAY-DUP01-EXACT",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-009",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-03-10",
            "dos_to":        "2026-03-10",
            "billed_amount": "450.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-D001",
            "member_name":   "Marcus Johnson",
            "member_dob":    "1975-04-22",
            "vendor_id":     "VEND-001",
            "vendor_name":   "Bay Area Medical Group",
            "provider_id":   "PRV-001",
            "provider_name": "Dr. Anil Khanna",
            "pos_code":      "11",
            "pos_zip":       "94105",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    ["DUP-EXACT"],
            "hold_codes":    ["DUP01"],
            "line_cpt":      "99213",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "450.00",
        },
    },
    {
        "id":          "dup01_split_bill",
        "dlp_id":      "DIN-01-300-201",
        "dlp_code":    "DUP01",
        "title":       "Split Bill — Separate Service Line Approved",
        "expected":    "linked",
        "description": (
            "Same encounter as a prior claim, but this claim covers a distinct, "
            "non-overlapping service line (different CPT code, separate rendering provider). "
            "Per DLP §5, the DUP-SPLIT flag permits split billing. The hold is released "
            "and the claim proceeds to adjudication as a valid second service line."
        ),
        "claim": {
            "claim_id":      "PLAY-DUP01-SPLIT",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-010",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-03-12",
            "dos_to":        "2026-03-12",
            "billed_amount": "280.00",
            "region":        "SCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-D002",
            "member_name":   "Angela Torres",
            "member_dob":    "1988-12-01",
            "vendor_id":     "VEND-002",
            "vendor_name":   "Southern CA Specialists",
            "provider_id":   "PRV-002",
            "provider_name": "Dr. Maria Lopez",
            "pos_code":      "11",
            "pos_zip":       "90210",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    ["DUP-SPLIT"],
            "hold_codes":    ["DUP01"],
            "line_cpt":      "93000",
            "line_rev_code": "0730",
            "line_units":    "1",
            "line_charge":   "280.00",
        },
    },
    {
        "id":          "dup01_corrected_claim",
        "dlp_id":      "DIN-01-300-201",
        "dlp_code":    "DUP01",
        "title":       "Corrected Resubmission — Routed for Re-Adjudication",
        "expected":    "routed",
        "description": (
            "Provider resubmitted this claim with a corrected diagnosis code and revised "
            "CPT, triggering the DUP-COR flag. Per DLP §6, corrected claims cannot be "
            "auto-adjudicated — they route to the Corrected Claims team who will void the "
            "original and re-adjudicate the corrected version within 5 business days."
        ),
        "claim": {
            "claim_id":      "PLAY-DUP01-COR",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-011",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-03-18",
            "dos_to":        "2026-03-18",
            "billed_amount": "1250.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-D003",
            "member_name":   "Samuel Wright",
            "member_dob":    "1962-08-30",
            "vendor_id":     "VEND-EXT-01",
            "vendor_name":   "Sutter Health Outpatient",
            "provider_id":   "PRV-EXT-01",
            "provider_name": "Dr. Sarah Kim",
            "pos_code":      "22",
            "pos_zip":       "94105",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    ["DUP-COR"],
            "hold_codes":    ["DUP01"],
            "line_cpt":      "29827",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "1250.00",
        },
    },

    # ── CLH130 ─────────────────────────────────────────────────────────────────
    {
        "id":          "clh130_cob_verified",
        "dlp_id":      "DIN-01-100-130",
        "dlp_code":    "CLH130",
        "title":       "COB On File — Secondary Adjudication Cleared",
        "expected":    "linked",
        "description": (
            "The member's Coordination of Benefits record is already verified in the Member "
            "Master system — primary payer EOB is on file and Plan is confirmed as the secondary "
            "payer. Per DLP §5, the COB-VFD flag triggers direct secondary adjudication. "
            "The CLH130 hold is released and the residual liability is paid."
        ),
        "claim": {
            "claim_id":      "PLAY-CLH130-VFD",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-012",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-05",
            "dos_to":        "2026-04-05",
            "billed_amount": "620.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-C001",
            "member_name":   "Priya Sharma",
            "member_dob":    "1980-03-14",
            "vendor_id":     "VEND-001",
            "vendor_name":   "Bay Area Medical Group",
            "provider_id":   "PRV-001",
            "provider_name": "Dr. Anil Khanna",
            "pos_code":      "11",
            "pos_zip":       "94105",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    ["COB-VFD"],
            "hold_codes":    ["CLH130"],
            "line_cpt":      "99214",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "620.00",
        },
    },
    {
        "id":          "clh130_medicare_primary",
        "dlp_id":      "DIN-01-100-130",
        "dlp_code":    "CLH130",
        "title":       "Medicare Primary — COB Crossover Routing",
        "expected":    "routed",
        "description": (
            "Medicare is the member's primary payer. The COB-MED flag triggers the Medicare "
            "crossover sub-flow under DLP §6. The claim is routed to the Medicare COB "
            "specialist team to obtain the Medicare Summary Notice, apply CMS-allowed amounts, "
            "and calculate Plan's supplemental payment. Turnaround: 10 business days."
        ),
        "claim": {
            "claim_id":      "PLAY-CLH130-MED",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-013",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-08",
            "dos_to":        "2026-04-08",
            "billed_amount": "1800.00",
            "region":        "SCAL",
            "lob":           "Medicare",
            "member_id":     "MEM-MCR-002",
            "member_name":   "Harold Fischer",
            "member_dob":    "1940-11-22",
            "vendor_id":     "VEND-EXT-02",
            "vendor_name":   "Cedars-Sinai Outpatient",
            "provider_id":   "PRV-EXT-02",
            "provider_name": "Dr. Michael Torres",
            "pos_code":      "22",
            "pos_zip":       "90048",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-MEDICARE",
            "info_codes":    ["COB-MED"],
            "hold_codes":    ["CLH130"],
            "line_cpt":      "99215",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "1800.00",
        },
    },
    {
        "id":          "clh130_no_cob_denied",
        "dlp_id":      "DIN-01-100-130",
        "dlp_code":    "CLH130",
        "title":       "COB Missing — Unresolvable, Claim Denied",
        "expected":    "denied",
        "description": (
            "No COB information exists in the Member Master. The member is flagged as "
            "uncontactable (MEM-NO-COB prefix). Per DLP §8, when COB cannot be obtained "
            "and the member cannot be reached, the claim is denied with code CLH130. The "
            "provider is advised to obtain COB documentation from the member and resubmit."
        ),
        "claim": {
            "claim_id":      "PLAY-CLH130-NOCOB",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":  "CLM-PLAY-014",
            "claim_form":    "CMS-1500",
            "dos_from":      "2026-04-11",
            "dos_to":        "2026-04-11",
            "billed_amount": "940.00",
            "region":        "NCAL",
            "lob":           "Commercial",
            "member_id":     "MEM-NO-COB-001",
            "member_name":   "Elaine Kowalski",
            "member_dob":    "1965-06-07",
            "vendor_id":     "VEND-OON",
            "vendor_name":   "Desert Valley Surgery Center",
            "provider_id":   "PRV-OON-001",
            "provider_name": "Dr. Kevin Park (Non-Contracted)",
            "pos_code":      "24",
            "pos_zip":       "85001",
            "claim_trait":   "CLI19",
            "group_number":  "GRP-COMMERCIAL",
            "info_codes":    [],
            "hold_codes":    ["CLH130"],
            "line_cpt":      "27130",
            "line_rev_code": "0360",
            "line_units":    "1",
            "line_charge":   "940.00",
        },
    },

    # ── PRP10 ──────────────────────────────────────────────────────────────────
    {
        "id":          "prp10_medicare_fs",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Medicare FS — CDID Found, Standard Path",
        "expected":    "priced",
        "description": (
            "NCAL Medicare claim for a knee arthroplasty (CPT 27447) where the "
            "CDID is on file for the vendor and the contract specifies Medicare "
            "fee schedule pricing. The flow locates the CDID, routes to the "
            "Medicare FS branch, skips PSI (vendor not in rate manager), applies "
            "the fee schedule rate, checks for ASC, and closes with cost share."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-MEDFS",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":   "CLM-PRP10-001",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-01",
            "dos_to":         "2026-05-01",
            "billed_amount":  "2200.00",
            "region":         "NCAL",
            "lob":            "Medicare",
            "member_id":      "MEM-PRP10-001",
            "member_name":    "James Wei",
            "member_dob":     "1945-09-12",
            "vendor_id":      "PRP10-VEND-001",
            "vendor_name":    "Bay Area Surgical Associates",
            "provider_id":    "PRV-PRP10-001",
            "provider_name":  "Dr. Sarah Patel",
            "pos_code":       "22",
            "pos_zip":        "94107",
            "claim_trait":    "I",
            "group_number":   "GRP-MEDICARE",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "27447",
            "line_rev_code":  "0360",
            "line_units":     "1",
            "line_charge":    "2200.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_case_rate",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Case Rate — CDID Per-Episode",
        "expected":    "priced",
        "description": (
            "Commercial claim where the CDID specifies a per-episode case rate "
            "of $5,000. The flow routes to the case rate branch, confirms the "
            "rate has not been previously paid in the episode, applies the flat "
            "case rate, and closes."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-CASERATE",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":   "CLM-PRP10-002",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-08",
            "dos_to":         "2026-05-08",
            "billed_amount":  "6800.00",
            "region":         "NCAL",
            "lob":            "Commercial",
            "member_id":      "MEM-PRP10-002",
            "member_name":    "Diana Torres",
            "member_dob":     "1972-03-22",
            "vendor_id":      "PRP10-VEND-002",
            "vendor_name":    "Pacific Medical Group",
            "provider_id":    "PRV-PRP10-002",
            "provider_name":  "Dr. Kevin Lim",
            "pos_code":       "11",
            "pos_zip":        "94109",
            "claim_trait":    "I",
            "group_number":   "GRP-COMMERCIAL",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "99213",
            "line_rev_code":  "0510",
            "line_units":     "1",
            "line_charge":    "6800.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_psi_pricing",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "PSI Pricing — Vendor in Rate Manager",
        "expected":    "priced",
        "description": (
            "Commercial claim where the vendor is registered in the Optum PSI "
            "rate manager. The flow detects the vendor via the PSI check, "
            "retrieves the PSI price ($1,450 for CPT 27447), and uses that as "
            "the allowed amount. SP1 modifier sub-process is skipped (no "
            "modifiers billed)."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-PSI",
            "claim_number":   "CLM-PRP10-003",
            "bill_type":      "831",
            "type_of_bill":   "831",
            "service_type":   "outpatient_surgery",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-12",
            "dos_to":         "2026-05-12",
            "billed_amount":  "2400.00",
            "region":         "NCAL",
            "lob":            "Commercial",
            "member_id":      "MEM-PRP10-003",
            "member_name":    "Robert Nguyen",
            "member_dob":     "1958-11-04",
            "vendor_id":      "PRP10-VEND-003",
            "vendor_name":    "Optum Pricing Network — PSI",
            "provider_id":    "PRV-PRP10-003",
            "provider_name":  "Dr. Priya Singh",
            "pos_code":       "22",
            "pos_zip":        "94110",
            "claim_trait":    "I",
            "group_number":   "GRP-COMMERCIAL",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "27447",
            "line_rev_code":  "0360",
            "line_units":     "1",
            "line_charge":    "2400.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_modifier_reductions",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Modifier Reductions — Mod 51 + Mod 80",
        "expected":    "priced",
        "description": (
            "NCAL Medicare claim with multiple surgery modifiers (51 = multiple "
            "procedures, 80 = assistant surgeon). The flow routes through the "
            "SP1 modifier sub-process, looks up the per-modifier-per-region "
            "reduction rates from mock_modifier_rates (Mod 51 CA: 50%, "
            "Mod 80 CA: 16%), and applies reductions by position."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-MODIFIER",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":   "CLM-PRP10-004",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-15",
            "dos_to":         "2026-05-15",
            "billed_amount":  "3100.00",
            "region":         "NCAL",
            "lob":            "Medicare",
            "member_id":      "MEM-PRP10-001",
            "member_name":    "James Wei",
            "member_dob":     "1945-09-12",
            "vendor_id":      "PRP10-VEND-001",
            "vendor_name":    "Bay Area Surgical Associates",
            "provider_id":    "PRV-PRP10-001",
            "provider_name":  "Dr. Sarah Patel",
            "pos_code":       "22",
            "pos_zip":        "94107",
            "claim_trait":    "I",
            "group_number":   "GRP-MEDICARE",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "27447",
            "line_rev_code":  "0360",
            "line_units":     "1",
            "line_charge":    "3100.00",
            "modifier_codes": ["51", "80"],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_coinsurance_close",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Coinsurance Close — Deductible + MOOP Check",
        "expected":    "priced",
        "description": (
            "Commercial NCAL claim testing the corrected coinsurance formula "
            "(F-61). Member MEM-PRP10-001 has $500 deductible remaining and "
            "20% coinsurance; MOOP not met. The correct formula applies: "
            "cost_share = (allowed - deductible) × coinsurance%. Demonstrates "
            "the fix from the old (Allowed − MOOP) × coinsurance% formula."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-COINS",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":   "CLM-PRP10-005",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-20",
            "dos_to":         "2026-05-20",
            "billed_amount":  "1800.00",
            "region":         "NCAL",
            "lob":            "Commercial",
            "member_id":      "MEM-PRP10-001",
            "member_name":    "James Wei",
            "member_dob":     "1945-09-12",
            "vendor_id":      "PRP10-VEND-001",
            "vendor_name":    "Bay Area Surgical Associates",
            "provider_id":    "PRV-PRP10-001",
            "provider_name":  "Dr. Sarah Patel",
            "pos_code":       "11",
            "pos_zip":        "94107",
            "claim_trait":    "I",
            "group_number":   "GRP-COMMERCIAL",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "99213",
            "line_rev_code":  "0510",
            "line_units":     "1",
            "line_charge":    "1800.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_asc_scal",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "ASC SCAL — 2006 Grouper Path",
        "expected":    "priced",
        "description": (
            "SCAL Commercial outpatient surgery claim where the CDID specifies "
            "Medicare fee schedule pricing with ASC required (asc_required=True). "
            "The flow routes through the ASC sub-process, detects SCAL via the "
            "ca_sub_region mapping (F-68 fix), applies the 2006 SCAL ASC Grouper "
            "rate for CPT 27447 (Grouper 8 = $2,100), then applies the 95% "
            "contract rate, and closes with cost share."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-ASCSCAL",
            "bill_type":      "831",
            "type_of_bill":   "831",
            "service_type":   "outpatient_surgery",
            "claim_number":   "CLM-PRP10-007",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-28",
            "dos_to":         "2026-05-28",
            "billed_amount":  "3800.00",
            "region":         "SCAL",
            "lob":            "Commercial",
            "member_id":      "MEM-PRP10-002",
            "member_name":    "Diana Torres",
            "member_dob":     "1972-03-22",
            "vendor_id":      "PRP10-VEND-007",
            "vendor_name":    "SCAL Ambulatory Surgery Center",
            "provider_id":    "PRV-PRP10-007",
            "provider_name":  "Dr. Elena Vasquez",
            "pos_code":       "24",
            "pos_zip":        "90210",
            "claim_trait":    "I",
            "group_number":   "GRP-COMMERCIAL",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "27447",
            "line_rev_code":  "0360",
            "line_units":     "1",
            "line_charge":    "3800.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_cdid_not_found",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "CDID Not Found — Pending PVC Review",
        "expected":    "routed",
        "description": (
            "Claim for a vendor with no CDID on file (PRP10-VEND-999 — not in "
            "mock_cdid). The flow reaches decision_cdid_available, evaluates "
            "cdid_found=False, and routes to the PVC CRM send path, leaving the "
            "claim pending contract review. This is the run-order-2 fix scenario "
            "that previously terminated incorrectly."
        ),
        "claim": {
            "claim_id":       "PLAY-PRP10-NOCDID",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":   "CLM-PRP10-006",
            "claim_form":     "CMS-1500",
            "dos_from":       "2026-05-22",
            "dos_to":         "2026-05-22",
            "billed_amount":  "950.00",
            "region":         "NCAL",
            "lob":            "Commercial",
            "member_id":      "MEM-PRP10-004",
            "member_name":    "Angela Brooks",
            "member_dob":     "1980-07-14",
            "vendor_id":      "PRP10-VEND-999",
            "vendor_name":    "Unknown Vendor — No CDID",
            "provider_id":    "PRV-PRP10-099",
            "provider_name":  "Dr. Unknown",
            "pos_code":       "11",
            "pos_zip":        "94105",
            "claim_trait":    "I",
            "group_number":   "GRP-COMMERCIAL",
            "info_codes":     [],
            "hold_codes":     ["PRP10"],
            "pend_codes":     ["PRP10"],
            "line_cpt":       "99213",
            "line_rev_code":  "0510",
            "line_units":     "1",
            "line_charge":    "950.00",
            "modifier_codes": [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_ga_anesthesia",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "GA Children's Anesthesia — P4 Physical Status",
        "expected":    "priced",
        "description": (
            "Georgia Children's Healthcare anesthesia claim for a P4 physical status "
            "patient (ASA classification, significant systemic disease). The flow "
            "routes through the timed anesthesia path, detects GA region and the "
            "eligible vendor, and applies the F-56 physical status formula: "
            "base(10) + time(6 units = 90 min ÷ 15) + P4(2 units) = 18 units "
            "× $141.94/unit = $2,554.92. Cost share computed at close."
        ),
        "claim": {
            "claim_id":                "PLAY-PRP10-GAANES",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "anesthesia",
            "claim_number":            "CLM-PRP10-008",
            "claim_form":              "CMS-1500",
            "dos_from":                "2026-06-01",
            "dos_to":                  "2026-06-01",
            "billed_amount":           "3200.00",
            "region":                  "GA",
            "lob":                     "Commercial",
            "member_id":               "MEM-PRP10-001",
            "member_name":             "James Wei",
            "member_dob":              "1945-09-12",
            "vendor_id":               "PRP10-VEND-GA",
            "vendor_name":             "GA Children's Healthcare",
            "provider_id":             "PRV-PRP10-GA",
            "provider_name":           "Dr. James Okafor",
            "pos_code":                "21",
            "pos_zip":                 "30303",
            "claim_trait":             "I",
            "group_number":            "GRP-COMMERCIAL",
            "info_codes":              [],
            "hold_codes":              ["PRP10"],
            "pend_codes":              ["PRP10"],
            "line_cpt":                "00100",
            "line_rev_code":           "0370",
            "line_units":              "1",
            "line_charge":             "3200.00",
            "modifier_codes":          [],
            "is_choice_product":       False,
            "physical_status":         "P4",
            "anesthesia_time_minutes": 90,
        },
    },
    {
        "id":          "prp10_per_diem_snf",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Per Diem SNF — MAS 5-Day Stay",
        "expected":    "priced",
        "description": (
            "MAS Skilled Nursing Facility claim where the CDID specifies per diem "
            "pricing. The flow routes to the per diem branch (F-34), looks up the "
            "Rev 190 rate from the CDID ($950/day), multiplies by LOS (5 days) "
            "= $4,750 allowed amount, then closes with member cost share. "
            "Therapy inclusions (PT/OT/SLP) are within the 10-session cap."
        ),
        "claim": {
            "claim_id":        "PLAY-PRP10-PERDIEM",
            "bill_type":      "UB-04",
            "type_of_bill":   "UB-04",
            "service_type":   "snf",
            "claim_number":    "CLM-PRP10-009",
            "claim_form":      "UB-04",
            "dos_from":        "2026-06-05",
            "dos_to":          "2026-06-09",
            "billed_amount":   "5500.00",
            "region":          "MAS",
            "lob":             "Commercial",
            "member_id":       "MEM-PRP10-001",
            "member_name":     "James Wei",
            "member_dob":      "1945-09-12",
            "vendor_id":       "PRP10-VEND-006",
            "vendor_name":     "MAS SNF Partners",
            "provider_id":     "PRV-PRP10-006",
            "provider_name":   "MAS SNF Facility",
            "pos_code":        "31",
            "pos_zip":         "20001",
            "claim_trait":     "I",
            "group_number":    "GRP-COMMERCIAL",
            "info_codes":      [],
            "hold_codes":      ["PRP10"],
            "pend_codes":      ["PRP10"],
            "line_cpt":        "99307",
            "line_rev_code":   "190",
            "line_units":      "5",
            "line_charge":     "5500.00",
            "modifier_codes":  [],
            "is_choice_product": False,
            "length_of_stay":  5,
        },
    },
    {
        "id":          "prp10_prior_auth_dme_003",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Prior-Auth DME Rental — Priced Per Auth (Claim003)",
        "expected":    "priced",
        "description": (
            "CO Medicare DME claim (CPT E0849, cervical traction equipment) from a "
            "prior-auth-required vendor. An active prior authorization is on file for "
            "the member/vendor/CPT, so the engine prices the line at the authorized "
            "amount ($70). DMEPOS modifiers RR/KJ are informational and are not in the "
            "reduction table, so the modifier reduction sub-process is skipped."
        ),
        "claim": {
            "claim_id":           "CLM-PRP10-010",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":       "Claim003",
            "member_id":          "MEM-003",
            "vendor_id":          "provID003",
            "vendor_name":        "Test Hospital 3",
            "provider_id":        "PRV-003",
            "provider_name":      "Test Provider 3",
            "vendor_specialty":   "z DME, Prosthetic, Orthotic Supplies",
            "lob":                "Medicare",
            "region":             "CO",
            "claim_form":         "CMS-1500",
            "type_of_bill":       None,
            "billed_amount":      100.0,
            "dos_from":           "2026-05-30",
            "dos_to":             "2026-05-30",
            "received_date":      "2026-06-07",
            "length_of_stay":     1,
            "line_cpt":           "E0849",
            "line_units":         1,
            "line_charge":        120.0,
            "line_rev_code":      None,
            "pos_code":           "12",
            "modifier_codes":     ["RR", "KJ"],
            "pend_codes":         ["PRP10"],
            "hold_codes":         ["PRP10"],
            "prior_auth_id":      "1449489339",
            "diagnosis_codes":    ["M54.2"],
            "drg_code":           None,
            "contracted_status":  "Contracted",
            "network_status":     "Preferred Affiliates -L20",
            "is_line_level_hold": True,
        },
    },
    {
        "id":          "prp10_prior_auth_dme_004",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Prior-Auth DME Rental — Priced Per Auth (Claim004)",
        "expected":    "priced",
        "description": (
            "CO Medicare DME claim (CPT E0849, cervical traction equipment) from a "
            "prior-auth-required vendor. An active prior authorization is on file for "
            "the member/vendor/CPT, so the engine prices the line at the authorized "
            "amount ($70). DMEPOS modifiers RR/KI are informational and are not in the "
            "reduction table, so the modifier reduction sub-process is skipped."
        ),
        "claim": {
            "claim_id":           "CLM-PRP10-011",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":       "Claim004",
            "member_id":          "MEM-004",
            "vendor_id":          "provID004",
            "vendor_name":        "Test Hospital 4",
            "provider_id":        "PRV-004",
            "provider_name":      "Test Provider 4",
            "vendor_specialty":   "z DME, Prosthetic, Orthotic Supplies",
            "lob":                "Medicare",
            "region":             "CO",
            "claim_form":         "CMS-1500",
            "type_of_bill":       None,
            "billed_amount":      120.0,
            "dos_from":           "2026-05-30",
            "dos_to":             "2026-05-30",
            "received_date":      "2026-06-07",
            "length_of_stay":     1,
            "line_cpt":           "E0849",
            "line_units":         1,
            "line_charge":        120.0,
            "line_rev_code":      None,
            "pos_code":           "12",
            "modifier_codes":     ["RR", "KI"],
            "pend_codes":         ["PRP10"],
            "hold_codes":         ["PRP10"],
            "prior_auth_id":      "1449727400",
            "diagnosis_codes":    ["M54.2"],
            "drg_code":           None,
            "contracted_status":  "Contracted",
            "network_status":     "Preferred Affiliates -L20",
            "is_line_level_hold": True,
        },
    },
    {
        "id":          "prp10_service_not_covered",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Service Line Not Covered, No Default Language — Non-Contracted Routing",
        "expected":    "routed",
        "description": (
            "Commercial claim for CPT 72148 (lumbar MRI) from a vendor (PRP10-VEND-003) whose "
            "CDID service-coverage spec only covers CPT 10000–69999 AND carries no default "
            "language (has_default_language=false). The CDID is found, the line falls outside "
            "the covered range, and there is no default language — so per DLP page 2, Step 2 "
            "(\"If the claim has services not included in the CDID and there is no default "
            "language, follow the non-contracted process for your market to price these "
            "lines\") the engine routes to the non-contracted process. Executed path includes "
            "decision_service_in_cdid (No) → decision_cdid_has_default_language (No) → "
            "action_route_non_contracted_service."
        ),
        "claim": {
            "claim_id":          "PLAY-PRP10-NOCOV",
            "bill_type":      "CMS-1500",
            "type_of_bill":   "CMS-1500",
            "service_type":   "professional",
            "claim_number":      "CLM-PLAY-015",
            "claim_form":        "CMS-1500",
            "dos_from":          "2026-05-25",
            "dos_to":            "2026-05-25",
            "billed_amount":     "1200.00",
            "region":            "NCAL",
            "lob":               "Commercial",
            "member_id":         "MEM-PRP10-003",
            "member_name":       "Robert Nguyen",
            "member_dob":        "1958-11-04",
            "vendor_id":         "PRP10-VEND-003",
            "vendor_name":       "Optum Pricing Network — PSI",
            "provider_id":       "PRV-PRP10-003",
            "provider_name":     "Dr. Priya Singh",
            "pos_code":          "21",
            "pos_zip":           "94110",
            "claim_trait":       "I",
            "group_number":      "GRP-COMMERCIAL",
            "info_codes":        [],
            "hold_codes":        ["PRP10"],
            "pend_codes":        ["PRP10"],
            "line_cpt":          "72148",
            "line_rev_code":     None,
            "line_units":        "1",
            "line_charge":       "1200.00",
            "modifier_codes":    [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_service_not_covered_with_default_language",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "Service Not in CDID but Default Language Present — Priced via CDID Default Path",
        "expected":    "priced",
        "description": (
            "Commercial NCAL claim for CPT 99213 from a vendor (PRP10-VEND-DEFLANG) whose CDID "
            "service-coverage spec only covers CPT 10000-69999 (so 99213 is NOT in the CDID), "
            "BUT the CDID carries default pricing language (has_default_language=true). Per DLP "
            "page 2, Step 2 — \"If the claim has services not included in the CDID and there is "
            "no default language, follow the non-contracted process\" — because default language "
            "DOES exist, the line is NOT routed to non-contracted; it continues through the "
            "CDID/default manual pricing path (Medicare FS, $95.40 NCAL) to a priced disposition. "
            "Regression guard for chg-006: executed path includes decision_cdid_has_default_language "
            "(Yes) and must NOT include action_route_non_contracted_service."
        ),
        "claim": {
            "claim_id":          "PLAY-PRP10-DEFLANG",
            "bill_type":         "CMS-1500",
            "type_of_bill":      "CMS-1500",
            "service_type":      "professional",
            "claim_number":      "CLM-PLAY-018",
            "claim_form":        "CMS-1500",
            "dos_from":          "2026-05-26",
            "dos_to":            "2026-05-26",
            "billed_amount":     "300.00",
            "region":            "NCAL",
            "lob":               "Commercial",
            "member_id":         "MEM-PRP10-001",
            "member_name":       "James Wei",
            "member_dob":        "1945-09-12",
            "vendor_id":         "PRP10-VEND-DEFLANG",
            "vendor_name":       "Contracted Group w/ Default Language",
            "provider_id":       "PRV-PRP10-DEFLANG",
            "provider_name":     "Dr. Default Language",
            "pos_code":          "11",
            "pos_zip":           "94107",
            "claim_trait":       "I",
            "group_number":      "GRP-COMMERCIAL",
            "info_codes":        [],
            "hold_codes":        ["PRP10"],
            "pend_codes":        ["PRP10"],
            "line_cpt":          "99213",
            "line_rev_code":     "0510",
            "line_units":        "1",
            "line_charge":       "300.00",
            "modifier_codes":    [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_mas_hh_ced11",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "MAS Home Health TOB 34x — No Price, No Default → CED11 Deny",
        "expected":    "denied",
        "description": (
            "Mid-Atlantic Home Health Medicare claim billed on TOB 342. The CDID is found, "
            "but the Medicare fee schedule returns no rate for the home-health code and the "
            "contract specifies no default. Per DLP lines 141–143, the service is denied "
            "with [CED11]."
        ),
        "claim": {
            "claim_id":          "PLAY-PRP10-MASHH-CED11",
            "claim_number":      "CLM-PLAY-016",
            "bill_type":         "342",
            "type_of_bill":      "342",
            "service_type":      "home_health",
            "claim_form":        "UB-04",
            "dos_from":          "2026-05-10",
            "dos_to":            "2026-05-10",
            "billed_amount":     "300.00",
            "region":            "MAS",
            "lob":               "Medicare",
            "member_id":         "MEM-PRP10-006",
            "member_name":       "Harold Mason",
            "member_dob":        "1948-02-19",
            "vendor_id":         "PRP10-VEND-MASHH-A",
            "vendor_name":       "MAS Home Health Partners A",
            "provider_id":       "PRV-PRP10-MASHH-A",
            "provider_name":     "MAS HH Agency A",
            "pos_code":          "12",
            "pos_zip":           "20001",
            "claim_trait":       "I",
            "group_number":      "GRP-MEDICARE",
            "info_codes":        [],
            "hold_codes":        ["PRP10"],
            "pend_codes":        ["PRP10"],
            "line_cpt":          "G0299",
            "line_rev_code":     "0571",
            "line_units":        "1",
            "line_charge":       "300.00",
            "modifier_codes":    [],
            "is_choice_product": False,
        },
    },
    {
        "id":          "prp10_mas_hh_default",
        "dlp_id":      "DIN-01-400-109",
        "dlp_code":    "PRP10",
        "title":       "MAS Home Health TOB 34x — No Price, Contract Default Applied",
        "expected":    "priced",
        "description": (
            "Mid-Atlantic Home Health Medicare claim billed on TOB 342. The Medicare fee "
            "schedule returns no rate, but the CDID specifies a contract default rate, so "
            "the engine prices the line at the $135 default per DLP lines 141–143."
        ),
        "claim": {
            "claim_id":          "PLAY-PRP10-MASHH-DEFAULT",
            "claim_number":      "CLM-PLAY-017",
            "bill_type":         "342",
            "type_of_bill":      "342",
            "service_type":      "home_health",
            "claim_form":        "UB-04",
            "dos_from":          "2026-05-10",
            "dos_to":            "2026-05-10",
            "billed_amount":     "300.00",
            "region":            "MAS",
            "lob":               "Medicare",
            "member_id":         "MEM-PRP10-006",
            "member_name":       "Harold Mason",
            "member_dob":        "1948-02-19",
            "vendor_id":         "PRP10-VEND-MASHH-B",
            "vendor_name":       "MAS Home Health Partners B",
            "provider_id":       "PRV-PRP10-MASHH-B",
            "provider_name":     "MAS HH Agency B",
            "pos_code":          "12",
            "pos_zip":           "20001",
            "claim_trait":       "I",
            "group_number":      "GRP-MEDICARE",
            "info_codes":        [],
            "hold_codes":        ["PRP10"],
            "pend_codes":        ["PRP10"],
            "line_cpt":          "G0299",
            "line_rev_code":     "0571",
            "line_units":        "1",
            "line_charge":       "300.00",
            "modifier_codes":    [],
            "is_choice_product": False,
        },
    },
]


# ── DataFile1 — real multi-line PRP10 claims (service-line resolution) ──────────
# These mirror the PM's DataFile1.xlsx. PRP10 sits on a specific service line
# (CHL_IsLine=1) for most, and at header level (CHL_IsLine=0) for Claim012/013. The
# engine resolves the held line; sibling lines + other pend codes continue per their
# own DLPs. Pricing is plausible/routing-correct mock data (not real CMS rates).
# Member demographics + group/trait mapped 1:1 from DataFile1 (MemberDemographic tab +
# ClaimHeaderTable) for the MBR* members (Claim001..025). Each member appears on exactly one
# DataFile1 claim, so member_id is a unique key for the per-claim group/trait too. These populate
# the PoC's Member/Provider review tabs and satisfy the validation agent's required-field gate.
#
# EXCEPTION — KP56789MAS is the LIVE MAS7012 claim (208977012). It is NOT in DataFile1.xlsx; its
# values are transcribed 1:1 from "Claims with PRP10 Hold Code - 2026JUNE23.xlsx" (Header tab:
# Member Name/Mbr DOB/Gender/Member City,State/Member Zip/Patient Relationship;
# CH_Employer_Group_Name; CH_In_Out_of_Network). Verified against that file 2026-07-10.
_DEMO = {
    # Source: "Claims with PRP10 Hold Code - 2026JUNE23.xlsx" (Header tab, claim 208977012). Real live-claim data.
    "KP56789MAS": dict(name="Read, Shane", dob="1971-03-29", gender="M", addr="2717 Aurora Drive", city="Arlington", state="VA", zip="22201", rel="Self", lang="", group="MAS43000-1101-Plan MD Platinum 0 Ded/Vision", trait="KPNET"),
    "MBR104011": dict(name="Robert Williams",  dob="1980-12-20", gender="M", city="City_3",  state="CO", zip="90626", rel="Dependent",        lang="English",  group="EmpGrpId_003", trait="Preferred Affiliates -L20"),
    "MBR105348": dict(name="Patricia Brown",   dob="1981-06-17", gender="F", city="City_4",  state="CO", zip="90939", rel="Domestic Partner",  lang="English",  group="EmpGrpId_004", trait="Preferred Affiliates -L20"),
    "MBR106685": dict(name="John Jones",       dob="1981-12-13", gender="M", city="City_5",  state="CO", zip="91252", rel="Self",             lang="Korean",   group="EmpGrpId_005", trait="Preferred Affiliates -L20"),
    "MBR108022": dict(name="Jennifer Garcia",  dob="1982-06-10", gender="F", city="City_6",  state="GA", zip="91565", rel="Spouse",           lang="English",  group="EmpGrpId_006", trait="CORE NONCAPITATED"),
    "MBR109359": dict(name="Michael Miller",   dob="1982-12-06", gender="M", city="City_7",  state="GA", zip="91878", rel="Dependent",        lang="Spanish",  group="EmpGrpId_007", trait="Out of Network"),
    "MBR110696": dict(name="Linda Davis",      dob="1983-06-03", gender="F", city="City_8",  state="GA", zip="92191", rel="Domestic Partner",  lang="English",  group="EmpGrpId_008", trait="Out of Network"),
    "MBR112033": dict(name="William Martinez", dob="1983-11-29", gender="M", city="City_9",  state="GA", zip="92504", rel="Self",             lang="Tagalog",  group="EmpGrpId_009", trait="Out of Network"),
    "MBR113370": dict(name="Barbara Wilson",   dob="1984-05-26", gender="F", city="City_10", state="GA", zip="92817", rel="Spouse",           lang="English",  group="EmpGrpId_010", trait="Out of Network"),
    "MBR116044": dict(name="Susan Taylor",     dob="1985-05-19", gender="F", city="City_12", state="HI", zip="93443", rel="Domestic Partner",  lang="Japanese", group="EmpGrpId_012", trait="Level 1"),
    "MBR117381": dict(name="Richard Thomas",   dob="1985-11-14", gender="M", city="City_13", state="HI", zip="93756", rel="Self",             lang="English",  group="EmpGrpId_013", trait="Out of Network"),
    "MBR121392": dict(name="Sarah Martin",     dob="1987-05-05", gender="F", city="City_16", state="MD", zip="94695", rel="Domestic Partner",  lang="English",  group="EmpGrpId_016", trait="CORE"),
    "MBR124066": dict(name="Karen Thompson",   dob="1988-04-27", gender="F", city="City_18", state="MD", zip="95321", rel="Spouse",           lang="English",  group="EmpGrpId_018", trait="KPNET"),
    "MBR125403": dict(name="Charles White",    dob="1988-10-23", gender="M", city="City_19", state="MD", zip="95634", rel="Dependent",        lang="English",  group="EmpGrpId_019", trait="KPNET"),
    "MBR126740": dict(name="Lisa Lopez",       dob="1989-04-20", gender="F", city="City_20", state="MD", zip="95947", rel="Domestic Partner",  lang="English",  group="EmpGrpId_020", trait="NONCON-L50"),
    "MBR128077": dict(name="Christopher Lee",  dob="1989-10-16", gender="M", city="City_21", state="OR", zip="96260", rel="Self",             lang="English",  group="EmpGrpId_021", trait="Level 30"),
}


# Per-claim test annotations (expected disposition + UI title/description). All clinical
# data (lines, CPTs, modifiers, pend codes, contracted status, DOS, region, LOB) is loaded
# faithfully from datafile1_claims.json (generated once from DataFile1.xlsx) — NOT hand-typed.
_DF_ANNOT = {
    "Claim003": ("priced", "DataFile1 Claim003 — DME E0849, line-level PRP10 (CO Medicare, priced per auth)",
                 "Line-level PRP10 on the DME rental line (E0849, RR/KJ); priced at the prior-auth amount."),
    "Claim004": ("priced", "DataFile1 Claim004 — DME E0849, line-level PRP10 (CO Medicare)",
                 "Line-level PRP10 on the DME line (E0849, RR/KI); priced per auth."),
    "Claim005": ("priced", "DataFile1 Claim005 — DME E0849, line-level PRP10 (CO Medicare)",
                 "Line-level PRP10 on the DME line (E0849, RR/KI); priced per auth."),
    "Claim006": ("priced", "DataFile1 Claim006 — surgical 20220, line-level PRP10 (GA Commercial, 2 lines)",
                 "PRP10 on line 2 (20220, LT/51); priced via Medicare FS. Line 1 (20983) + co-pends CEI07/CEI04 continue per their DLPs."),
    "Claim007": ("priced", "DataFile1 Claim007 — surgical 15734, line-level PRP10 (GA Commercial, 4 lines)",
                 "PRP10 on line 2 of 4 (15734, XS/51); priced via Medicare FS. Sibling 15734 lines + PRI03/CEI04/CEI07 continue per their DLPs."),
    "Claim008": ("priced", "DataFile1 Claim008 — laparoscopy 49321, line-level PRP10 (GA Commercial, 2 lines)",
                 "PRP10 on line 2 (49321, 51); priced via Medicare FS. Line 1 (49186) + PRI03/CEI04/CEI07 continue per their DLPs."),
    "Claim009": ("priced", "DataFile1 Claim009 — aspiration 20611, line-level PRP10 (GA Commercial, 6 lines)",
                 "PRP10 on line 2 of 6 (20611, RT); priced via Medicare FS. Other 5 lines + PRI03/CEI07/CEI04 continue per their DLPs."),
    "Claim010": ("priced", "DataFile1 Claim010 — biopsy 38525, line-level PRP10 (GA Commercial, 2 lines)",
                 "PRP10 on line 2 (38525, LT/51); priced via Medicare FS. Line 1 (19303) + PRI03/CEI04/CEI07 continue per their DLPs."),
    "Claim012": ("priced", "DataFile1 Claim012 — lab panel, HEADER-level PRP10 (HI Medicaid, 20 lines)",
                 "Header-level PRP10 hold (CHL_IsLine=0) — processed at claim level; QUEST claim priced via the QI-memo triage fee (POS 23 ER), then COB nets Plan payable to $0. Co-pends CI215/CED62/CBI06/CH126/CLI06/CLI08 (+line PRI04/PRD03/CBI01) continue per their DLPs."),
    "Claim013": ("routed", "DataFile1 Claim013 — L3660, HEADER-level PRP10, NON-CONTRACTED (HI Medicaid)",
                 "Header-level PRP10 on a non-contracted provider (no CDID) → routes to the HI non-contracted market process. Co-pends PRI03/CI211/CLI05/CLI08 (+line PRD06) continue per their DLPs."),
    "Claim016": ("priced", "DataFile1 Claim016 — injection 96372, line-level PRP10 (MAS Commercial, 35 lines)",
                 "PRP10 on line 2 of 35 (96372, XS); priced via Medicare FS. Other 34 lines + CI206/CEI04/INWCG/PRD03 continue per their DLPs."),
    "Claim018": ("priced", "DataFile1 Claim018 — ABA 97155, line-level PRP10 (MAS Medicaid, 2 lines)",
                 "PRP10 on line 2 (97155, HO). The provID018 CDID prices 'Pay Per Medicare Fee Schedule'; CPT 97155 "
                 "(ABA, per-15-min) is on the Medicare PFS at $25.90/unit for MAS (GPCI-adjusted), billed 8 units → "
                 "allowed $207.20. Modifier HO (masters-level clinician) is informational — no reduction. Because HO is "
                 "a standard modifier (not L1A-L3A), this is the DLP's auto-priceable ABA case, not the CLH52/UM "
                 "non-standard-modifier scenario. Line 1 (97153) + CI601/CEI04 continue per their DLPs."),
    "Claim019": ("priced", "DataFile1 Claim019 — ABA 97153, line-level PRP10 (MAS Medicaid, 2 lines)",
                 "PRP10 on line 2 (97153). The provID019 CDID prices 'Pay Per Medicare Fee Schedule'; CPT 97153 (ABA, "
                 "per-15-min) is on the Medicare PFS at $16.30/unit for MAS, billed 12 units → allowed $195.60. No "
                 "modifier on the held line; standard-modifier ABA auto-prices per the DLP (not the CLH52/UM path). "
                 "Line 1 (97151, HO) + CI601/CEI04 continue per their DLPs."),
    "Claim020": ("routed", "DataFile1 Claim020 — critical care 99291, line-level PRP10, NON-CONTRACTED (MAS Medicare)",
                 "Line-level PRP10 on a non-contracted provider (no CDID) → routes to the non-contracted market process. Header co-pends CFH02/CLP24/PRH02 continue per their DLPs."),
    "Claim021": ("routed", "DataFile1 Claim021 — contrast Q9967, line-level PRP10, NON-CONTRACTED (NW Commercial, 11 lines)",
                 "PRP10 on line 2 of 11 (Q9967); non-contracted (no CDID) → routed. Other 10 lines + CI428/CI216/CEI20/CEI21/CEI04 continue per their DLPs."),
    "208977012": ("priced", "MAS7012 — DME, line-level PRP10 on A6593 (MAS Commercial), priced via CDID 65% default",
                  "PRP10 pends lines 3 & 4 (A6593 RT/LT). Per the Comfort Care CDID payment hierarchy: A6583 (lines 1-2) is on "
                  "the CMS DME fee schedule → auto-priced $320.26 (not held); A6593 is NOT on the DME/CMS fee schedules → falls "
                  "to the CDID default = 65% of billed = 0.65 × $56.72 = $36.87/line. HMO Platinum benefit (0 deductible / no "
                  "coinsurance / no copay) → member responsibility $0. The ONLY live-CDID claim. "
                  "[Data corrected 2026-07-13 from the updated PRP10-HoldCode file; live pricing walk rework pending.]"),
    "208977012D": ("priced", "DUPLICATE of MAS7012 — DME A6583, line-level PRP10 (MAS Commercial), priced via CMS DME Fee Schedule",
                  "Duplicate copy of MAS7012 (208977012) for side-by-side/demo. Identical live-CDID + live-fee-schedule path: "
                  "PRP10 on line 1 (A6583, RT); Comfort Care CDID found by provider TIN/NPI; A6583 → catch-all DME rule → "
                  "CMS DME Fee Schedule; $160.13/unit × 2 = $320.26."),
}

# Faithful per-claim clinical data extracted once from DataFile1.xlsx.
_DF_SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "datafile1_claims.json")
with open(_DF_SOURCE, encoding="utf-8") as _f:
    _DF_CLAIMS = json.load(_f)


def _build_df(num: str, src: Dict) -> Dict:
    """Build a faithful PRP10 scenario from one DataFile1 claim record + demographics + annotation."""
    expected, title, desc = _DF_ANNOT[num]
    d = _DEMO.get(src["member_id"], {})
    lines = [{"line_number": ln["line_number"], "cpt": ln["cpt"],
              "modifiers": list(ln.get("modifiers") or []), "billed": ln.get("billed"),
              "pos": ln.get("pos"), "units": ln.get("units", 1), "rev_code": ln.get("rev_code")}
             for ln in src["lines"]]
    pend_lines = [{"hold_code": p["hold_code"], "is_line": p["is_line"],
                   "line_number": p["line_number"], "info_indicator": p.get("info_indicator")}
                  for p in src["pend_lines"]]
    claim = {
        "claim_id": f"DF-{num}", "claim_number": num, "claim_form": "CMS-1500",
        "new_claim_id": src.get("new_claim_id"),
        "lob": src["lob"], "region": src["region"], "member_id": src["member_id"],
        "vendor_id": src["vendor_id"], "provider_id": src["provider_id"],
        "provider_name": src["provider_name"], "vendor_name": src["provider_name"],
        "dos_from": src["dos_from"], "dos_to": src["dos_to"],
        "billed_amount": str(src["billed_amount"]),
        "pos_code": src["pos_code"],
        # All real pend codes (incl. co-pends) so the flow's co-pend gates see them and the
        # "continue other codes" depiction (other_pend_codes) reflects the true co-pend set.
        "hold_codes": list(src["pend_codes"]), "pend_codes": list(src["pend_codes"]),
        "is_choice_product": False, "num_lines": src["num_lines"],
        "contracted": src["contracted"],
        "prp10_is_header": src["is_header"], "prp10_line_number": src["prp10_line_number"],
        "lines": lines, "pend_lines": pend_lines,
        # Member demographics (DataFile1 MemberDemographic) — render the Member tab fully.
        "member_name": d.get("name"), "member_dob": d.get("dob"),
        "group_number": d.get("group"), "claim_trait": d.get("trait"),
        "pos_zip": d.get("zip"), "member_zip": d.get("zip"), "member_address": d.get("addr"),
        "demographics": {
            "gender": d.get("gender"), "city": d.get("city"), "state": d.get("state"),
            "zip": d.get("zip"), "address_line1": d.get("addr"),
            "subscriber_relationship": d.get("rel"),
            "language_preference": d.get("lang"),
        },
    }
    if src.get("vendor_specialty"):
        claim["vendor_specialty"] = src["vendor_specialty"]
    for _k in ("provider_tin", "provider_npi", "place_of_service"):   # the LIVE CDID find (MAS7012) needs these
        if src.get(_k):
            claim[_k] = src[_k]
    return {"id": f"df_{num.lower()}", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10",
            "title": title, "expected": expected, "description": desc, "claim": claim}


SCENARIOS += [_build_df(num, _DF_CLAIMS[num]) for num in _DF_ANNOT]

# ── Archive: synthetic PRP10 scenarios are RETAINED but INACTIVE ───────────────
# Only the DataFile1 claims (df_claim003..021) are the active PRP10 test set. The earlier
# synthetic PRP10 fixtures are moved to ARCHIVED_SCENARIOS so the testing harness / playground
# do not exercise them in any angle unless explicitly re-included. (Other DLPs — AUH12, DUP01,
# CLH130 — are unaffected.)
ARCHIVED_SCENARIOS: List[Dict] = [
    s for s in SCENARIOS if s.get("dlp_code") == "PRP10"
    and not str(s["id"]).startswith("df_claim") and s["id"] not in ("df_208977012", "df_208977012d")
]
_archived_ids = {s["id"] for s in ARCHIVED_SCENARIOS}
SCENARIOS = [s for s in SCENARIOS if s["id"] not in _archived_ids]

# ── Synthetic GA case-rate scenario — exercises the Georgia medication carve-out (DLP 174-182).
# Defined HERE (not in datafile1_claims.json, which mirrors the real DataFile1.xlsx). Appended
# after the archive filter so it stays in the active set. claim_id has no "DF-" prefix so the
# engine resolves it from the injected demo-claim, not the datafile. ──
_C100_DEMO = _DEMO.get("MBR108022", {})
SCENARIOS.append({
    "id": "claim100", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "Claim100 — GA case-rate surgery with drug lines (Georgia medication 70% carve-out)",
    "description": "Synthetic GA Commercial case-rate claim (knee 27447). Per DLP 174-182 the "
                   "expensive drug J9035 ($2,000, $2,000/unit) is paid separately at 70% ($1,400) "
                   "while the cheap drug J1100 ($800) stays bundled — allowed = $1,500 case rate + "
                   "$1,400 = $2,900.",
    "claim": {
        "claim_id": "Claim100", "claim_number": "Claim100", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "GA", "member_id": "MBR108022",
        "vendor_id": "provID100", "provider_id": "provID100",
        "provider_name": "GA Surgical & Infusion Center 100",
        "vendor_name": "GA Surgical & Infusion Center 100",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "5800", "pos_code": "21",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 3, "contracted": True,
        "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "27447", "modifiers": [], "billed": 3000, "pos": "21", "units": 1, "rev_code": None},
            {"line_number": 2, "cpt": "J9035", "modifiers": [], "billed": 2000, "pos": "21", "units": 1, "rev_code": None},
            {"line_number": 3, "cpt": "J1100", "modifiers": [], "billed": 800,  "pos": "21", "units": 8, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
        "member_name": _C100_DEMO.get("name"), "member_dob": _C100_DEMO.get("dob"),
        "group_number": _C100_DEMO.get("group"), "claim_trait": _C100_DEMO.get("trait"),
        "pos_zip": _C100_DEMO.get("zip"),
        "demographics": {
            "gender": _C100_DEMO.get("gender"), "city": _C100_DEMO.get("city"),
            "state": _C100_DEMO.get("state"), "zip": _C100_DEMO.get("zip"),
            "subscriber_relationship": _C100_DEMO.get("rel"),
            "language_preference": _C100_DEMO.get("lang"),
        },
    },
})

# ── Synthetic region-scenario demos (DLP gap-fill) — defined HERE, never in datafile1_claims.json.
# Appended after the archive filter so they stay active. Each reaches the region manual-pricing tree
# via a CDID with no standard contract pricing method, and is gated tightly by the scenario classifier.
SCENARIOS.append({
    "id": "co_snf_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "CO SNF — billed minus $150 (Colorado SNF manual pricing)",
    "description": "Synthetic Colorado contracted-SNF claim (Rev 191) with an authorized invoice. Per "
                   "DLP 1341-1352 the allowed amount = billed charges minus $150: $1,000 - $150 = $850.",
    "claim": {
        "claim_id": "CO-SNF-DEMO", "claim_number": "CO-SNF-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "CO", "member_id": "MBR108022",
        "vendor_id": "provID900", "provider_id": "provID900",
        "provider_name": "Colorado Skilled Nursing 900", "vendor_name": "Colorado Skilled Nursing 900",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "1000", "pos_code": "31", "service_type": "snf",
        "invoice_present": True, "service_authorized": True,
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 1000, "pos": "31", "units": 21, "rev_code": "191"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "mas_snf_beh10_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "MAS Choice SNF per-diem — resolves [BEH10] (SNF/ICF Medicare Part B)",
    "description": "Synthetic Mid-Atlantic States Choice SNF per-diem claim (Rev 191, 4 bed days) on the "
                   "MAS SNF Partners CDID. Priced via the MAS SNF per-diem rate ($1,050/day). Per PRP10 DLP "
                   "step 11 (p.16), this SNF claim resolves [BEH10] — 'Processing SNF/ICF Claims with "
                   "Medicare Part B Services' — the ONLY scenario for which the SNF-scoped BEH10 gate fires.",
    "claim": {
        "claim_id": "MAS-SNF-DEMO", "claim_number": "MAS-SNF-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "vendor_id": "PRP10-VEND-006", "provider_id": "PRP10-VEND-006",
        "provider_name": "MAS SNF Partners", "vendor_name": "MAS SNF Partners",
        "dos_from": "2026-05-01", "dos_to": "2026-05-04",
        "billed_amount": "4200", "pos_code": "31", "service_type": "snf",
        "mas_scenario_code": "mas_4_snf",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 4200, "pos": "31", "units": 4, "rev_code": "191"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "co_columbine_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "CO Columbine Chiropractic — DHMO visit 1-4 ($45)",
    "description": "Synthetic Colorado Columbine Chiropractic DHMO claim (CPT 98941, visit 2). Per DLP "
                   "1433-1469, visits 1-4 are allowed $45.00 each.",
    "claim": {
        "claim_id": "CO-COLUMBINE-DEMO", "claim_number": "CO-COLUMBINE-DEMO", "claim_form": "CMS-1500",
        "lob": "DHMO", "region": "CO", "member_id": "MBR108022",
        "vendor_id": "provID901", "provider_id": "provID901",
        "provider_name": "Columbine Chiropractic 901", "vendor_name": "Columbine Chiropractic 901",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "75", "pos_code": "11", "place_of_service": "11", "visit_count": 2,
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "98941", "modifiers": [], "billed": 75, "pos": "11", "units": 1, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "nw_xray_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "NW portable X-ray — R0075 UP, Oregon ($55.72)",
    "description": "Synthetic Northwest portable X-ray claim (R0075, modifier UP = 3 patients, Oregon). "
                   "Per DLP 525-544 the 2021 OR rate is $55.72; $0 patient liability.",
    "claim": {
        "claim_id": "NW-XRAY-DEMO", "claim_number": "NW-XRAY-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "NW", "state": "OR", "member_id": "MBR108022",
        "vendor_id": "provID910", "provider_id": "provID910",
        "provider_name": "Northwest Portable Imaging 910", "vendor_name": "Northwest Portable Imaging 910",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "120", "pos_code": "12",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "R0075", "modifiers": ["UP"], "billed": 120, "pos": "12", "units": 1, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "nw_rev253_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "NW Rev 253 outpatient — allowed = billed",
    "description": "Synthetic Northwest outpatient claim with Revenue code 253. Per DLP 494-508 the "
                   "allowed amount is overridden to equal the billed charges ($500).",
    "claim": {
        "claim_id": "NW-RC253-DEMO", "claim_number": "NW-RC253-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "NW", "member_id": "MBR108022", "is_outpatient": True,
        "vendor_id": "provID911", "provider_id": "provID911",
        "provider_name": "Northwest Outpatient 911", "vendor_name": "Northwest Outpatient 911",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "500", "pos_code": "22",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 500, "pos": "22", "units": 1, "rev_code": "253"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "nw_sb6127_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "NW SB6127 HIV PEP — J-code unbundle ($18.66)",
    "description": "Synthetic Washington PEP claim (St. John Medical Center, J0750 with dx Z20.6, DOS "
                   "2026). Per DLP 573-611 the J-code line allowable = (88.55/12,003.25) x $2,529.43 = $18.66.",
    "claim": {
        "claim_id": "NW-SB6127-DEMO", "claim_number": "NW-SB6127-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "NW", "state": "WA", "service_date": "2026-05-30",
        "member_id": "MBR108022", "diagnosis_codes": ["Z20.6"],
        "vendor_id": "provID912", "provider_id": "provID912",
        "provider_name": "St. John Medical Center", "vendor_name": "St. John Medical Center",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "12003.25", "total_allowable": 2529.43, "pos_code": "23",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 2, "contracted": True, "prp10_is_header": False, "prp10_line_number": 2,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 11914.70, "pos": "23", "units": 1, "rev_code": "450"},
            {"line_number": 2, "cpt": "J0750", "modifiers": [], "billed": 88.55, "pos": "23", "units": 1, "rev_code": "250"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 2, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "mas_er_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "MAS ER (Rev 450) — CPT 99283 fixed $871",
    "description": "Synthetic Mid-Atlantic (Virginia Hospital Center) ER claim, Rev 450 / CPT 99283. Per "
                   "DLP 691-700 the fixed ER level for 99283 is $871.",
    "claim": {
        "claim_id": "MAS-ER-DEMO", "claim_number": "MAS-ER-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "vendor_id": "provID920", "provider_id": "provID920",
        "provider_name": "Virginia Hospital Center", "vendor_name": "Virginia Hospital Center",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "1500", "pos_code": "23",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "99283", "modifiers": [], "billed": 1500, "pos": "23", "units": 1, "rev_code": "450"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "mas_obs_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "MAS observation (Rev 762) — lesser of $158/hr or billed",
    "description": "Synthetic Mid-Atlantic (Virginia Hospital Center) observation claim, Rev 762, 10 "
                   "hours. Per DLP 691/709 pay lesser of $158/hr × 10 = $1,580 (cap 72h) or billed $2,000.",
    "claim": {
        "claim_id": "MAS-OBS-DEMO", "claim_number": "MAS-OBS-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022", "observation_hours": 10,
        "vendor_id": "provID920", "provider_id": "provID920",
        "provider_name": "Virginia Hospital Center", "vendor_name": "Virginia Hospital Center",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "2000", "pos_code": "22",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 2000, "pos": "22", "units": 10, "rev_code": "762"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "mas_invoice_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "MAS provider invoice — pay 100% invoiced ($750)",
    "description": "Synthetic Mid-Atlantic high-cost-drug claim (Rev 0636) with an authorized positive "
                   "invoice of $750. Per DLP 680 pay 100% of the invoiced amount.",
    "claim": {
        "claim_id": "MAS-INVOICE-DEMO", "claim_number": "MAS-INVOICE-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "invoice_present": True, "service_authorized": True, "invoice_amount": 750,
        "vendor_id": "provID921", "provider_id": "provID921",
        "provider_name": "Mid-Atlantic Infusion 921", "vendor_name": "Mid-Atlantic Infusion 921",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "900", "pos_code": "22",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 900, "pos": "22", "units": 1, "rev_code": "0636"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "ca_wellbaby_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "CA well baby — inclusive at $0 (Antelope Valley)",
    "description": "Synthetic Antelope Valley (TIN 95-6005217) single/well-baby claim, Rev 170. Per DLP "
                   "1161-1203 the newborn line is inclusive to the mother and paid at $0 (not denied).",
    "claim": {
        "claim_id": "CA-WELLBABY-DEMO", "claim_number": "CA-WELLBABY-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "SCAL", "member_id": "MBR108022", "provider_tin": "956005217",
        "birth_count": "single", "baby_status": "well",
        "vendor_id": "provID930", "provider_id": "provID930",
        "provider_name": "Antelope Valley Hospital 930", "vendor_name": "Antelope Valley Hospital 930",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "500", "pos_code": "21",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "", "modifiers": [], "billed": 500, "pos": "21", "units": 1, "rev_code": "170"},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "ca_ims_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "CA IMS PCR — Commercial CMS Lab x125% ($520.98)",
    "description": "Synthetic IMS Services (TIN 851556067) Commercial PCR test CPT 0202U. Per DLP 834-850 "
                   "the allowed = CMS Lab fee schedule $416.78 x 125% = $520.98.",
    "claim": {
        "claim_id": "CA-IMS-DEMO", "claim_number": "CA-IMS-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "SCAL", "member_id": "MBR108022", "provider_tin": "851556067",
        "cms_lab_rate": 416.78,
        "vendor_id": "provID932", "provider_id": "provID932",
        "provider_name": "IMS Services 932", "vendor_name": "IMS Services 932",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "600", "pos_code": "81",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "0202U", "modifiers": [], "billed": 600, "pos": "81", "units": 1, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "ca_sdhhd_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "denied",
    "title": "CA SDHHD — excess treatments denied [PRD08]",
    "description": "Synthetic SCAL short-daily-home-hemodialysis claim that exceeds the DOS-month maximum. "
                   "Per DLP 1082-1113 the excess treatments are denied with PRD08.",
    "claim": {
        "claim_id": "CA-SDHHD-DEMO", "claim_number": "CA-SDHHD-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "SCAL", "member_id": "MBR108022",
        "is_sdhhd": True, "within_monthly_limit": False,
        "vendor_id": "provID933", "provider_id": "provID933",
        "provider_name": "SCAL Home Dialysis 933", "vendor_name": "SCAL Home Dialysis 933",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "300", "pos_code": "12",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [
            {"line_number": 1, "cpt": "90999", "modifiers": [], "billed": 300, "pos": "12", "units": 1, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "ga_emory_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "GA Emory multiple surgery — secondary at 50%",
    "description": "Synthetic Emory GA claim with two surgeries (27447 primary, 20220 held secondary). Per "
                   "DLP 1571-1611 the primary surgery pays 100% and other surgeries pay 50% of the allowed; "
                   "the held secondary line is priced at 50% of its Medicare FS amount.",
    "claim": {
        "claim_id": "GA-EMORY-DEMO", "claim_number": "GA-EMORY-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "GA", "member_id": "MBR108022",
        "vendor_id": "provID940", "provider_id": "provID940",
        "provider_name": "Emory Surgical 940", "vendor_name": "Emory Surgical 940",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "8000", "pos_code": "21",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 2, "contracted": True, "prp10_is_header": False, "prp10_line_number": 2,
        "lines": [
            {"line_number": 1, "cpt": "27447", "modifiers": [], "billed": 5000, "pos": "21", "units": 1, "rev_code": None},
            {"line_number": 2, "cpt": "20220", "modifiers": [], "billed": 3000, "pos": "21", "units": 1, "rev_code": None},
        ],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 2, "info_indicator": "PEND"}],
    },
})

SCENARIOS.append({
    "id": "hi_kapiolani_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "routed",
    "title": "HI Kapiolani — stop-loss handoff to CLP18",
    "description": "Synthetic Hawaii Kapiolani Medical Center claim (Commercial). Per DLP 391-398 it hands "
                   "off to Pricing Claims with Stop Loss Determination [CLP18], then resolves PRP10.",
    "claim": {
        "claim_id": "HI-KAPIOLANI-DEMO", "claim_number": "HI-KAPIOLANI-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "HI", "member_id": "MBR108022", "provider_tin": "990177350",
        "vendor_id": "provID970", "provider_id": "provID970",
        "provider_name": "Kapiolani Medical Center for Women & Children",
        "vendor_name": "Kapiolani Medical Center for Women & Children",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "5000", "pos_code": "21",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "59400", "modifiers": [], "billed": 5000, "pos": "21", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "hi_ivf_deny_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "denied",
    "title": "HI IVF — injectable without specific auth → PRD08",
    "description": "Synthetic Hawaii IVF claim (IVF Hawaii TIN 990355119) with an injectable lacking a "
                   "specific injectable authorization. Per DLP 436-437 the injectable is denied with PRD08.",
    "claim": {
        "claim_id": "HI-IVF-DEMO", "claim_number": "HI-IVF-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "HI", "member_id": "MBR108022", "provider_tin": "990355119",
        "has_injectable_services": True, "has_specific_injectable_auth": False,
        "vendor_id": "provID971", "provider_id": "provID971",
        "provider_name": "IVF Hawaii 971", "vendor_name": "IVF Hawaii 971",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "1500", "pos_code": "11",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "J3490", "modifiers": [], "billed": 1500, "pos": "11", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "mas_snf_therapy_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "MAS-4 SNF per diem + therapy excess ($21/unit)",
    "description": "Synthetic MAS SNF claim (Rev 190, 5 bed-days, 28 therapy units billed). Per DLP 713-777: "
                   "per diem $950 x 5 = $4,750; included therapy = 4 units/hr x 1 hr x 5 days = 20; excess 8 "
                   "units x $21 = $168 (authorized); allowed = $4,918.",
    "claim": {
        "claim_id": "MAS-SNF-THERAPY-DEMO", "claim_number": "MAS-SNF-THERAPY-DEMO", "claim_form": "UB-04",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "length_of_stay": 5, "billed_therapy_units": 28, "billed_within_inclusions": False, "excess_authorized": True,
        "vendor_id": "provID960", "provider_id": "provID960",
        "provider_name": "Mid-Atlantic SNF 960", "vendor_name": "Mid-Atlantic SNF 960",
        "dos_from": "2026-05-30", "dos_to": "2026-06-03",
        "billed_amount": "6000", "pos_code": "31",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"], "is_choice_product": False,
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "", "modifiers": [], "billed": 6000, "pos": "31", "units": 5, "rev_code": "190"}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "cp_vmie_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "Choice Products VMIE — Level 10, 100% billed",
    "description": "Synthetic KPIC VMIE Choice Products claim (GA, Tier-1 HMO). Per DLP 1477-1488 the "
                   "network is set to Level 10 and allowed = 100% of billed charges ($1,200).",
    "claim": {
        "claim_id": "CP-VMIE-DEMO", "claim_number": "CP-VMIE-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "GA", "member_id": "MBR108022",
        "is_choice_product": True, "is_vmie": True, "network_tier": "Tier_1_HMO",
        "vendor_id": "provID950", "provider_id": "provID950",
        "provider_name": "KPIC VMIE Provider 950", "vendor_name": "KPIC VMIE Provider 950",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "1200", "pos_code": "11",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"],
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "99213", "modifiers": [], "billed": 1200, "pos": "11", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "cp_ambulance_cod08_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "denied",
    "title": "Choice Products ground ambulance — POS 2T + TPN → COD08",
    "description": "Synthetic Choice Products ground-ambulance claim (MAS, POS 2T, TPN network). Per DLP "
                   "1506-1508 a 2T/3T POS on a TPN network is denied at Tier 1 with COD08.",
    "claim": {
        "claim_id": "CP-AMB-DEMO", "claim_number": "CP-AMB-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "is_choice_product": True, "is_ground_ambulance": True, "network_tier": "Tier_1_HMO",
        "place_of_service": "2T", "network": "TPN",
        "vendor_id": "provID951", "provider_id": "provID951",
        "provider_name": "CP Ground Ambulance 951", "vendor_name": "CP Ground Ambulance 951",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "950", "pos_code": "41",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"],
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "A0427", "modifiers": [], "billed": 950, "pos": "41", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "cp_dual_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "Choice Products Dual Choice non-config (NW) — Level 40, 100% billed",
    "description": "Synthetic NW Dual Choice non-configured provider (Clackamas, TIN 26-0381897). Per DLP "
                   "1509-1515 pay 100% billed at Network Level 40 ($800).",
    "claim": {
        "claim_id": "CP-DUAL-DEMO", "claim_number": "CP-DUAL-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "NW", "member_id": "MBR108022", "provider_tin": "260381897",
        "is_choice_product": True, "network_tier": "Tier_1_HMO",
        "vendor_id": "provID952", "provider_id": "provID952",
        "provider_name": "Clackamas Radiation Oncology Ctr", "vendor_name": "Clackamas Radiation Oncology Ctr",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "800", "pos_code": "11",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"],
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "77385", "modifiers": [], "billed": 800, "pos": "11", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "cp_hb1251_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "Choice Products HB1251 (Virginia) — fallback 100% billed",
    "description": "Synthetic Virginia non-par HB1251 claim (POS 22). The HB1251 NTT schedule and Fair "
                   "Health UCR are external; per DLP 1529-1535 the fallback pays 100% billed ($300).",
    "claim": {
        "claim_id": "CP-HB1251-DEMO", "claim_number": "CP-HB1251-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "MAS", "member_id": "MBR108022",
        "is_choice_product": True, "is_non_par": True, "network_tier": "Tier_1_HMO",
        "place_of_service": "22", "hb1251_rate_found": False,
        "vendor_id": "provID953", "provider_id": "provID953",
        "provider_name": "Virginia NTT Provider 953", "vendor_name": "Virginia NTT Provider 953",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "300", "pos_code": "22",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"],
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "99214", "modifiers": [], "billed": 300, "pos": "22", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})
SCENARIOS.append({
    "id": "cp_general_tier1_demo", "dlp_id": "DIN-01-400-109", "dlp_code": "PRP10", "expected": "priced",
    "title": "Choice Products general — Tier 1 HMO (external task applies)",
    "description": "Synthetic Choice Products claim matching no dedicated CP scenario (not VMIE / ground "
                   "ambulance / Dual Choice / HB1251). Network tier is Tier 1 HMO, so per the DLP external-task "
                   "note ('(Choice Products) This task applies only to Tier 1 HMO claims', line 41) it CONTINUES "
                   "into the general external manual-pricing task (CDID -> contract language -> pricing).",
    "claim": {
        "claim_id": "CP-GEN-TIER1-DEMO", "claim_number": "CP-GEN-TIER1-DEMO", "claim_form": "CMS-1500",
        "lob": "Commercial", "region": "GA", "member_id": "MBR108022",
        "is_choice_product": True, "network_tier": "Tier_1_HMO",
        "vendor_id": "provID100", "provider_id": "provID100",
        "provider_name": "GA Choice Provider 100", "vendor_name": "GA Choice Provider 100",
        "dos_from": "2026-05-30", "dos_to": "2026-05-30",
        "billed_amount": "300", "pos_code": "11",
        "hold_codes": ["PRP10"], "pend_codes": ["PRP10"],
        "num_lines": 1, "contracted": True, "prp10_is_header": False, "prp10_line_number": 1,
        "lines": [{"line_number": 1, "cpt": "99213", "modifiers": [], "billed": 300, "pos": "11", "units": 1, "rev_code": None}],
        "pend_lines": [{"hold_code": "PRP10", "is_line": 1, "line_number": 1, "info_indicator": "PEND"}],
    },
})


# Fill member demographics on the synthetic region-scenario demos from the member record, so the
# Member/Provider review tabs render fully (same fields claim100 carries).
for _s in SCENARIOS:
    if _s.get("dlp_code") == "PRP10" and str(_s["id"]).endswith("_demo"):
        _c = _s["claim"]
        _d = _DEMO.get(_c.get("member_id"), {}) or {}
        _c.setdefault("member_name", _d.get("name"))
        _c.setdefault("member_dob", _d.get("dob"))
        _c.setdefault("group_number", _d.get("group"))
        _c.setdefault("claim_trait", _d.get("trait"))
        _c.setdefault("pos_zip", _d.get("zip"))
        _c.setdefault("member_zip", _d.get("zip"))
        _c.setdefault("member_address", _d.get("addr"))
        _c.setdefault("demographics", {
            "gender": _d.get("gender"), "city": _d.get("city"), "state": _d.get("state"),
            "zip": _d.get("zip"), "address_line1": _d.get("addr"),
            "subscriber_relationship": _d.get("rel"),
            "language_preference": _d.get("lang"),
        })

# Index by id for fast lookup (active scenarios only)
SCENARIO_BY_ID: Dict[str, Dict] = {s["id"]: s for s in SCENARIOS}


def get_scenarios_for_dlp(dlp_id: str) -> List[Dict]:
    return [s for s in SCENARIOS if s["dlp_id"] == dlp_id]
