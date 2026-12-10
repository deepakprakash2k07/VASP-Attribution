"""Evidence-based multi-hop VASP graph matcher for Ethereum.

Scoring rules (as specified):
  Direct transaction to known VASP address     : +60
  1 intermediary hop to known VASP address     : +30
  2 intermediary hops to known VASP address    : +15
  Additional independent path to same VASP     : +10 each
  Age decay (> 90 days)                        : x 0.85
  Age decay (> 180 days)                       : x 0.70
  Dust penalty (< 0.005 ETH)                   : x 0.50

Safe-failure threshold:
  Top VASP score >= 70 AND margin over runner-up >= 15  → attribute
  Otherwise → Unknown / insufficient evidence
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app.services.blockchair import (
    Transaction,
    fetch_recent_tx_hashes,
    fetch_transactions,
)

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CLUSTER_FILE = BASE_DIR / "data" / "vasp_clusters.csv"

# ---------------------------------------------------------------------------
# VASP cluster index
# ---------------------------------------------------------------------------

@dataclass
class ClusterEntry:
    address: str
    vasp: str
    role: str
    source_url: str
    verification_tier: str


def _load_clusters(csv_path: Path = CLUSTER_FILE) -> dict[str, ClusterEntry]:
    """Load the VASP cluster CSV into a lowercase-address hashmap."""
    index: dict[str, ClusterEntry] = {}
    if not csv_path.is_file():
        return index
    # utf-8-sig accepts CSVs exported by Excel without turning the first
    # header into '\ufeffaddress'.
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            addr = row["address"].strip().lower()
            # Runtime labels are deliberately conservative: only Ethereum rows
            # with public provenance and a defined verification tier can
            # influence an attribution.
            if (
                row.get("network", "").strip().lower() != "ethereum"
                or not re.fullmatch(r"0x[a-f0-9]{40}", addr)
                or not row.get("source_url", "").strip().startswith(("https://", "http://"))
                or row.get("verification_tier", "").strip() not in {"corroborated", "official_disclosure"}
            ):
                continue
            index[addr] = ClusterEntry(
                address=addr,
                vasp=row["vasp"].strip(),
                role=row["role"].strip(),
                source_url=row["source_url"].strip(),
                verification_tier=row["verification_tier"].strip(),
            )
    return index


# Module-level singleton – loaded once per process
_CLUSTER_INDEX: dict[str, ClusterEntry] = {}


def get_cluster_index() -> dict[str, ClusterEntry]:
    global _CLUSTER_INDEX
    if not _CLUSTER_INDEX:
        _CLUSTER_INDEX = _load_clusters()
    return _CLUSTER_INDEX


# ---------------------------------------------------------------------------
# Score constants
# ---------------------------------------------------------------------------

SCORE_DIRECT = 60
SCORE_HOP_1 = 30
SCORE_HOP_2 = 15
SCORE_EXTRA_PATH = 10
# Exact membership in the curated runtime cluster is stronger evidence than a
# transaction relationship: the entered address itself has a public VASP label.
SCORE_CLUSTER_IDENTITY = 100
AGE_DECAY_90 = 0.85
AGE_DECAY_180 = 0.70
DUST_ETH = 0.005
DUST_PENALTY = 0.50

CONFIDENCE_THRESHOLD = 70
MARGIN_THRESHOLD = 15
TARGET_TX_LIMIT = 25
HOP1_COUNTERPARTY_LIMIT = 6
HOP1_TX_LIMIT = 8
HOP2_NODE_LIMIT = 8
HOP2_TX_LIMIT = 6


# ---------------------------------------------------------------------------
# Evidence path record
# ---------------------------------------------------------------------------

@dataclass
class PathEvidence:
    vasp: str
    vasp_address: str
    vasp_role: str
    vasp_source: str
    verification_tier: str
    hop_count: int            # 0 = direct, 1 = one hop, 2 = two hops
    intermediary: Optional[str]   # None when direct
    value_eth: float
    age_days: float
    raw_score: float
    final_score: float
    tx_hash: str
    reason: str


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def _apply_modifiers(raw: float, age_days: float, value_eth: float) -> float:
    score = raw
    if age_days > 180:
        score *= AGE_DECAY_180
    elif age_days > 90:
        score *= AGE_DECAY_90
    if value_eth < DUST_ETH:
        score *= DUST_PENALTY
    return round(score, 1)


def _is_vasp(addr: str, index: dict[str, ClusterEntry]) -> Optional[ClusterEntry]:
    return index.get(addr.lower())


def build_evidence(
    target: str,
    transactions: list[Transaction],
    hop1_txs: dict[str, list[Transaction]],
    hop2_txs: dict[str, list[Transaction]],
    index: dict[str, ClusterEntry],
) -> list[PathEvidence]:
    """Enumerate all evidence paths from the target wallet into the cluster."""
    target = target.lower()
    evidence: list[PathEvidence] = []
    seen_vasp_paths: dict[str, int] = {}  # vasp → count of paths seen so far

    def _record(vasp_name: str, vasp_entry: ClusterEntry, hop: int,
                intermediary: Optional[str], value_eth: float, age_days: float,
                raw: float, tx_hash: str, reason: str):
        key = vasp_name
        # One primary proximity signal plus +10 for each separate corroborating
        # path. Re-awarding the full direct score enables score inflation by
        # transaction splitting.
        is_repeat = seen_vasp_paths.get(key, 0) > 0
        applied_raw = SCORE_EXTRA_PATH if is_repeat else raw
        final = _apply_modifiers(applied_raw, age_days, value_eth)
        seen_vasp_paths[key] = seen_vasp_paths.get(key, 0) + 1
        evidence.append(PathEvidence(
            vasp=vasp_name,
            vasp_address=vasp_entry.address,
            vasp_role=vasp_entry.role,
            vasp_source=vasp_entry.source_url,
            verification_tier=vasp_entry.verification_tier,
            hop_count=hop,
            intermediary=intermediary,
            value_eth=value_eth,
            age_days=age_days,
            raw_score=applied_raw,
            final_score=final,
            tx_hash=tx_hash,
            reason=reason,
        ))

    # ---- Direct (0-hop) ----
    for tx in transactions:
        counterparty = tx.recipient if tx.sender == target else tx.sender
        entry = _is_vasp(counterparty, index)
        if entry:
            _record(
                vasp_name=entry.vasp,
                vasp_entry=entry,
                hop=0,
                intermediary=None,
                value_eth=tx.value_eth,
                age_days=tx.age_days(),
                raw=SCORE_DIRECT,
                tx_hash=tx.hash,
                reason=(
                    f"Direct transaction {'to' if tx.recipient == counterparty else 'from'} "
                    f"{counterparty[:10]}… labelled as {entry.vasp} {entry.role}"
                ),
            )

    # ---- 1-hop intermediaries ----
    direct_counterparties: set[str] = set()
    for tx in transactions:
        cp = tx.recipient if tx.sender == target else tx.sender
        if not _is_vasp(cp, index):
            direct_counterparties.add(cp)

    for cp in direct_counterparties:
        for tx2 in hop1_txs.get(cp, []):
            if tx2.sender != cp and tx2.recipient != cp:
                continue
            next_cp = tx2.recipient if tx2.sender == cp else tx2.sender
            entry = _is_vasp(next_cp, index)
            if entry and next_cp != target:
                _record(
                    vasp_name=entry.vasp,
                    vasp_entry=entry,
                    hop=1,
                    intermediary=cp,
                    value_eth=tx2.value_eth,
                    age_days=tx2.age_days(),
                    raw=SCORE_HOP_1,
                    tx_hash=tx2.hash,
                    reason=(
                        f"1-hop: target → {cp[:10]}… → {next_cp[:10]}… "
                        f"({entry.vasp} {entry.role})"
                    ),
                )

    # ---- 2-hop intermediaries ----
    # Expand only from the first-hop counterparties selected by run_matcher.
    # Every edge is checked to ensure the dashboard result actually contains
    # the node being expanded; this avoids treating unrelated API payload data
    # as a graph connection.
    for cp in direct_counterparties:
        for tx2 in hop1_txs.get(cp, []):
            if tx2.sender != cp and tx2.recipient != cp:
                continue
            middle = tx2.recipient if tx2.sender == cp else tx2.sender
            if middle == target or _is_vasp(middle, index):
                continue
            for tx3 in hop2_txs.get(middle, []):
                if tx3.sender != middle and tx3.recipient != middle:
                    continue
                terminal = tx3.recipient if tx3.sender == middle else tx3.sender
                entry = _is_vasp(terminal, index)
                if entry and terminal != target:
                    _record(
                        vasp_name=entry.vasp,
                        vasp_entry=entry,
                        hop=2,
                        intermediary=f"{cp} -> {middle}",
                        value_eth=tx3.value_eth,
                        age_days=tx3.age_days(),
                        raw=SCORE_HOP_2,
                        tx_hash=tx3.hash,
                        reason=(
                            f"2-hop: target -> {cp[:10]}… -> {middle[:10]}… -> "
                            f"{terminal[:10]}… ({entry.vasp} {entry.role})"
                        ),
                    )

    return evidence


# ---------------------------------------------------------------------------
# Scoring & ranking
# ---------------------------------------------------------------------------

@dataclass
class VaspCandidate:
    name: str
    score: float
    path_count: int
    direct_hits: int
    hop1_hits: int
    hop2_hits: int
    top_evidences: list[PathEvidence]


@dataclass
class MatchResult:
    target: str
    vasp_name: str
    vasp_category: str
    confidence: int
    verdict: str
    is_attributed: bool
    candidates: list[VaspCandidate]
    evidence: list[PathEvidence]
    graph_nodes: list[dict]   # for PyVis
    graph_edges: list[dict]   # for PyVis
    tags: list[str]
    reason_lines: list[str]
    risk_score: int
    risk_label: str


def _known_cluster_result(address: str, entry: ClusterEntry) -> MatchResult:
    """Return an explainable result when the input is itself a labeled node.

    This is not a heuristic: it is an exact match to a traceable row in the
    curated runtime cluster. It also avoids unnecessary provider calls for a
    known service address.
    """
    evidence = PathEvidence(
        vasp=entry.vasp,
        vasp_address=entry.address,
        vasp_role=entry.role,
        vasp_source=entry.source_url,
        verification_tier=entry.verification_tier,
        hop_count=0,
        intermediary=None,
        value_eth=0.0,
        age_days=0.0,
        raw_score=SCORE_CLUSTER_IDENTITY,
        final_score=SCORE_CLUSTER_IDENTITY,
        tx_hash="cluster-label",
        reason=(
            f"Exact match: the investigated address is a publicly sourced "
            f"{entry.vasp} {entry.role} cluster label."
        ),
    )
    candidate = VaspCandidate(
        name=entry.vasp,
        score=SCORE_CLUSTER_IDENTITY,
        path_count=1,
        direct_hits=1,
        hop1_hits=0,
        hop2_hits=0,
        top_evidences=[evidence],
    )
    graph_nodes = [{
        "id": address,
        "label": f"{address[:8]}…\n{entry.vasp}\n{entry.role}",
        "role": "vasp",
        "color": "#f2b929",
        "size": 32,
    }]
    return MatchResult(
        target=address,
        vasp_name=entry.vasp,
        vasp_category="Centralized exchange",
        confidence=SCORE_CLUSTER_IDENTITY,
        verdict=(
            f"The address exactly matches a publicly sourced {entry.vasp} "
            f"cluster label. This is a probable association, not proof of ownership."
        ),
        is_attributed=True,
        candidates=[candidate],
        evidence=[evidence],
        graph_nodes=graph_nodes,
        graph_edges=[],
        tags=["Ethereum", "Exact cluster match", "Public label source", "Analyst review required"],
        reason_lines=[
            f"The investigated address exactly matches a verified {entry.vasp} {entry.role} cluster address.",
            f"Public source: {entry.source_url}",
        ],
        risk_score=85,
        risk_label="Elevated",
    )


def _score_candidates(evidence: list[PathEvidence]) -> list[VaspCandidate]:
    """Aggregate evidence into per-VASP candidate scores."""
    agg: dict[str, dict] = {}
    for ev in evidence:
        if ev.vasp not in agg:
            agg[ev.vasp] = {"score": 0.0, "paths": 0, "direct": 0, "h1": 0, "h2": 0, "evs": []}
        agg[ev.vasp]["score"] += ev.final_score
        agg[ev.vasp]["paths"] += 1
        if ev.hop_count == 0:
            agg[ev.vasp]["direct"] += 1
        elif ev.hop_count == 1:
            agg[ev.vasp]["h1"] += 1
        else:
            agg[ev.vasp]["h2"] += 1
        agg[ev.vasp]["evs"].append(ev)

    candidates: list[VaspCandidate] = []
    for name, d in agg.items():
        raw = min(100, round(d["score"]))
        candidates.append(VaspCandidate(
            name=name,
            score=raw,
            path_count=d["paths"],
            direct_hits=d["direct"],
            hop1_hits=d["h1"],
            hop2_hits=d["h2"],
            top_evidences=sorted(d["evs"], key=lambda e: -e.final_score)[:5],
        ))
    return sorted(candidates, key=lambda c: -c.score)


def _build_graph_elements(
    target: str,
    transactions: list[Transaction],
    evidence: list[PathEvidence],
) -> tuple[list[dict], list[dict]]:
    """Produce node/edge dicts for PyVis graph rendering."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def add_node(addr: str, label: str, role: str, color: str, size: int):
        if addr not in nodes:
            nodes[addr] = {"id": addr, "label": label, "role": role, "color": color, "size": size}

    target_label = f"{target[:8]}…\n(Investigated)"
    add_node(target, target_label, "investigated", "#0d7862", 32)

    index = get_cluster_index()
    for tx in transactions:
        cp = tx.recipient if tx.sender == target else tx.sender
        entry = _is_vasp(cp, index)
        if entry:
            label = f"{cp[:8]}…\n{entry.vasp}\n{entry.role}"
            add_node(cp, label, "vasp", "#f2b929", 28)
        else:
            label = f"{cp[:8]}…"
            add_node(cp, label, "counterparty", "#9ab5aa", 18)
        edges.append({
            "from": tx.sender if tx.sender == target else cp,
            "to": tx.recipient if tx.sender == target else target,
            "title": f"{tx.value_eth:.4f} ETH",
            "value": max(1, int(tx.value_eth * 10)),
        })

    # Add hop-1 VASP nodes from evidence
    for ev in evidence:
        if ev.hop_count >= 1 and ev.intermediary:
            add_node(ev.intermediary, f"{ev.intermediary[:8]}…", "counterparty", "#9ab5aa", 18)
            vasp_entry = index.get(ev.vasp_address)
            vasp_label = f"{ev.vasp_address[:8]}…\n{ev.vasp}\n{ev.vasp_role}"
            add_node(ev.vasp_address, vasp_label, "vasp", "#f2b929", 28)
            edges.append({
                "from": ev.intermediary,
                "to": ev.vasp_address,
                "title": f"{ev.value_eth:.4f} ETH",
                "value": 1,
                "dashes": True,
            })

    return list(nodes.values()), edges


def run_matcher(address: str) -> MatchResult:
    """Run the full graph-matcher pipeline for *address* on Ethereum."""
    address = address.lower()
    if not re.fullmatch(r"0x[a-f0-9]{40}", address):
        raise ValueError("Enter a valid 20-byte Ethereum address (0x followed by 40 hexadecimal characters).")
    index = get_cluster_index()

    # An entered known service wallet needs no graph traversal: its label is
    # direct, inspectable evidence and is stronger than inferred proximity.
    if entry := _is_vasp(address, index):
        return _known_cluster_result(address, entry)

    # 1. Fetch recent transactions for the target
    # A slightly wider first ring improves the chance of finding an exchange
    # withdrawal/deposit without turning a single investigation into a crawl.
    tx_hashes = fetch_recent_tx_hashes(address, limit=TARGET_TX_LIMIT)
    transactions = fetch_transactions(tx_hashes)

    # 2. Identify non-VASP direct counterparties, fetch their transactions for hop-1
    non_vasp_cps: set[str] = set()
    for tx in transactions:
        cp = tx.recipient if tx.sender == address else tx.sender
        if cp and not _is_vasp(cp, index):
            non_vasp_cps.add(cp)

    hop1_txs: dict[str, list[Transaction]] = {}
    # Stable ordering makes identical cached inputs yield identical evidence.
    for cp in sorted(non_vasp_cps)[:HOP1_COUNTERPARTY_LIMIT]:
        cp_hashes = fetch_recent_tx_hashes(cp, limit=HOP1_TX_LIMIT)
        hop1_txs[cp] = fetch_transactions(cp_hashes)

    # 2-hop traversal stays deliberately small for the prototype. It gives the
    # requested graph depth without turning an address investigation into an
    # unbounded crawl or exceeding the provider's free-tier request budget.
    hop2_nodes: set[str] = set()
    for cp, cp_transactions in hop1_txs.items():
        for tx in cp_transactions:
            if tx.sender == cp:
                node = tx.recipient
            elif tx.recipient == cp:
                node = tx.sender
            else:
                continue
            if node != address and not _is_vasp(node, index):
                hop2_nodes.add(node)

    hop2_txs: dict[str, list[Transaction]] = {}
    for node in sorted(hop2_nodes)[:HOP2_NODE_LIMIT]:
        node_hashes = fetch_recent_tx_hashes(node, limit=HOP2_TX_LIMIT)
        hop2_txs[node] = fetch_transactions(node_hashes)

    # 3. Build evidence
    evidence = build_evidence(address, transactions, hop1_txs, hop2_txs, index)

    # 4. Score candidates
    candidates = _score_candidates(evidence)

    # 5. Safe failure logic
    top = candidates[0] if candidates else None
    runner_up = candidates[1] if len(candidates) > 1 else None

    is_attributed = (
        top is not None
        and top.score >= CONFIDENCE_THRESHOLD
        and (runner_up is None or (top.score - runner_up.score) >= MARGIN_THRESHOLD)
    )

    vasp_name = top.name if is_attributed else "Unknown / insufficient evidence"
    confidence = int(top.score) if is_attributed else (int(top.score) if top else 0)
    vasp_category = "Centralized exchange" if is_attributed else "Unknown"

    # 6. Reason lines
    reason_lines: list[str] = []
    if top and top.direct_hits:
        reason_lines.append(
            f"{top.direct_hits} direct counterpart{'y' if top.direct_hits == 1 else 'ies'} "
            f"match verified {top.name} cluster addresses."
        )
    if top and top.hop1_hits:
        reason_lines.append(
            f"{top.hop1_hits} one-hop path{'s' if top.hop1_hits > 1 else ''} terminate at a {top.name} cluster node."
        )
    if runner_up and is_attributed:
        reason_lines.append(
            f"No comparable evidence for other VASPs "
            f"(next best: {runner_up.name} at {runner_up.score}/100)."
        )
    if not evidence:
        reason_lines.append("No transactions matched any labeled cluster address within 2 hops.")
    if not is_attributed and top:
        reason_lines.append(
            f"Confidence {top.score}/100 is below the 70-point threshold, "
            f"or lead margin is too small. Returned as Unknown."
        )

    verdict = (
        f"Transaction and cluster signals indicate a probable association with {vasp_name} infrastructure."
        if is_attributed
        else "Insufficient graph evidence to attribute to any VASP. Analyst review recommended."
    )

    # Risk score: heuristic based on confidence and number of paths
    risk_base = 25 + min(40, confidence // 2) + min(20, len(evidence) * 3)
    risk_score = min(95, risk_base)
    risk_label = "Low" if risk_score < 35 else "Moderate" if risk_score < 60 else "Elevated"

    # Tags
    tags = ["Ethereum", "Graph analysis", "Analyst review required"]
    if is_attributed:
        tags.insert(0, "Exchange exposure")
    if any(ev.hop_count == 0 for ev in evidence):
        tags.append("Direct VASP contact")
    if any(ev.hop_count >= 1 for ev in evidence):
        tags.append("Indirect VASP path")

    # Build graph elements
    graph_nodes, graph_edges = _build_graph_elements(address, transactions, evidence)

    return MatchResult(
        target=address,
        vasp_name=vasp_name,
        vasp_category=vasp_category,
        confidence=confidence,
        verdict=verdict,
        is_attributed=is_attributed,
        candidates=candidates,
        evidence=evidence,
        graph_nodes=graph_nodes,
        graph_edges=graph_edges,
        tags=tags,
        reason_lines=reason_lines,
        risk_score=risk_score,
        risk_label=risk_label,
    )
