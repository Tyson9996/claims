"""Apply a supplemental BR document (FR by pend code) to an extracted DLP flow.

The DLP PDF gives the base flow; the FR rows say what to ADD (Net New Step), what to CHANGE
(Modification / replaces DLP) and give extra detail (Additional Detail to DLP). The model returns a
small CHANGES object per batch of FR rows (not the whole flow, so nothing gets truncated):
  {"add_nodes":[...], "update_nodes":[{"id","set":{...},"fr_ids":[...]}], "not_applied":[{"fr_id","reason"}]}
Changes are applied safely: no node is deleted, updates only touch existing ids and a fixed set of
fields, every edge must point at an existing node, and the caller's `accept` guard can roll a batch
back. Every touched node is tagged metadata.fr_ids so the JSON shows which FR row it came from.
"""
from __future__ import annotations

import copy
import json
import os
from typing import Callable, Dict, List, Optional, Tuple

from agent.pdf_parser import _call_azure_raw, _parse_json_object, _now_iso
from agent.supplement_reader import batch_lines

_UPDATABLE = ("label", "description", "inputs", "validation", "outputs", "next", "action", "rule_ref")

_FR_SYSTEM = """You update an EXISTING claims DLP flow (JSON nodes) so it also follows the SUPPLEMENTAL
functional requirements (FR) written for this pend code. The FR rows are business-approved and take
priority over the DLP where they say so.

How to apply each FR row (its "Type" and "Note on DLP" fields tell you):
- "Net New Step"  -> ADD node(s) for it and wire them in at the right place (change the predecessor's
  "next"/"outputs" to point at the new node, and point the new node at the step that followed).
- "Modification" or a note saying it REPLACES the DLP step -> UPDATE the referenced existing node(s)
  (use "DLP ref" and the step names to find them). The FR wording wins.
- "Additional Detail to DLP" -> UPDATE the existing node: richer description, exact business rule in
  "validation", the correct inputs. Add a node only if the detail is a real extra check/action.
- "DLP Reference" -> the existing node already covers it; just tag it (update with "set":{} and the fr_id).
- A row that is not about this claim flow (UI, reporting, logging-only, infrastructure) -> "not_applied"
  with a short reason.
Use the CLARITY MAPPING lines (if given) for inputs: data_model_source "claim.<data model field>" for a
claim header/line field, else "dlp_context.load_dlp_context" for an external value.

Node rules (same schema as the flow):
- types: decision (needs "validation" and >=2 "outputs" [{"condition","target_node","label"}]),
  action ("action":{"tool":<tool>,"args":{...}} and "next"), end, start (never add a start).
- tools: override_adjustment, price_claim, adjudicate_claim, resolve_hold, route_or_deny, lookup_data, note, navigate
- "validation" is a Python expression evaluated with NO builtins: never use str(), int(), float(), round(),
  len(), abs(), min(), max(), any(), all(), or method calls on numbers. Use plain comparisons, and/or/not,
  "in" with list literals, and string methods like .strip().upper() on string variables only.
  Form: "'Yes' if <expr> else 'No'".
- new ids: snake_case, prefixed decision_/action_/end_, unique, not already in the flow.
- every "next" and "target_node" MUST be an id that exists in the flow or in your add_nodes.
- never delete or orphan an existing node; to bypass one, re-point edges but keep it.
- put the FR id(s) on every node you add or update ("fr_ids"), and "rule_ref":"FR <id>" on added nodes.

Return ONLY this JSON object (no prose, no markdown):
{"add_nodes":[{<full node>, "fr_ids":["PRP10-01-01"]}],
 "update_nodes":[{"id":"<existing id>","set":{<only the fields that change: label|description|inputs|validation|outputs|next|action|rule_ref>},"fr_ids":["..."]}],
 "not_applied":[{"fr_id":"...","reason":"..."}]}"""


def _compact_flow(nodes: List[Dict], limit: int = 60000) -> str:
    keep = ("id", "type", "label", "description", "inputs", "validation", "outputs", "next", "action", "rule_ref")
    def dump(desc_len):
        rows = []
        for n in nodes:
            c = {k: n[k] for k in keep if k in n and n[k] not in (None, "", [])}
            if "description" in c:
                c["description"] = str(c["description"])[:desc_len]
            fr = (n.get("metadata") or {}).get("fr_ids")
            if fr:
                c["fr_ids"] = fr
            rows.append(json.dumps(c, ensure_ascii=False, separators=(",", ":")))
        return "\n".join(rows)
    for dl in (300, 120, 0):
        s = dump(dl)
        if len(s) <= limit:
            return s
    return s


def _edges(n: Dict) -> List[str]:
    out = []
    if n.get("next"):
        out.append(n["next"])
    for o in n.get("outputs") or []:
        if isinstance(o, dict) and o.get("target_node"):
            out.append(o["target_node"])
    return out


def _tag(node: Dict, fr_ids: List[str], sheet: str) -> None:
    if not isinstance(node.get("metadata"), dict):
        node["metadata"] = {}
    md = node["metadata"]
    have = list(md.get("fr_ids") or [])
    for f in fr_ids or []:
        if f and f not in have:
            have.append(f)
    md["fr_ids"] = have
    md["supplemental_source"] = sheet


def apply_changes(nodes: List[Dict], changes: Dict, sheet: str) -> Tuple[Optional[List[Dict]], Dict]:
    """Apply one CHANGES object to a copy of `nodes`. Returns (new_nodes or None if invalid, stats)."""
    new = copy.deepcopy(nodes)
    by_id = {n.get("id"): n for n in new}
    stats = {"added": [], "updated": [], "rejected": []}

    for a in changes.get("add_nodes") or []:
        if not isinstance(a, dict) or not a.get("id") or a.get("type") not in ("decision", "action", "end"):
            stats["rejected"].append({"node": (a or {}).get("id") if isinstance(a, dict) else None,
                                      "why": "bad id/type"})
            continue
        if a["id"] in by_id:
            stats["rejected"].append({"node": a["id"], "why": "id already exists"})
            continue
        fr_ids = a.pop("fr_ids", []) or []
        a.setdefault("review_state", "pending")
        a.setdefault("x", 400); a.setdefault("y", 0)
        a.setdefault("inputs", [])
        a.setdefault("source", {"section": sheet, "document": "supplemental", "confidence": "medium"})
        _tag(a, fr_ids, sheet)
        new.append(a); by_id[a["id"]] = a
        stats["added"].append(a["id"])

    for u in changes.get("update_nodes") or []:
        if not isinstance(u, dict) or u.get("id") not in by_id:
            stats["rejected"].append({"node": (u or {}).get("id") if isinstance(u, dict) else None,
                                      "why": "update for unknown id"})
            continue
        n = by_id[u["id"]]
        sets = {k: v for k, v in (u.get("set") or {}).items() if k in _UPDATABLE}
        before = {k: copy.deepcopy(n.get(k)) for k in sets if n.get(k) != sets[k]}
        for k, v in sets.items():
            n[k] = v
        _tag(n, u.get("fr_ids") or [], sheet)
        if before:
            n["metadata"].setdefault("fr_before", {}).update(
                {k: v for k, v in before.items() if k not in n["metadata"].get("fr_before", {})})
        stats["updated"].append(u["id"])

    ids = set(by_id)
    broken = [(n.get("id"), t) for n in new for t in _edges(n) if t not in ids]
    if broken:
        stats["broken_edges"] = broken[:10]
        return None, stats
    return new, stats


async def integrate_functional_requirements(
    nodes: List[Dict], supplement: Dict, dlp_name: str, dlp_id: str, lob: str, region: str,
    accept: Optional[Callable[[List[Dict], List[Dict]], bool]] = None,
    log: Optional[Callable[[str, str, str], None]] = None,
) -> Tuple[List[Dict], List[Dict], Dict]:
    """Returns (nodes, llm_logs, report). `report` lists FR ids applied / not applied / failed batches."""
    say = log or (lambda *_: None)
    mapping = "\n".join(l for s in supplement.get("sections", []) if s["kind"] == "mapping" for l in s["lines"])
    batches = []
    for s in supplement.get("sections", []):
        if s["kind"] in ("fr", "text"):
            for b in batch_lines(s["lines"], int(os.environ.get("DLP_FR_BATCH_CHARS", "20000"))):
                batches.append((s["title"], b))

    llm_logs: List[Dict] = []
    report = {"batches": len(batches), "applied_batches": 0, "added_nodes": [], "updated_nodes": [],
              "not_applied": [], "failed_batches": []}
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))

    for i, (sheet, lines) in enumerate(batches, 1):
        say("FR Integration", "ok", f"Batch {i}/{len(batches)} — {sheet}: {len(lines)} requirement row(s)")
        user = (f"DLP: {dlp_name} ({dlp_id}) | LOB: {lob} | Region: {region} | Pend code: {supplement.get('pend_code')}\n\n"
                f"CURRENT FLOW (one node per line):\n{_compact_flow(nodes)}\n\n"
                + (f"CLARITY MAPPING (field -> Clarity table.field -> data model table.field):\n{mapping}\n\n" if mapping else "")
                + f"FR ROWS TO APPLY ({sheet}):\n" + "\n".join(lines)
                + "\n\nReturn ONLY the JSON changes object.")
        entry = {"call": 0, "provider": "Azure OpenAI", "mode": "fr-integration", "sheet": sheet,
                 "batch": i, "status": "failed", "ts": _now_iso()}
        raw, err, usage = await _call_azure_raw(_FR_SYSTEM, user, read_timeout=_to)
        ch = _parse_json_object(raw or "")
        if not ch:
            llm_logs.append({**entry, "error": err or "unparseable changes"})
            report["failed_batches"].append({"batch": i, "sheet": sheet, "why": err or "unparseable"})
            say("FR Integration", "warn", f"Batch {i} skipped: {err or 'model reply not valid JSON'}")
            continue
        cand, st = apply_changes(nodes, ch, sheet)
        if cand is None and st.get("broken_edges"):
            # One retry: tell the model exactly which edges point at ids that don't exist.
            say("FR Integration", "ok", f"Batch {i}: fixing {len(st['broken_edges'])} broken edge(s), retrying once")
            fix = (user + "\n\nYOUR PREVIOUS ANSWER:\n" + (raw or "")[:40000]
                   + "\n\nIt was rejected: these (node -> target) edges point at ids that are neither in the flow "
                   f"nor in your add_nodes: {st['broken_edges']}. Return the COMPLETE corrected JSON changes "
                   "object (add the missing node, or point the edge at an existing id).")
            raw2, err2, usage2 = await _call_azure_raw(_FR_SYSTEM, fix, read_timeout=_to)
            ch2 = _parse_json_object(raw2 or "")
            if ch2:
                ch, usage = ch2, usage2
                cand, st = apply_changes(nodes, ch, sheet)
        ok =cand is not None and (accept is None or accept(cand, nodes))
        llm_logs.append({**entry, "status": "success" if ok else "rejected",
                         "added": len(st["added"]), "updated": len(st["updated"]),
                         "rejected": len(st["rejected"]), **usage})
        report["not_applied"] += [x for x in ch.get("not_applied") or [] if isinstance(x, dict)]
        if not ok:
            why = (f"broken edges {st.get('broken_edges')}" if cand is None else "would add structural errors")
            report["failed_batches"].append({"batch": i, "sheet": sheet, "why": why})
            say("FR Integration", "warn", f"Batch {i} rolled back — {why}")
            continue
        nodes = cand
        report["applied_batches"] += 1
        report["added_nodes"] += st["added"]
        report["updated_nodes"] += [u for u in st["updated"] if u not in report["updated_nodes"]]
        say("FR Integration", "ok",
            f"Batch {i} applied — {len(st['added'])} node(s) added, {len(st['updated'])} updated"
            + (f", {len(st['rejected'])} change(s) rejected" if st["rejected"] else ""))

    tagged = sorted({f for n in nodes for f in ((n.get("metadata") or {}).get("fr_ids") or [])})
    all_ids = supplement.get("fr_ids") or []
    report["fr_ids_in_flow"] = tagged
    report["fr_ids_not_in_flow"] = [f for f in all_ids if f not in tagged]
    return nodes, llm_logs, report
