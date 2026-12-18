"""
In-memory store for uploaded DLPs and audit-trail edits.

For the PoC we keep the file-backed `auh12.flow.json` immutable on disk and
overlay any runtime mutations (new uploads, node edits, audit entries) in
this module.

The `KnowledgeBaseRepository` seam from the architecture brief lives here
behind the `DlpStore` class — swapping to SQLite later is a single-class change.
"""
from __future__ import annotations

import copy
import os
import json
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional


_HERE        = os.path.dirname(os.path.abspath(__file__))
_FLOWS_DIR   = os.path.join(_HERE, "flows")
# Uploaded DLPs (and their edits/PDFs) are persisted here so they survive a backend restart
# and stay in the inventory. Kept separate from the immutable seed flows/ directory.
_UPLOADS_DIR = os.path.join(_HERE, "uploaded_dlps")


# ---- File-backed loaders -----------------------------------------------------

def _read_file_flows() -> Dict[str, Dict]:
    """Returns dlp_id -> flow JSON for everything in flows/"""
    out: Dict[str, Dict] = {}
    if not os.path.isdir(_FLOWS_DIR):
        return out
    for fn in os.listdir(_FLOWS_DIR):
        if not fn.endswith(".flow.json"):
            continue
        with open(os.path.join(_FLOWS_DIR, fn), "r", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("dlp_id"):
            out[d["dlp_id"]] = d
    return out


# ---- The store ---------------------------------------------------------------

_PRP10_ID = "DIN-01-400-109"


class DlpStore:
    """In-memory overlay over the file-backed flows."""

    def __init__(self) -> None:
        self._overrides: Dict[str, Dict] = {}  # dlp_id -> mutated flow JSON
        self._next_urn: int = 0
        self._hidden_ids: set = set()  # seed IDs suppressed for demo reset
        self._pdf_store: Dict[str, bytes] = {}  # dlp_id -> raw PDF bytes
        self._load_persisted()  # reload uploads/edits saved by a previous process

    # ---- Disk persistence for uploads/edits --------------------------------

    def _upload_path(self, dlp_id: str, ext: str = "flow.json") -> str:
        safe = "".join(c for c in str(dlp_id) if c.isalnum() or c in ("-", "_", "."))
        return os.path.join(_UPLOADS_DIR, f"{safe}.{ext}")

    def _persist(self, flow: Dict) -> None:
        """Write an uploaded/edited flow to disk so it survives a restart."""
        dlp_id = flow.get("dlp_id")
        if not dlp_id:
            return
        try:
            os.makedirs(_UPLOADS_DIR, exist_ok=True)
            with open(self._upload_path(dlp_id), "w", encoding="utf-8") as f:
                json.dump(flow, f, indent=2, default=str)
        except OSError:
            pass  # persistence is best-effort; never break the request

    def _load_persisted(self) -> None:
        """Reload previously-uploaded flows (and PDFs) into the in-memory overlay."""
        if not os.path.isdir(_UPLOADS_DIR):
            return
        for fn in os.listdir(_UPLOADS_DIR):
            path = os.path.join(_UPLOADS_DIR, fn)
            try:
                if fn.endswith(".flow.json"):
                    with open(path, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    if d.get("dlp_id"):
                        self._overrides[d["dlp_id"]] = d
                elif fn.endswith(".pdf"):
                    with open(path, "rb") as f:
                        self._pdf_store[fn[:-4]] = f.read()
            except (OSError, json.JSONDecodeError):
                continue

    def _seed(self) -> None:
        """Compute next URN from whatever is on disk."""
        if self._next_urn:
            return
        max_urn = 0
        for f in _read_file_flows().values():
            try:
                u = int(f.get("urn") or 0)
                if u > max_urn:
                    max_urn = u
            except (ValueError, TypeError):
                pass
        self._next_urn = max_urn + 1

    # ---- Read --------------------------------------------------------------

    def list_all(self) -> List[Dict]:
        """Return one row per distinct DLP for the inventory table."""
        flows = self.merged_flows()
        seed_ids = set(_read_file_flows().keys())  # built-in flows are protected from deletion
        rows = []
        for f in flows.values():
            row = self._inventory_row(f)
            row["deletable"] = f.get("dlp_id") not in seed_ids
            rows.append(row)
        return rows

    def get(self, dlp_id: str) -> Optional[Dict]:
        return self.merged_flows().get(dlp_id)

    def merged_flows(self) -> Dict[str, Dict]:
        out = {k: v for k, v in _read_file_flows().items() if k not in self._hidden_ids}
        for k, v in self._overrides.items():
            out[k] = v  # overrides always win, including re-uploads after reset
        return out

    def _inventory_row(self, flow: Dict) -> Dict:
        return {
            "urn":             flow.get("urn"),
            "dlp_id":          flow.get("dlp_id"),
            "dlp_name":        flow.get("dlp_name") or flow.get("title"),
            "title":           flow.get("title"),
            "current_version": flow.get("current_version"),
            "status":          flow.get("status"),
            "reviewer":        flow.get("reviewer"),
            "created_date":    flow.get("created_date"),
            "effective_date":  flow.get("effective_date"),
            "region":          flow.get("region"),
            "summary":         flow.get("summary", {}),
        }

    # ---- Write -------------------------------------------------------------

    def delete_upload(self, dlp_id: str) -> Dict:
        """Delete an UPLOADED DLP — its in-memory override and persisted files
        (.flow.json + .pdf). Built-in seed flows shipped in flows/ are protected and
        cannot be deleted via the tool."""
        if dlp_id in _read_file_flows():
            return {"deleted": False, "reason": "Built-in DLP cannot be deleted."}
        flow_path = self._upload_path(dlp_id, "flow.json")
        pdf_path  = self._upload_path(dlp_id, "pdf")
        had = (dlp_id in self._overrides) or os.path.exists(flow_path) or os.path.exists(pdf_path)
        if not had:
            return {"deleted": False, "reason": "DLP not found."}
        self._overrides.pop(dlp_id, None)
        self._pdf_store.pop(dlp_id, None)
        for p in (flow_path, pdf_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        return {"deleted": True, "dlp_id": dlp_id}

    def create_upload(self, *, dlp_name: str, dlp_id: str, region: str,
                      lob: str, reviewer: str, comment: str = "",
                      pdf_nodes=None, llm_call_log=None,
                      wiring_manifest=None, dependency_manifest=None) -> Dict:
        """
        Creates a new DLP entry in the in-memory store with status='New'.
        For the PoC: clones the AUH12 flow as a template since we don't have
        real PDF parsing. The dlp_id and urn are assigned fresh.
        Returns the new flow dict.
        """
        self._seed()

        # Detect: is this a NEW VERSION of an existing DLP, or a new DLP?
        existing = self._find_by_name_or_id(dlp_name, dlp_id)
        if existing:
            # Forward the freshly-extracted graph so a re-upload REPLACES the nodes (a re-extraction
            # must not clone the stale graph — that silently discarded the new extraction, e.g. CLH27).
            return self._add_new_version(existing, reviewer=reviewer, comment=comment,
                                         pdf_nodes=pdf_nodes, llm_call_log=llm_call_log,
                                         wiring_manifest=wiring_manifest,
                                         dependency_manifest=dependency_manifest)

        # Brand new DLP — borrow ONLY the flow scaffolding (top-level shape) from a seed flow.
        # The node graph itself is NEVER inherited: if PDF extraction produced nodes we use those,
        # otherwise we install a neutral placeholder flow. This prevents an unparsed upload from
        # masquerading as the PRP10 flow (the bug where CLH14/CLH27/… all rendered PRP10's graph).
        template = _read_file_flows().get("DIN-01-400-109") or _read_file_flows().get("DIN-01-200-115") or next(iter(_read_file_flows().values()), None)
        if not template:
            raise RuntimeError("No template DLP available")

        new_id = dlp_id or f"DIN-{uuid.uuid4().hex[:10].upper()}"
        new_urn = f"{self._next_urn:04d}"
        self._next_urn += 1

        flow = copy.deepcopy(template)
        flow["urn"]               = new_urn
        flow["dlp_id"]            = new_id
        flow["dlp_name"]          = dlp_name
        flow["title"]             = dlp_name
        flow["current_version"]   = "1.0"
        flow["status"]            = "New"
        flow["reviewer"]          = reviewer
        flow["region"]            = region
        flow["lob"]               = lob
        flow["created_date"]      = _today()
        flow["effective_date"]    = _today()
        flow["preexisted_in_kb"]  = False
        flow["has_multiple_versions"] = False
        flow["versions"] = [
            {"version": "1.0", "effective_date": _today(), "policy_status": "Active",
             "preview_link": "#", "reviewer_comments": comment, "selected_for_compare": True},
        ]
        flow["audit_trail"] = [
            {"ts": _now(), "user": reviewer, "action": "Created",
             "comment": f"Uploaded as new DLP. {comment}".strip()},
        ]
        # The node graph is ALWAYS replaced — never inherited from the seed template. Use the
        # AI-extracted nodes when present; otherwise a neutral "extraction pending" placeholder.
        if pdf_nodes:
            flow["nodes"]   = pdf_nodes
            flow["summary"] = _compute_summary(pdf_nodes)
        else:
            flow["nodes"]   = _placeholder_nodes(dlp_name)
            flow["summary"] = _compute_summary(flow["nodes"])

        # Scrub seed-flow carryover so the upload never carries the template's identity/provenance.
        flow.pop("patch_log", None)
        flow["source_doc_ref"] = f"{dlp_name}.pdf"
        flow["data_model_ref"] = template.get("data_model_ref")

        flow["llm_call_log"] = llm_call_log or []
        # Extraction-pipeline artifacts (additive; harmless to consumers that ignore them).
        flow["wiring_manifest"]     = wiring_manifest or []
        flow["dependency_manifest"] = dependency_manifest or []

        self._overrides[new_id] = flow
        self._persist(flow)
        return flow

    def _add_new_version(self, existing: Dict, *, reviewer: str, comment: str,
                         pdf_nodes=None, llm_call_log=None,
                         wiring_manifest=None, dependency_manifest=None) -> Dict:
        """Bump version on an existing DLP. When a re-upload supplied freshly-extracted nodes, the new
        version REPLACES the node graph (and its extraction artifacts). A re-extraction must NOT clone
        the stale graph — doing so silently discarded the new extraction (the CLH27 islands bug)."""
        flow = copy.deepcopy(existing)
        prev_v = flow.get("current_version", "1.0")
        new_v  = _bump_minor(prev_v)
        flow["current_version"]  = new_v
        flow["status"]           = "In Progress"
        flow["reviewer"]         = reviewer
        flow["effective_date"]   = _today()
        # mark previous version inactive
        for vrec in flow.get("versions", []):
            if vrec.get("version") == prev_v:
                vrec["policy_status"] = "Inactive"
        flow.setdefault("versions", []).insert(0, {
            "version": new_v, "effective_date": _today(), "policy_status": "Active",
            "preview_link": "#", "reviewer_comments": comment or f"Re-uploaded by {reviewer}.",
            "selected_for_compare": True,
        })
        # Replace the node graph with the new extraction when present (else keep the prior nodes).
        if pdf_nodes:
            flow["nodes"]               = pdf_nodes
            flow["summary"]             = _compute_summary(pdf_nodes)
            flow["llm_call_log"]        = llm_call_log or []
            flow["wiring_manifest"]     = wiring_manifest or []
            flow["dependency_manifest"] = dependency_manifest or []
            # Drop derived analysis cloned from the OLD version — the orchestrator recomputes these.
            for stale in ("structure_analysis", "validation_summary", "rubric_validation", "processing_log"):
                flow.pop(stale, None)
        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": reviewer, "action": "Saved version",
            "comment": (f"Bumped {prev_v} -> {new_v}."
                        + (" Re-extracted node graph applied." if pdf_nodes else "")
                        + f" {comment}").strip(),
        })
        flow["has_multiple_versions"] = True
        self._overrides[flow["dlp_id"]] = flow
        self._persist(flow)
        return flow

    def _find_by_name_or_id(self, dlp_name: str, dlp_id: str) -> Optional[Dict]:
        target_name = (dlp_name or "").strip().lower()
        target_id   = (dlp_id   or "").strip()
        for f in self.merged_flows().values():
            if target_id and f.get("dlp_id") == target_id:
                return f
            existing_name = (f.get("dlp_name") or f.get("title") or "").lower()
            if target_name and existing_name.startswith(target_name.split('—')[0].strip()):
                return f
        return None

    # ---- Audit / edits -----------------------------------------------------

    def edit_node(self, dlp_id: str, node_id: str, *, field: str, value,
                  user: str, comment: str = "", edit_batch: str = "") -> Dict:
        """Apply a node-level field edit and append an audit entry.

        `edit_batch` groups the field-edits made in one Save so Undo can revert them
        together (and the Audit Trail can group them)."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)

        node = next((n for n in flow.get("nodes", []) if n["id"] == node_id), None)
        if not node:
            raise KeyError(f"node {node_id} not found")

        before = node.get(field)
        node[field] = value

        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": user, "action": "Edited",
            "node_id": node_id, "field": field,
            "before": before, "after": value, "comment": comment,
            "edit_batch": edit_batch,
        })
        # Edge edits (outputs / next) can change reachability/branching — refresh the structural
        # validation so the UI surfaces any resulting issues (e.g. a decision left under-branched).
        if field in ("outputs", "next"):
            _revalidate(flow)
        flow["status"] = "In Progress"
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def undo_node(self, dlp_id: str, node_id: str, *, user: str) -> Dict:
        """Revert the most recent not-yet-undone Save batch for a node, restoring each
        field's `before` value. Multi-level: repeated calls walk back batch by batch.
        Reload-proof — driven entirely by the persisted audit trail."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)

        node = next((n for n in flow.get("nodes", []) if n["id"] == node_id), None)
        if not node:
            raise KeyError(f"node {node_id} not found")

        audit = flow.get("audit_trail", [])
        undone = {e.get("edit_batch") for e in audit
                  if e.get("action") == "Reverted" and e.get("node_id") == node_id and e.get("edit_batch")}
        edits = [e for e in audit if e.get("action") == "Edited" and e.get("node_id") == node_id]
        if not edits:
            raise KeyError(f"no edits to undo for node {node_id}")

        # Pick the latest batch (by max ts within the batch) not already undone.
        batches: Dict[str, List[Dict]] = {}
        loose: List[Dict] = []
        for e in edits:
            b = e.get("edit_batch")
            if b:
                batches.setdefault(b, []).append(e)
            else:
                loose.append(e)
        candidates = [(bid, es) for bid, es in batches.items() if bid not in undone]
        if candidates:
            bid, batch_edits = max(candidates, key=lambda kv: max(x.get("ts", "") for x in kv[1]))
        elif loose:
            # legacy edits without a batch id — undo the single most recent one
            bid, batch_edits = "", [max(loose, key=lambda x: x.get("ts", ""))]
        else:
            raise KeyError(f"nothing left to undo for node {node_id}")

        # Restore each field's `before`, latest edit first (so the earliest before wins per field).
        reverted_fields: List[str] = []
        for e in sorted(batch_edits, key=lambda x: x.get("ts", ""), reverse=True):
            fld = e.get("field")
            if fld is None:
                continue
            node[fld] = e.get("before")
            if fld not in reverted_fields:
                reverted_fields.append(fld)

        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": user, "action": "Reverted",
            "node_id": node_id, "field": ", ".join(reverted_fields),
            "before": None, "after": None,
            "comment": f"Undo of {len(reverted_fields)} field(s): {', '.join(reverted_fields)}",
            "edit_batch": bid,
        })
        flow["status"] = "In Progress"
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def add_node(self, dlp_id: str, node: Dict, *, user: str, comment: str = "") -> Dict:
        """Add a new flow node. New nodes default to review_state='pending' (reviewer must
        accept). Recomputes the summary + structural validation, audits, and persists."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)
        node = dict(node or {})
        nid = node.get("id")
        if not nid:
            raise ValueError("node id is required")
        if any(n.get("id") == nid for n in flow.get("nodes", [])):
            raise ValueError(f"node id '{nid}' already exists")
        node.setdefault("review_state", "pending")
        flow.setdefault("nodes", []).append(node)
        flow["summary"] = _compute_summary(flow["nodes"])
        _revalidate(flow)
        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": user, "action": "Added",
            "node_id": nid, "field": "node", "before": None, "after": node,
            "comment": comment or f"Added node {nid}",
        })
        flow["status"] = "In Progress"
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def delete_node(self, dlp_id: str, node_id: str, *, user: str, comment: str = "") -> Dict:
        """Delete a flow node and strip any edges pointing to it (decision outputs targeting it
        are dropped; a `next` equal to it is cleared). Recomputes summary + validation; the
        response carries validation_summary so the UI can surface resulting structural issues."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)
        node = next((n for n in flow.get("nodes", []) if n.get("id") == node_id), None)
        if not node:
            raise KeyError(f"node {node_id} not found")
        flow["nodes"] = [n for n in flow["nodes"] if n.get("id") != node_id]
        # strip dangling references to the deleted node
        for n in flow["nodes"]:
            if n.get("next") == node_id:
                n["next"] = ""
            if n.get("outputs"):
                n["outputs"] = [o for o in n["outputs"] if o.get("target_node") != node_id]
        flow["summary"] = _compute_summary(flow["nodes"])
        _revalidate(flow)
        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": user, "action": "Deleted",
            "node_id": node_id, "field": "node", "before": node, "after": None,
            "comment": comment or f"Deleted node {node_id}",
        })
        flow["status"] = "In Progress"
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def update_meta(self, dlp_id: str, *, dlp_name: str | None = None,
                    description: str | None = None) -> Dict:
        """Update a DLP's display name and/or description, persisting the change."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)
        if dlp_name is not None:
            flow["dlp_name"] = dlp_name
            flow["title"]    = dlp_name
        if description is not None:
            flow["description"] = description
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def promote_to_kb(self, dlp_id: str, *, user: str, comment: str = "") -> Dict:
        """Move a DLP to Active state."""
        flow = self.get(dlp_id)
        if not flow:
            raise KeyError(dlp_id)
        flow = copy.deepcopy(flow)
        flow["status"] = "Active"
        flow.setdefault("audit_trail", []).append({
            "ts": _now(), "user": user, "action": "Saved to KB",
            "comment": comment or "Marked Active.",
        })
        self._overrides[dlp_id] = flow
        self._persist(flow)
        return flow

    def demo_reset(self) -> List[str]:
        """Clear all runtime uploads and hide non-PRP10 seed DLPs for a clean demo slate."""
        self._overrides.clear()
        self._pdf_store.clear()
        # Delete persisted upload files so the reset survives the next restart too.
        if os.path.isdir(_UPLOADS_DIR):
            for fn in os.listdir(_UPLOADS_DIR):
                if fn.endswith(".flow.json") or fn.endswith(".pdf"):
                    try:
                        os.remove(os.path.join(_UPLOADS_DIR, fn))
                    except OSError:
                        pass
        self._hidden_ids = {
            dlp_id for dlp_id in _read_file_flows()
            if dlp_id != _PRP10_ID
        }
        return list(self._hidden_ids)

    def store_pdf(self, dlp_id: str, data: bytes) -> None:
        self._pdf_store[dlp_id] = data
        try:
            os.makedirs(_UPLOADS_DIR, exist_ok=True)
            with open(self._upload_path(dlp_id, "pdf"), "wb") as f:
                f.write(data)
        except OSError:
            pass  # best-effort

    def get_pdf(self, dlp_id: str) -> Optional[bytes]:
        if dlp_id in self._pdf_store:
            return self._pdf_store[dlp_id]
        try:
            with open(self._upload_path(dlp_id, "pdf"), "rb") as f:
                return f.read()
        except OSError:
            return None

    def list_audit(self, dlp_id: str) -> List[Dict]:
        flow = self.get(dlp_id)
        if not flow:
            return []
        # Always return reverse-chronological for the UI
        return sorted(flow.get("audit_trail", []), key=lambda a: a.get("ts", ""), reverse=True)


# ---- Helpers -----------------------------------------------------------------

def _placeholder_nodes(dlp_name: str) -> list:
    """A neutral 3-node flow for an upload whose decision flow has not been extracted yet.

    Used when PDF extraction produced no nodes (e.g. no AI extraction available in this
    environment). It deliberately does NOT reuse the PRP10 (or any seed) node graph, so an
    unparsed upload is clearly shown as 'pending extraction' rather than masquerading as PRP10.
    """
    name = (dlp_name or "this DLP").strip()
    return [
        {"id": "start", "type": "start", "label": "Start",
         "x": 120, "y": 120, "review_state": "pending", "next": "action_extraction_pending"},
        {"id": "action_extraction_pending", "type": "action",
         "label": "Decision flow not yet extracted",
         "description": (
             f"'{name}' was uploaded, but its decision flow has not been extracted. "
             "AI extraction produced no nodes (no extraction service available in this environment, "
             "or the PDF text could not be parsed). Attach the source PDF and re-run extraction, or "
             "build the flow in the node editor. This placeholder is NOT the PRP10 flow."
         ),
         "x": 120, "y": 280, "review_state": "pending",
         "next": "end_pending_extraction", "inputs": [], "rule_ref": ""},
        {"id": "end_pending_extraction", "type": "end",
         "label": "Pending extraction",
         "description": "No flow extracted yet — awaiting PDF extraction or manual authoring.",
         "x": 120, "y": 440, "review_state": "pending"},
    ]


def _compute_summary(nodes: list) -> dict:
    """Derive summary counts from a node list. total_rules and the review-state counters
    (pending/accepted/edited/rejected) are computed over the SAME set — non-terminal
    (decision/action) nodes — so they always reconcile (pending <= total_rules, never >100%).
    start/end nodes are not reviewable 'rules' and are excluded from both."""
    typed = [n["type"] for n in nodes]
    rule_nodes = [n for n in nodes if n.get("type") not in ("start", "end")]
    # Newly extracted/added nodes default to 'pending' (reviewer must actively accept).
    states = [n.get("review_state", "pending") for n in rule_nodes]
    return {
        "total_rules":    len(rule_nodes),
        "accepted":       states.count("accepted"),
        "edited":         states.count("edited"),
        "rejected":       states.count("rejected"),
        "pending":        states.count("pending"),
        "action_nodes":   typed.count("action"),
        "decision_nodes": typed.count("decision"),
    }


def _revalidate(flow: dict) -> None:
    """Recompute structural validation onto flow['validation_summary'] (best-effort, never raises)."""
    try:
        from agents.validation_agent import ValidationAgent
        ok, issues = ValidationAgent().validate_flow(flow)
        flow["validation_summary"] = {"valid": ok, "issues": issues}
    except Exception:
        pass


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _bump_minor(version: str) -> str:
    parts = version.split(".")
    if len(parts) >= 2:
        try:
            parts[-1] = str(int(parts[-1]) + 1)
            return ".".join(parts)
        except ValueError:
            pass
    return f"{version}.1"


# Singleton
store = DlpStore()
