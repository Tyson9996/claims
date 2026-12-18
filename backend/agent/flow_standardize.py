"""
Stage S — schema & node standardization for DLP flows.

Pure, deterministic helpers (NO LLM) that give every node a canonical *signature* so that
common paths can be identified and merged, plus reachability / duplicate analysis. This is the
foundation the stitch (Stage 4) and conservative convergence-merge (Stage 5) build on.

Design rules:
- **Non-destructive by default.** `analyze_flow()` is read-only. Any future mutation (dedup /
  merge) must be suffix-aware (see `suffix_chain`) so we never merge two same-looking nodes that
  continue to different steps.
- **Additive.** Nothing here changes the node schema the engine reads; it only *derives* values.
- Safe to run on any stored flow (incl. PRP10/DUP01) without altering it.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

SCHEMA_VERSION = "1.0"

# Controlled vocabulary for action.tool — the set the engine + UI understand.
KNOWN_TOOLS = {
    "route_or_deny", "resolve_hold", "override_adjustment", "price_claim",
    "adjudicate_claim", "navigate", "note", "lookup_data",
}

# Shared subprocesses: canonical entry-id -> label/keyword patterns that name that subprocess in
# the source. Two subgraphs that both match the same key are reuse/merge candidates (Stage 3/5).
SHARED_SUBPROCESSES: Dict[str, List[str]] = {
    "shared__link_referral":   ["link a referral", "link referral", "add authorization", "add a referral", "select matching referral"],
    "shared__override_auth":   ["override an authorization", "override the authorization", "override authorization requirement", "adjudicate as in-network"],
    "shared__route_cr":        ["route a ub claim to clinical review", "route to clinical review", "clinical review pool"],
    "shared__tier23_review":   ["tier 2/3 process review", "tier 2/3 review", "set up a claim for tier", "tpn pool"],
    "shared__closing_accept":  ["click accept", "accept the claim", "finalize or exit", "accept to finalize"],
}


# ── normalization primitives ─────────────────────────────────────────────────

def normalize_code(code: Any) -> Tuple[str, ...]:
    """Split a compound outcome code ('AUH04/AUH07/AUH09/AUH16', 'CGD01/CGI03/CI482') into a
    canonical, de-duplicated, sorted tuple so duplicate-concept detection is exact."""
    if not code:
        return ()
    parts = re.split(r"[\/,;+&]| and | or ", str(code))
    return tuple(sorted({p.strip().upper() for p in parts if p.strip()}))


def _norm_text(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def node_signature(node: Dict) -> Tuple:
    """Normalized fingerprint of a node's *own* semantics (NOT its successors).
    Two nodes with the same signature are the same logical step. Excludes id / x / y /
    review_state / source so layout and provenance never affect equivalence."""
    act = node.get("action") or {}
    tool = act.get("tool", "") if isinstance(act, dict) else ""
    code = normalize_code((act.get("args") or {}).get("code")) if isinstance(act, dict) else ()
    inputs = tuple(sorted((i.get("variable") or "") for i in (node.get("inputs") or [])))
    conds = tuple(sorted((o.get("condition") or "") for o in (node.get("outputs") or [])))
    return (
        node.get("type"),
        _norm_text(node.get("label")),
        tool,
        code,
        inputs,
        conds,
        _norm_text(node.get("validation")),
    )


def out_targets(node: Dict) -> List[str]:
    """All node ids this node points to (decision outputs + action/start `next`)."""
    targets = [o["target_node"] for o in (node.get("outputs") or []) if o.get("target_node")]
    if node.get("next"):
        targets.append(node["next"])
    return targets


def shared_subprocess_key(node: Dict) -> str | None:
    """If this node's label names a known shared subprocess, return its canonical key."""
    label = _norm_text(node.get("label")) + " " + _norm_text(node.get("description"))
    for key, patterns in SHARED_SUBPROCESSES.items():
        if any(p in label for p in patterns):
            return key
    return None


# ── reachability ─────────────────────────────────────────────────────────────

def reachable_ids(nodes: List[Dict]) -> set:
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    seen: set = set()
    # Root at the ONE real entry (id 'start'). Scenario subgraphs can leave behind their own
    # type:'start' nodes; rooting at every start-type node would falsely count those islands as
    # reachable (the 281-vs-79 over-report). Fall back to type:'start' only if there is no 'start' id.
    stack = [nid for nid in ("start",) if nid in by_id]
    if not stack:
        stack = [n["id"] for n in nodes if n.get("type") == "start" and n.get("id")]
    while stack:
        nid = stack.pop()
        if nid in seen or nid not in by_id:
            continue
        seen.add(nid)
        for t in out_targets(by_id[nid]):
            if t not in seen:
                stack.append(t)
    return seen


def suffix_chain(nodes_by_id: Dict[str, Dict], start_id: str, max_depth: int = 200) -> Tuple:
    """Signature-chain of the *linear* tail beginning at start_id (follows a single `next`/
    sole-output spine). Used by Stage 5 to merge two branches ONLY when their whole downstream
    suffix is identical — never when an intervening step differs. Stops at the first node with
    branching (>1 outgoing) or a revisit."""
    chain: List[Tuple] = []
    seen: set = set()
    cur = start_id
    depth = 0
    while cur and cur in nodes_by_id and cur not in seen and depth < max_depth:
        seen.add(cur)
        node = nodes_by_id[cur]
        chain.append(node_signature(node))
        targets = out_targets(node)
        if len(targets) != 1:
            break          # convergence merge only applies to single-successor tails
        cur = targets[0]
        depth += 1
    return tuple(chain)


# ── read-only analysis ─────────────────────────────────────────────────────────

def analyze_flow(nodes: List[Dict]) -> Dict:
    """Quantify the structural health of a flow: reachability, duplicate-signature groups, and
    duplicated shared subprocesses. Read-only."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    reached = reachable_ids(nodes)
    unreachable = sorted(nid for nid in by_id if nid not in reached)

    sig_groups: Dict[Tuple, List[str]] = {}
    for n in nodes:
        if n.get("id"):
            sig_groups.setdefault(node_signature(n), []).append(n["id"])
    dup_groups = {f"sig#{i}": ids for i, (_, ids) in enumerate(sig_groups.items()) if len(ids) > 1}

    shared_dups: Dict[str, List[str]] = {}
    for n in nodes:
        key = shared_subprocess_key(n)
        if key:
            shared_dups.setdefault(key, []).append(n["id"])
    shared_dups = {k: v for k, v in shared_dups.items() if len(v) > 1}

    return {
        "total_nodes":       len(by_id),
        "reachable":         len(reached),
        "unreachable_count": len(unreachable),
        "unreachable_ids":   unreachable,
        "duplicate_signature_groups": len(dup_groups),
        "duplicate_node_total":       sum(len(v) - 1 for v in dup_groups.values()),
        "duplicate_groups":  dup_groups,
        "shared_subprocess_duplication": {k: len(v) for k, v in shared_dups.items()},
    }


# ── Stage 5: conservative convergence merge + prune ─────────────────────────────

def _linear_terminal_chain(nodes_by_id: Dict[str, Dict], start_id: str,
                           max_depth: int = 400) -> Tuple[bool, Tuple]:
    """If `start_id` follows a strictly LINEAR spine (every node has exactly one successor) to a
    TERMINAL (an end node / node with no outgoing edge), return (True, signature-chain). Otherwise
    (False, ()). Decisions and any node that eventually branches before terminating make the whole
    tail non-mergeable — so this can never collapse two steps that route differently."""
    chain: List[Tuple] = []
    seen: set = set()
    cur = start_id
    depth = 0
    while cur and cur in nodes_by_id and cur not in seen and depth < max_depth:
        seen.add(cur)
        node = nodes_by_id[cur]
        chain.append(node_signature(node))
        targets = out_targets(node)
        if len(targets) == 0:
            return True, tuple(chain)        # reached a terminal — mergeable
        if len(targets) != 1:
            return False, ()                 # branch — NOT a linear tail, never merge
        cur = targets[0]
        depth += 1
    return False, ()                          # loop / dangling — not mergeable


def prune_unreachable(nodes: List[Dict]) -> Tuple[List[Dict], int]:
    """Drop nodes not reachable from any start. Safe: nothing reachable can reference them."""
    reached = reachable_ids(nodes)
    kept = [n for n in nodes if n.get("id") in reached]
    return kept, len(nodes) - len(kept)


def _repoint(nodes: List[Dict], remap: Dict[str, str]) -> None:
    for n in nodes:
        for o in (n.get("outputs") or []):
            if o.get("target_node") in remap:
                o["target_node"] = remap[o["target_node"]]
        if n.get("next") in remap:
            n["next"] = remap[n["next"]]


def _indeg(nodes: List[Dict]) -> Dict[str, int]:
    deg = {n["id"]: 0 for n in nodes if n.get("id")}
    for n in nodes:
        for t in out_targets(n):
            if t in deg:
                deg[t] += 1
    return deg


def merge_convergent_tails(nodes: List[Dict], prune: bool = True) -> Tuple[List[Dict], Dict]:
    """Collapse duplicate **linear-terminal tails** (e.g. repeated `…→resolve→adjudicate→accept→end`
    closings and duplicate end nodes) into one shared tail.

    SAFETY (the 'solid check'): two nodes merge ONLY when their *entire* downstream suffix is an
    identical signature-chain ending at a terminal. Any differing intervening step/warning/code, or
    any branch in the tail, makes the chains differ (or marks the tail non-linear) ⇒ no merge.
    Decisions are never merged (they branch). Deterministic; never touches routing logic.

    `prune=True` drops what the merge orphans (standalone use). `prune=False` only repoints (the
    assembly stage does a *selective* prune that preserves pre-existing islands' content)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    indeg = _indeg(nodes)
    groups: Dict[Tuple, List[str]] = {}
    for n in nodes:
        nid = n.get("id")
        if not nid or n.get("type") == "start":
            continue
        ok, chain = _linear_terminal_chain(by_id, nid)
        if ok:
            groups.setdefault(chain, []).append(nid)

    remap: Dict[str, str] = {}
    for ids in groups.values():
        if len(ids) < 2:
            continue
        survivor = sorted(ids, key=lambda i: (-indeg.get(i, 0), i))[0]   # most-referenced, stable
        for i in ids:
            if i != survivor:
                remap[i] = survivor
    if not remap:
        return nodes, {"merged": 0, "pruned": 0}

    _repoint(nodes, remap)
    if prune:
        kept, pruned = prune_unreachable(nodes)
        return kept, {"merged": len(remap), "pruned": pruned}
    return nodes, {"merged": len(remap), "pruned": 0}


def dedup_identical_nodes(nodes: List[Dict]) -> Tuple[List[Dict], Dict]:
    """Collapse nodes that are fully behaviorally identical — same signature AND the same set of
    successors — into one, repointing references. Safe because identical successors means identical
    downstream behavior (this even collapses two identical decisions that route the same way).
    Decisions whose branches differ have different successor sets ⇒ never merged."""
    indeg = _indeg(nodes)
    groups: Dict[Tuple, List[str]] = {}
    for n in nodes:
        nid = n.get("id")
        if not nid or n.get("type") == "start":
            continue
        key = (node_signature(n), tuple(sorted(out_targets(n))))
        groups.setdefault(key, []).append(nid)

    remap: Dict[str, str] = {}
    for ids in groups.values():
        if len(ids) < 2:
            continue
        survivor = sorted(ids, key=lambda i: (-indeg.get(i, 0), i))[0]
        for i in ids:
            if i != survivor:
                remap[i] = survivor
    if not remap:
        return nodes, {"merged": 0}
    _repoint(nodes, remap)
    kept = [n for n in nodes if n.get("id") not in remap]
    return kept, {"merged": len(remap)}


def normalize_single_start(nodes: List[Dict]) -> Tuple[List[Dict], int]:
    """Fix 1 — there must be exactly ONE start. The mapped pipeline's per-scenario fills each return
    their own `type:"start"` node (splice renames its id to the scenario entry but leaves the type),
    so a flow ends up with many 'starts' — which both mis-feeds reachability and is semantically wrong
    (a scenario entry is not a flow start). Keep the canonical start (id 'start', else the first), and
    convert every other start into a normal entry node (decision if it has outputs, else a passthrough
    action) — its id and edges are untouched, so router→entry wiring still lands. Returns (nodes, converted)."""
    starts = [n for n in nodes if n.get("type") == "start"]
    if len(starts) <= 1:
        return nodes, 0
    canonical = next((n for n in starts if n.get("id") == "start"), starts[0])
    converted = 0
    for n in starts:
        if n is canonical:
            continue
        if n.get("outputs"):
            n["type"] = "decision"
        else:
            n["type"] = "action"
            n.setdefault("action", {"tool": "note", "args": {"action": "continue"}})
        n.setdefault("metadata", {})["was_start"] = True
        converted += 1
    return nodes, converted


def _exits_of(member_nodes: List[Dict], by_id: Dict[str, Dict]) -> List[Dict]:
    """A unit's open EXITS: its member nodes that are not `end` and have no live outgoing edge — the
    loose ends that still need to converge somewhere. Real `end` nodes are left alone (genuine
    separate endpoints)."""
    res = []
    for n in member_nodes:
        if n.get("type") == "end":
            continue
        if not [t for t in out_targets(n) if t in by_id]:
            res.append(n)
    return res


def _can_take_edge(node: Dict, by_id: Dict[str, Dict]) -> bool:
    t = node.get("type")
    if t == "end":
        return False
    if t == "decision":
        return True                                   # can gain an additional branch
    return not [x for x in out_targets(node) if x in by_id]   # linear node with a free `next`


def _connect(a_node: Dict, b_id: str, by_id: Dict[str, Dict], condition: str = "Continue") -> bool:
    """Add edge a→b without disturbing an existing live edge. Returns True if an edge was added."""
    if b_id not in by_id or a_node.get("id") == b_id:
        return False
    if a_node.get("type") == "decision":
        outs = a_node.setdefault("outputs", [])
        if not any(o.get("target_node") == b_id for o in outs):
            outs.append({"condition": condition, "target_node": b_id, "label": condition})
            return True
        return False
    if not [t for t in out_targets(a_node) if t in by_id]:
        a_node["next"] = b_id
        return True
    return False


def _members_by_unit(nodes: List[Dict]) -> Dict[str, List[Dict]]:
    members: Dict[str, List[Dict]] = {}
    for n in nodes:
        u = (n.get("metadata") or {}).get("_unit")
        if u:
            members.setdefault(u, []).append(n)
    return members


def _attach_remaining_islands(nodes: List[Dict], closing_target: Optional[str] = None) -> Tuple[List[Dict], Dict]:
    """Deterministic connectivity guarantee with NO generic hub. For each still-unreachable
    component, identify the RIGHT STARTING NODE by DOCUMENT ORDER — its entry is attached to the
    nearest preceding reachable node that can take an edge — and route its loose ends to the
    converging close (or, when there is none, to a dedicated end = a genuine separate endpoint).
    Returns (nodes, stats)."""
    new_nodes = list(nodes)
    order = {n.get("id"): i for i, n in enumerate(new_nodes)}

    def sk(nid, by):
        return (by[nid].get("metadata", {}).get("_section_index", 999), order.get(nid, 999))

    attached = 0
    for _ in range(1000):                                  # bounded; each pass attaches one component
        by_id = {n["id"]: n for n in new_nodes if n.get("id")}
        if "start" not in by_id and not any(n.get("type") == "start" for n in new_nodes):
            break
        reached = reachable_ids(new_nodes)
        islands = [nid for nid in by_id if nid not in reached]
        if not islands:
            break
        inb = {i: 0 for i in islands}
        for i in islands:
            for t in out_targets(by_id[i]):
                if t in inb:
                    inb[t] += 1
        entries = [i for i in islands if inb[i] == 0] or islands
        entry = min(entries, key=lambda i: sk(i, by_id))   # earliest island by document order
        reach_sorted = sorted((r for r in reached if r in by_id), key=lambda r: sk(r, by_id))
        anchor = next((r for r in reversed(reach_sorted)
                       if sk(r, by_id) <= sk(entry, by_id) and _can_take_edge(by_id[r], by_id)), None)
        if anchor is None:
            anchor = next((r for r in reversed(reach_sorted) if _can_take_edge(by_id[r], by_id)), None)
        if anchor is None or not _connect(by_id[anchor], entry, by_id, condition="Continue (by document order)"):
            break
        attached += 1

    converged = 0
    by_id = {n["id"]: n for n in new_nodes if n.get("id")}
    if closing_target and closing_target in by_id:        # converge loose ends to the real close
        for n in new_nodes:
            if n.get("id") == closing_target or n.get("type") == "end":
                continue
            if not [t for t in out_targets(n) if t in by_id]:
                if _connect(n, closing_target, by_id):
                    converged += 1
    return new_nodes, {"islands_attached": attached, "loose_ends_converged": converged}


def restitch_from_map(nodes: List[Dict], doc_map: Dict, attach_islands: bool = True) -> Tuple[List[Dict], Dict]:
    """Map-driven connectivity (replaces the generic 'unrouted' hub). Re-applies the map's DECLARED
    top-level edges onto the actual filled nodes so each segment attaches to its RIGHT starting node
    and its loose ends converge to the RIGHT close:
      - start → start_target;
      - each branch-target scenario reachable from its router (attach.router_id + condition);
      - each scenario's open exits → its declared `next` (router / scenario / closing);
      - each shared subprocess's open exits → the closing.
    Uses node provenance (metadata._unit, set during splice) to find a unit's exits. Anything the map
    left undeclared is attached by document order (`_attach_remaining_islands`). Real `end` nodes stay
    as genuine separate endpoints. Guarantees reachable == total. Returns (nodes, stats)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    scenarios = doc_map.get("scenarios") or []
    shared    = doc_map.get("shared_subprocesses") or []
    closing   = doc_map.get("closing_target")
    start_target = doc_map.get("start_target")
    members = _members_by_unit(nodes)

    def umem(uid):
        return members.get(uid) or ([by_id[uid]] if uid in by_id else [])

    stats = {"router_branches_added": 0, "exits_routed": 0}

    start = by_id.get("start")
    if start and start_target in by_id:
        start["next"] = start_target

    # RIGHT STARTING NODE for branch-target scenarios: ensure the router→scenario edge exists.
    for s in scenarios:
        at = s.get("attach") or {}
        rid, cond, sid = at.get("router_id"), at.get("condition"), s.get("id")
        if rid in by_id and sid in by_id:
            outs = by_id[rid].setdefault("outputs", [])
            if not any(o.get("target_node") == sid for o in outs):
                outs.append({"condition": cond or "match", "target_node": sid, "label": cond or "match"})
                stats["router_branches_added"] += 1

    # RIGHT CONVERGING END: each scenario's open exits → its declared next (or the closing).
    for s in scenarios:
        nxt = s.get("next") or closing
        if nxt in by_id:
            for ex in _exits_of(umem(s.get("id")), by_id):
                if _connect(ex, nxt, by_id):
                    stats["exits_routed"] += 1

    # Shared subprocesses return to the close after running.
    for sp in shared:
        if closing in by_id:
            for ex in _exits_of(umem(sp.get("id")), by_id):
                if _connect(ex, closing, by_id):
                    stats["exits_routed"] += 1

    # Document-order island attachment is the LAST-RESORT net. The mapped pipeline now resolves any
    # residual island FAITHFULLY (source-fit) BEFORE this runs, so pass attach_islands=False there and
    # only fall back to document order for whatever faithful resolution couldn't place.
    if attach_islands:
        nodes, fb = _attach_remaining_islands(nodes, closing if closing in by_id else None)
        stats.update(fb)
    else:
        stats["islands_attached"] = 0
    return nodes, stats


def reconcile_connectivity(nodes: List[Dict]) -> Tuple[List[Dict], Dict]:
    """No-map connectivity guarantee (used by `assemble` for the legacy path and as the final net):
    attach any island by document order and converge loose ends — no generic hub. The mapped pipeline
    has already run `restitch_from_map`, so this is usually a no-op there."""
    closing = next((n["id"] for n in nodes
                    if (n.get("metadata") or {}).get("kind") == "shared_subprocess"
                    and any(k in (n.get("id", "") + " " + (n.get("label") or "")).lower()
                            for k in ("clos", "accept", "wrap"))), None)
    nodes, stats = _attach_remaining_islands(nodes, closing)
    return nodes, {"attached": stats.get("islands_attached", 0), **stats}


def chain_subsections(nodes: List[Dict], ordered_entry_ids: List[str]) -> Tuple[List[Dict], int]:
    """FOOLPROOF ORDERED STITCH for a decomposed big scenario. Each sub-section's nodes are tagged
    `metadata._subsec` = its 0-based order. Connect every sub-section K's OPEN EXITS (its non-end nodes
    with no live outgoing edge) to sub-section K+1's ENTRY id — so the procedure flows step-by-step in
    DOCUMENT ORDER, deterministically, instead of relying on island-repair guessing. The LAST
    sub-section's exits are left open (the scenario-level restitch converges them to its declared
    next/closing). Returns (nodes, edges_added)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    seg: Dict[int, List[Dict]] = {}
    for n in nodes:
        k = (n.get("metadata") or {}).get("_subsec")
        if isinstance(k, int):
            seg.setdefault(k, []).append(n)
    added = 0
    for k in sorted(seg):
        nxt = ordered_entry_ids[k + 1] if k + 1 < len(ordered_entry_ids) else None
        if not nxt or nxt not in by_id:
            continue
        for ex in _exits_of(seg[k], by_id):
            if _connect(ex, nxt, by_id, condition="Continue"):
                added += 1
    return nodes, added


def validate_flow(nodes: List[Dict]) -> Dict:
    """Hard structural validator — SURFACES every defect so nothing hides. Returns a report with
    `errors` (must-fix structural breakage) and `warnings` (suspicious but possibly legitimate):
      ERRORS  : multiple/zero starts; dangling edges; unreachable islands.
      WARNINGS: 'document order' fallback edges still present (stitch had to guess — decomposition
                should have made these unnecessary); decisions with <2 live branches; non-end nodes
                with no outgoing edge."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    errors: List[str] = []
    warnings: List[str] = []

    starts = [n for n in nodes if n.get("type") == "start"]
    if len(starts) != 1:
        errors.append(f"{len(starts)} start node(s) (expected exactly 1)")

    dangling = [(n.get("id"), t) for n in nodes for t in out_targets(n) if t and t not in by_id]
    if dangling:
        errors.append(f"{len(dangling)} dangling edge(s) -> "
                      + ", ".join(f"{a}->{b}" for a, b in dangling[:5]) + ("…" if len(dangling) > 5 else ""))

    reached = reachable_ids(nodes)
    islands = [n.get("id") for n in nodes if n.get("id") and n.get("id") not in reached]
    if islands:
        errors.append(f"{len(islands)} unreachable node(s): "
                      + ", ".join(islands[:6]) + ("…" if len(islands) > 6 else ""))

    synthetic = sum(1 for n in nodes for o in (n.get("outputs") or [])
                    if "document order" in (o.get("condition") or "").lower())
    if synthetic:
        warnings.append(f"{synthetic} 'document order' fallback edge(s) (stitch guessed a connection)")

    thin = [n.get("id") for n in nodes if n.get("type") == "decision"
            and len({o.get("target_node") for o in (n.get("outputs") or []) if o.get("target_node") in by_id}) < 2]
    if thin:
        warnings.append(f"{len(thin)} decision(s) with <2 live branches")

    loose = [n.get("id") for n in nodes
             if n.get("type") in ("action", "start") and not [t for t in out_targets(n) if t in by_id]]
    if loose:
        warnings.append(f"{len(loose)} non-end node(s) with no outgoing edge")

    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "nodes": len(nodes), "reachable": len(reached), "islands": len(islands),
            "dangling": len(dangling), "synthetic_edges": synthetic}


# ── Pre-check gates + correct continuation (Task-boundary update) ────────────────

def _slug(s: Any, prefix: str = "") -> str:
    base = re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")[:46] or "x"
    return f"{prefix}{base}"


def ensure_else_continuation(nodes: List[Dict]) -> Tuple[List[Dict], int]:
    """WRONG-PATH FIX: a decision's not-applicable/else branch must CONTINUE the flow (to the next step),
    never dangle or dead-end (the CLH27 'deny not applicable → wrong path' bug). For each decision:
    (1) repoint any DANGLING output to the next step in the same unit; (2) if it has fewer than 2 live
    branches, add an explicit 'No / not applicable' → next step. 'Next step' = the next node in array
    order within the same `_unit`. Returns (nodes, repaired)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    order = {n.get("id"): i for i, n in enumerate(nodes)}
    repaired = 0
    for n in nodes:
        if n.get("type") != "decision" or not n.get("id"):
            continue
        unit = (n.get("metadata") or {}).get("_unit")
        live = {o.get("target_node") for o in (n.get("outputs") or []) if o.get("target_node") in by_id}
        nxt = next((m.get("id") for m in nodes
                    if order.get(m.get("id"), -1) > order.get(n["id"], 10 ** 18)
                    and (m.get("metadata") or {}).get("_unit") == unit
                    and m.get("type") not in ("start",)
                    and m.get("id") not in live and m.get("id") != n["id"]), None)
        for o in (n.get("outputs") or []):
            if o.get("target_node") not in by_id and nxt:
                o["target_node"] = nxt; repaired += 1
        live = {o.get("target_node") for o in (n.get("outputs") or []) if o.get("target_node") in by_id}
        if len(live) < 2 and nxt and nxt not in live:
            n.setdefault("outputs", []).append(
                {"condition": "No / not applicable", "target_node": nxt, "label": "No"})
            repaired += 1
    return nodes, repaired


def resolve_references(nodes: List[Dict], task_entries: Dict[str, str]) -> Tuple[List[Dict], int]:
    """WANDER-OFF FIX: when a node says 'continue to <task X>' but its edge dangles/points nowhere live,
    repoint it to task X's entry id. `task_entries` = {normalized title (or [CODE]): entry_id}. Returns
    (nodes, resolved)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    ent = {_norm_text(k): v for k, v in (task_entries or {}).items() if v in by_id}
    resolved = 0
    for n in nodes:
        m = re.search(r"continue (?:to|with)\s+(.+)", _norm_text(n.get("label")) + " " + _norm_text(n.get("description")))
        if not m:
            continue
        ref = m.group(1)[:90]
        target = next((eid for title, eid in ent.items() if title and (title in ref or ref in title)), None)
        if not target or target == n.get("id"):
            continue
        if [t for t in out_targets(n) if t in by_id]:        # already wired live — leave it
            continue
        if n.get("type") == "decision":
            n.setdefault("outputs", []).append({"condition": "continue", "target_node": target, "label": "continue"})
        else:
            n["next"] = target
        resolved += 1
    return nodes, resolved


def build_precheck_chain(prechecks: List[Dict], first_task_id: Optional[str],
                         task_entries: Optional[Dict[str, str]] = None) -> Tuple[List[Dict], Optional[str]]:
    """Build the flow ENTRY as an ordered chain of gates from classified pre-checks (Fix 3). Each gate's
    MATCHING branch routes/ends; its ELSE branch continues to the NEXT pre-check; the chain tail → the
    first task. `downstream_conditional` pre-checks are NOT placed here (injected downstream). Returns
    (chain_nodes, head_id) — head_id is the new start_target (or first_task_id if no gates)."""
    task_entries = task_entries or {}
    chain: List[Dict] = []
    entry_nodes: List[Dict] = []          # the node each pre-check enters at, in order
    extra: List[Dict] = []                # route/resolve end nodes

    for i, pc in enumerate(prechecks or []):
        typ = (pc.get("type") or "").lower()
        cond = pc.get("condition") or pc.get("label") or "applies"
        base = _slug(pc.get("label") or pc.get("condition") or f"precheck_{i}", "gate_")
        nid = f"{base}_{i}"
        meta = {"precheck": True, "precheck_type": typ}
        if typ in ("route", "resolve_end"):
            end_id = _slug(pc.get("label") or cond, "end_precheck_") + f"_{i}"
            extra.append({"id": end_id, "type": "end",
                          "label": ("Route out / handoff" if typ == "route" else "Resolved & exit") + f": {cond[:40]}",
                          "metadata": dict(meta), "review_state": "pending"})
            node = {"id": nid, "type": "decision", "label": (pc.get("label") or cond)[:120],
                    "inputs": [], "outputs": [{"condition": cond[:60], "target_node": end_id, "label": "Yes"}],
                    "metadata": meta, "review_state": "pending"}
        elif typ == "path_select":
            node = {"id": nid, "type": "decision", "label": (pc.get("label") or cond)[:120],
                    "inputs": [], "outputs": [], "metadata": meta, "review_state": "pending"}
            for tgt in (pc.get("targets") or []):
                eid = task_entries.get(_norm_text(tgt))
                if eid:
                    node["outputs"].append({"condition": str(tgt)[:60], "target_node": eid, "label": str(tgt)[:40]})
        else:   # note_continue / add_continue / unknown → a pass-through action
            node = {"id": nid, "type": "action", "label": (pc.get("label") or cond)[:120],
                    "action": {"tool": "note", "args": {"action": pc.get("add_code") and "add" or "note",
                                                        "code": pc.get("add_code") or "", "reason": cond[:80]}},
                    "inputs": [], "metadata": meta, "review_state": "pending"}
        chain.append(node)
        entry_nodes.append(node)
        if extra and extra[-1]["metadata"].get("precheck_type") == typ and typ in ("route", "resolve_end"):
            chain.append(extra[-1])

    # link each gate's ELSE/continue → the next pre-check; tail → first task
    for idx, node in enumerate(entry_nodes):
        cont = entry_nodes[idx + 1]["id"] if idx + 1 < len(entry_nodes) else first_task_id
        if not cont:
            continue
        if node.get("type") == "decision":
            if not any(o.get("target_node") == cont for o in node["outputs"]):
                node["outputs"].append({"condition": "No / not applicable", "target_node": cont, "label": "No"})
        else:
            node["next"] = cont
    head = entry_nodes[0]["id"] if entry_nodes else first_task_id
    return chain, head


def inject_downstream_guard(nodes: List[Dict], step_id: str, guard: Dict) -> Tuple[List[Dict], bool]:
    """Insert a `downstream_conditional` pre-check as a guard BEFORE `step_id`: a decision whose 'matters'
    branch does the guard action then continues to `step_id`, and whose else → `step_id`. Repoints
    existing edges that pointed at `step_id` to the new guard. Returns (nodes, inserted)."""
    by_id = {n["id"]: n for n in nodes if n.get("id")}
    if step_id not in by_id:
        return nodes, False
    gid = _slug(guard.get("label") or "guard", "guard_") + f"_{step_id[:20]}"
    if gid in by_id:
        return nodes, False
    gnode = {"id": gid, "type": "decision", "label": (guard.get("label") or "Pre-check")[:120],
             "inputs": [], "metadata": {"precheck": True, "precheck_type": "downstream_conditional"},
             "outputs": [{"condition": (guard.get("condition") or "applies")[:60], "target_node": step_id, "label": "Yes"},
                         {"condition": "No / not applicable", "target_node": step_id, "label": "No"}],
             "review_state": "pending"}
    for n in nodes:                          # redirect inbound edges of step_id to the guard
        if n.get("id") == gid:
            continue
        for o in (n.get("outputs") or []):
            if o.get("target_node") == step_id:
                o["target_node"] = gid
        if n.get("next") == step_id:
            n["next"] = gid
    return nodes + [gnode], True


def repair_connectivity(flow: Dict, doc_map: Optional[Dict] = None) -> Dict:
    """One-shot connectivity repair for an ALREADY-stored flow (targeted CLH27 fix — no re-extract):
    single-start normalization → map-driven re-stitch if a doc_map is supplied, else document-order
    attachment → recomputed structure_analysis. Mutates and returns the flow. Deterministic."""
    nodes = flow.get("nodes") or []
    nodes, converted = normalize_single_start(nodes)
    if doc_map:
        nodes, rec = restitch_from_map(nodes, doc_map)
    else:
        nodes, rec = reconcile_connectivity(nodes)
    flow["nodes"] = nodes
    flow["structure_analysis"] = analyze_flow(nodes)
    flow["_connectivity_repair"] = {"starts_normalized": converted, **rec}
    return flow


def assemble(nodes: List[Dict]) -> Tuple[List[Dict], Dict]:
    """Deterministic, fail-proof clean-up run after extraction+enrichment, before store:
    dedup identical nodes → merge identical closing tails → drop ONLY the orphans that created
    (pre-existing islands' content is preserved, never mis-wired, never silently dropped).
    Returns (nodes, stats) including before/after reachability + duplicate counts."""
    # One canonical start first (so reachability/dedup see the true entry, not scenario sub-starts).
    nodes, starts_fixed = normalize_single_start(nodes)
    # Wrong-path fix: every decision's not-applicable/else branch must CONTINUE (next step), never dangle.
    nodes, else_fixed = ensure_else_continuation(nodes)
    before = analyze_flow(nodes)
    reach_before = reachable_ids(nodes)

    nodes, d1 = dedup_identical_nodes(nodes)
    nodes, d2 = merge_convergent_tails(nodes, prune=False)

    # Selective prune: remove nodes that became unreachable *because of* dedup/merge (were
    # reachable before, not now). Pre-existing islands (unreachable before) are KEPT as content.
    reach_after = reachable_ids(nodes)
    kept = [n for n in nodes
            if n.get("id") in reach_after or n.get("id") not in reach_before]
    orphans = len(nodes) - len(kept)

    # Reconcile: attach any remaining island by document order (no hub) so reachable == total.
    kept, rec = reconcile_connectivity(kept)

    after = analyze_flow(kept)
    return kept, {
        "dedup_merged":    d1["merged"],
        "tail_merged":     d2["merged"],
        "starts_normalized": starts_fixed,
        "else_continuations_fixed": else_fixed,
        "islands_attached":  rec.get("attached", 0),
        "orphans_dropped": orphans,
        "before": {"nodes": before["total_nodes"], "reachable": before["reachable"],
                   "unreachable": before["unreachable_count"],
                   "dup_groups": before["duplicate_signature_groups"]},
        "after":  {"nodes": after["total_nodes"], "reachable": after["reachable"],
                   "unreachable": after["unreachable_count"],
                   "dup_groups": after["duplicate_signature_groups"]},
    }


def stamp_standardization(flow: Dict) -> Dict:
    """Stage 6 — write the schema version + derived normalization onto a flow so the schema is
    self-describing and common-path detection is machine-readable. ADDITIVE & non-destructive:
    only sets `flow['schema_version']` and, per node, `metadata.normalized_code` /
    `metadata.signature` (never rewrites ids, labels, inputs, or wiring). Safe on any flow."""
    if not isinstance(flow, dict):
        return flow
    flow["schema_version"] = SCHEMA_VERSION
    for n in (flow.get("nodes") or []):
        if not isinstance(n, dict):
            continue
        act = n.get("action") or {}
        code = (act.get("args") or {}).get("code") if isinstance(act, dict) else None
        nc = normalize_code(code)
        meta = n.setdefault("metadata", {})
        if nc:
            meta["normalized_code"] = list(nc)
        meta["signature"] = "|".join(str(x) for x in node_signature(n))
    return flow


# ── Stage 1: deterministic backbone + stub-fill (declared-id pipeline) ───────────

def build_backbone(doc_map: Dict) -> List[Dict]:
    """Deterministically build a CONNECTED skeleton from a document map, FAITHFUL to the document's
    top-level order (NOT a forced router-first shape):

    - one `start`, one decision per router (branches → scenario ids), a `_stub` per scenario + shared.
    - The SPINE is the routers + any scenarios not already a router branch target, in DOCUMENT order
      (`section_index`); start → first spine unit; each unit falls through to the next (a router gets a
      'no match / continue' else-branch, a linear unit gets `next`); the last spine unit → the declared
      `closing_target`. The spine is wired on the routers/start (which are NOT stubs), so those edges
      SURVIVE the per-scenario fills (a fill replaces a stub but never a router) — that is what makes
      every router reachable, fixing the orphaned-router islands. Router→scenario branch edges also
      survive (incoming to the filled entry). Anything still unreachable after fills (e.g. a scenario
      whose filled body doesn't route onward, or an unreferenced shared subprocess) is caught by
      `reconcile_connectivity` in `assemble`."""
    routers   = doc_map.get("routers") or []
    scenarios = doc_map.get("scenarios") or []
    shared    = doc_map.get("shared_subprocesses") or []
    closing_target = doc_map.get("closing_target")

    def _si(u):                                          # document order key (earliest mention)
        idxs = [i for i in (u.get("section_indices") or []) if isinstance(i, int)]
        if isinstance(u.get("section_index"), int):
            idxs.append(u["section_index"])
        return min(idxs) if idxs else 999

    nodes: List[Dict] = [{"id": "start", "type": "start", "label": "Start", "next": None}]
    for r in routers:
        nodes.append({
            "id": r["id"], "type": "decision", "label": r.get("label") or r["id"],
            "inputs": ([{"variable": r["input"], "data_model_variable": r["input"],
                         "data_model_source": f"claim.{r['input']}"}] if r.get("input") else []),
            "outputs": [{"condition": b.get("condition", ""), "target_node": b.get("scenario_id"),
                         "label": b.get("condition", "")}
                        for b in (r.get("branches") or []) if b.get("scenario_id")],
            "metadata": {"role": "router", "_section_index": _si(r)},
        })
    for s in scenarios:
        # next = map-declared only (no blanket closing default — that would short-circuit the spine
        # past the routers; the spine `_link` below owns the fall-through, last unit → closing).
        nodes.append({"id": s["id"], "type": s.get("node_type", "action"),
                      "label": s.get("title") or s["id"], "next": s.get("next"),
                      "metadata": {"_stub": True, "kind": s.get("kind", "scenario"),
                                   "_section_index": _si(s)}})
    for sp in shared:
        nodes.append({"id": sp["id"], "type": sp.get("node_type", "action"),
                      "label": sp.get("title") or sp["id"], "next": sp.get("next"),
                      "metadata": {"_stub": True, "kind": "shared_subprocess",
                                   "_section_index": _si(sp)}})
    by_id = {n["id"]: n for n in nodes}

    # scenarios already reached as a router branch target are alternatives (reached via the router),
    # not spine; shared subprocesses are reached from scenario bodies, not the spine.
    targeted = {b.get("scenario_id") for r in routers for b in (r.get("branches") or [])
                if b.get("scenario_id")}
    shared_ids = {sp["id"] for sp in shared}

    def _key(i):
        return (by_id[i].get("metadata", {}).get("_section_index", 999), i)

    # Keep the routers CONTIGUOUS (so router→router fall-through edges all survive the fills, since
    # routers are never stubs), then any non-targeted scenarios. Honour a declared entry first — if
    # it's a common opening, start → opening, with the router chain right after it.
    router_ids = sorted((r["id"] for r in routers if r["id"] in by_id), key=_key)
    extra_scn  = sorted((s["id"] for s in scenarios
                         if s["id"] not in targeted and s["id"] in by_id and s["id"] not in shared_ids),
                        key=_key)
    spine = router_ids + extra_scn
    st = doc_map.get("start_target")
    if st in spine:
        spine = [st] + [i for i in spine if i != st]
    elif st in by_id and st not in shared_ids:
        spine = [st] + spine

    def _link(a_id: str, b_id: str) -> None:
        a = by_id[a_id]
        if a.get("type") == "decision":
            outs = a.setdefault("outputs", [])
            if not any(o.get("target_node") == b_id for o in outs):
                outs.append({"condition": "No match / continue", "target_node": b_id, "label": "No match"})
        else:
            if not a.get("next"):
                a["next"] = b_id

    if spine:
        nodes[0]["next"] = spine[0]
        for a_id, b_id in zip(spine, spine[1:]):
            _link(a_id, b_id)
        if closing_target and closing_target in by_id:
            _link(spine[-1], closing_target)
    else:
        nodes[0]["next"] = (scenarios[0]["id"] if scenarios else None)
    return nodes


def splice_subgraph(nodes: List[Dict], entry_id: str, subgraph: List[Dict]) -> List[Dict]:
    """Replace the `_stub` node `entry_id` with an extracted subgraph. Fail-proof: if no returned
    node carries `entry_id`, the FIRST returned node is forced to that id so the router→entry edge
    always lands (never a dangling branch / island). Other returned nodes are appended; id
    collisions with existing nodes are left for `assemble()`/dedup to reconcile."""
    sub = [dict(n) for n in (subgraph or []) if isinstance(n, dict) and n.get("id")]
    if not sub:
        return nodes                                   # keep the stub; nothing returned
    if not any(n["id"] == entry_id for n in sub):
        sub[0]["id"] = entry_id                         # force the entry id onto the first node
    # Tag provenance so restitch_from_map can find THIS unit's exits and converge them correctly.
    for n in sub:
        n.setdefault("metadata", {})["_unit"] = entry_id
    sub_ids = {n["id"] for n in sub}
    result = [n for n in nodes if not (n.get("id") == entry_id)]   # drop the stub
    # also drop any existing node an id in sub replaces (the filled entry), keep others
    result = [n for n in result if n.get("id") not in sub_ids]
    result.extend(sub)
    return result
