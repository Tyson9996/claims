"""
Wiring Mapper Agent
-------------------
Scans an extracted flow + its source text and emits a WIRING MANIFEST: every external
system the DLP references, the data fields it reads/compares, and whether real data
backs it.  This is the artifact that stops the extractor from silently omitting external
systems or inventing nested claim fields for them.

Policy: nothing is silently dropped.  If the source text clearly references a system
(via the rubric keyword scan) that the node scan did NOT surface, a MISSING_FROM_MANIFEST
row is injected so a reviewer sees it.  Every entry is labeled mock-pending-real-data.

Deterministic by design (no LLM needed) so it runs reliably on every upload, including the
scanned/vision path where `text` is sparse — it then scans node labels/descriptions.
"""
from __future__ import annotations

from typing import Dict, List

from agents.base import AgentResult, BaseAgent
from agents import extraction_rubric as rubric


# Best-effort natural lookup key per canonical system (documentation for the manifest).
_NATURAL_KEY = {
    "member_eligibility":       "member_id",
    "claim_history":            "member_id",
    "provider_data":            "claim_number",
    "coordination_of_benefits": "claim_number",
    "clinical_edits":           "claim_number",
    "fee_schedule":             "cpt",
    "prior_authorization":      "member_id",
    "contract_cdid":            "vendor_id",
    "duplicate_claims":         "claim_number",
    "supporting_documentation": "claim_number",
    "external_system":          "claim_number",
}

_PURPOSE = {
    "member_eligibility":       "Check the member's eligibility / active coverage(s) / benefits.",
    "claim_history":            "Look up whether the service/line was paid on a previous claim.",
    "provider_data":            "Read provider data (NPI/taxonomy) from the CMS-1500/UB-04 form / provider file.",
    "coordination_of_benefits": "Coordination of benefits / crossover / primary-payer information.",
    "clinical_edits":           "Surface clinical-edit (ClaimsXten/NCCI) messages.",
    "fee_schedule":             "Look up the allowed amount / fee-schedule rate.",
    "prior_authorization":      "Check prior authorization / referral on file.",
    "contract_cdid":            "Look up the vendor contract / CDID pricing method.",
    "duplicate_claims":         "Compare this claim against a suspected duplicate.",
    "supporting_documentation": "Check supporting documentation / attachments / RFI for the claim.",
    "external_system":          "External value not present on the claim header.",
}


def _node_text(nodes: List[Dict]) -> str:
    parts: List[str] = []
    for n in nodes:
        parts.append(str(n.get("label") or ""))
        parts.append(str(n.get("description") or ""))
        for inp in (n.get("inputs") or []):
            parts.append(str(inp.get("data_model_source") or ""))
            parts.append(str(inp.get("variable") or ""))
    return " ".join(parts)


def build_wiring_manifest(nodes: List[Dict], text: str) -> List[Dict]:
    """Pure function — group external node inputs by system, then add any
    keyword-implied system the node scan missed (never silently omit)."""
    by_system: Dict[str, Dict] = {}

    for node in nodes or []:
        nid = node.get("id")
        for inp in (node.get("inputs") or []):
            src = str(inp.get("data_model_source") or "")
            if not rubric.looks_like_external_field(src) and not src.startswith("dlp_context"):
                continue
            system = rubric.system_for_source(src)
            # When the LLM wired the input generically (dlp_context.load_dlp_context), the source
            # string carries no system hint -> recover the specific system from THIS node's text,
            # but only when it is unambiguous (exactly one system keyword in the node).
            if system == "external_system":
                node_sys = rubric.expected_systems_for_text(
                    f"{node.get('label','')} {node.get('description','')}")
                if len(node_sys) == 1:
                    system = next(iter(node_sys))
            var = str(inp.get("data_model_variable") or inp.get("variable") or "").strip()
            field = var.split(".")[-1] if var else ""
            entry = by_system.setdefault(system, {
                "system": system,
                "natural_key": _NATURAL_KEY.get(system, "claim_number"),
                "fields": [],
                "purpose": _PURPOSE.get(system, _PURPOSE["external_system"]),
                "real_data_available": False,
                "mock_label": "MOCK — replace when the real system/file is wired in",
                "status": "MAPPED",
                "node_ids": [],
            })
            if field and field not in entry["fields"]:
                entry["fields"].append(field)
            if nid and nid not in entry["node_ids"]:
                entry["node_ids"].append(nid)

    # Never silently omit: a system clearly referenced in the source (or node text)
    # that the node scan did not surface as an input still gets a row.
    scan_text = text if (text and len(text.strip()) >= 200) else _node_text(nodes or [])
    for system in rubric.expected_systems_for_text(scan_text):
        if system not in by_system:
            by_system[system] = {
                "system": system,
                "natural_key": _NATURAL_KEY.get(system, "claim_number"),
                "fields": [],
                "purpose": _PURPOSE.get(system, _PURPOSE["external_system"]),
                "real_data_available": False,
                "mock_label": "MOCK — replace when the real system/file is wired in",
                "status": "MISSING_FROM_MANIFEST",
                "node_ids": [],
            }

    return list(by_system.values())


_MAPPER_TOOLS = [{
    "type": "function",
    "function": {
        "name": "submit_wiring_manifest",
        "description": "Submit the list of external systems + data fields the DLP wires to.",
        "parameters": {
            "type": "object",
            "properties": {
                "manifest": {"type": "array", "items": {"type": "object"}},
                "reasoning": {"type": "string"},
            },
            "required": ["manifest"],
        },
    },
}]


class WiringMapperAgent(BaseAgent):
    NAME = "wiring_mapper"
    ACTION_TOOLS = ["submit_wiring_manifest"]

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ("You map a claims DLP flow to the external systems and data fields it consumes. "
                "Emit one manifest row per system with the fields it reads/compares. Never omit a "
                "system the document references; never invent claim fields.")

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return _MAPPER_TOOLS

    def _dispatch(self, fn_name, fn_args, state):
        if fn_name == "submit_wiring_manifest":
            state["wiring_manifest"] = fn_args.get("manifest", [])
            state["done"] = True
            return {"received": len(state["wiring_manifest"])}
        return {"error": f"Unknown tool: {fn_name}"}

    def _build_user_message(self, state: Dict) -> str:
        return "Map the external systems for this flow."

    def analyze(self, nodes: List[Dict], text: str) -> AgentResult:
        manifest = build_wiring_manifest(nodes, text)
        missing = [m for m in manifest if m["status"] == "MISSING_FROM_MANIFEST"]
        return AgentResult(
            outcome="mapped",
            summary=f"Wiring manifest: {len(manifest)} system(s), {len(missing)} flagged missing.",
            traces=[{"type": "wiring_manifest", "step": 1, "manifest": manifest}],
            data={"wiring_manifest": manifest},
        )

    def _deterministic(self, state: Dict) -> AgentResult:
        return self.analyze(state.get("nodes") or [], state.get("pdf_text") or "")
