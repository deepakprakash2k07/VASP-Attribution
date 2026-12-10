"""Intelligence service — wires the graph matcher into the API response schema.

Ethereum results use the graph matcher against traceable cluster labels; bundled
fixtures provide deterministic offline data without synthetic attribution.
"""

from __future__ import annotations

from app.models import Candidate, Evidence
from app.services.matcher import run_matcher


def analyze_wallet(address: str, network: str) -> dict:
    """Return normalized intelligence data.

    Ethereum is deliberately the only supported network in this prototype.
    Bundled fixtures use the same matcher as live Blockchair responses.
    """
    if network.lower() in ("ethereum", "eth"):
        return _graph_matcher_analysis(address)
    raise ValueError("Only Ethereum is supported by this evidence-based prototype.")


# ---------------------------------------------------------------------------
# Real graph-matcher analysis (Ethereum)
# ---------------------------------------------------------------------------

def _graph_matcher_analysis(address: str) -> dict:
    """Run the evidence-based graph matcher and map to API response schema."""
    result = run_matcher(address)

    # Map PathEvidence to Evidence schema
    evidence_items: list[Evidence] = []

    identity_paths = [ev for ev in result.evidence if ev.tx_hash == "cluster-label"]
    direct_paths = [ev for ev in result.evidence if ev.hop_count == 0 and ev.tx_hash != "cluster-label"]
    hop1_paths = [ev for ev in result.evidence if ev.hop_count == 1]
    hop2_paths = [ev for ev in result.evidence if ev.hop_count == 2]

    if identity_paths:
        ev = identity_paths[0]
        evidence_items.append(Evidence(
            title="Exact verified VASP cluster match",
            description=(
                f"The investigated address exactly matches the public {ev.vasp} "
                f"{ev.vasp_role} cluster label: {ev.vasp_address}."
            ),
            weight=int(ev.final_score),
        ))

    if direct_paths:
        vasps_hit = sorted({ev.vasp for ev in direct_paths})
        evidence_items.append(Evidence(
            title="Direct VASP cluster contact",
            description=(
                f"{len(direct_paths)} direct transaction(s) to/from verified "
                f"{', '.join(vasps_hit)} cluster address(es): "
                + "; ".join(f"{ev.vasp_address[:14]}… ({ev.vasp_role})" for ev in direct_paths[:3])
            ),
            weight=min(60, sum(int(ev.final_score) for ev in direct_paths[:3])),
        ))

    if hop1_paths:
        vasps_hit = sorted({ev.vasp for ev in hop1_paths})
        evidence_items.append(Evidence(
            title="1-hop intermediary path",
            description=(
                f"{len(hop1_paths)} counterpart{'y' if len(hop1_paths) == 1 else 'ies'} "
                f"transact with verified {', '.join(vasps_hit)} cluster addresses. "
                + "; ".join(f"via {ev.intermediary[:12]}…" for ev in hop1_paths[:2])
            ),
            weight=min(30, sum(int(ev.final_score) for ev in hop1_paths[:3])),
        ))

    if hop2_paths:
        evidence_items.append(Evidence(
            title="2-hop network path",
            description=f"{len(hop2_paths)} 2-hop path(s) terminate at labeled VASP cluster nodes.",
            weight=min(15, sum(int(ev.final_score) for ev in hop2_paths[:2])),
        ))

    if not evidence_items:
        evidence_items.append(Evidence(
            title="No direct cluster evidence found",
            description=(
                "No transactions matched any labeled VASP address within 2 hops. "
                "The network may be sparse, the address may be newly created, or it may be a DEX/DeFi contract."
            ),
            weight=0,
        ))

    # Reason text
    reason_block = "\n- ".join(result.reason_lines) if result.reason_lines else "No clear signals found."
    verdict = result.verdict + ("\n\nReason:\n- " + reason_block if result.reason_lines else "")

    # Return the complete ranked list, including the selected candidate, so an
    # analyst can assess the lead margin instead of seeing a name in isolation.
    alt_candidates: list[Candidate] = []
    for c in result.candidates:
        alt_candidates.append(Candidate(
            name=c.name,
            score=c.score,
            category="Centralized exchange",
        ))
    # Always add Unknown as a candidate to show the safe-failure option
    if result.is_attributed:
        alt_candidates.append(Candidate(name="Unknown / insufficient evidence", score=0, category="Unknown"))

    # Store graph data on the result for graph.py
    result._graph_nodes = result.graph_nodes
    result._graph_edges = result.graph_edges

    return {
        "vasp_name": result.vasp_name,
        "vasp_category": result.vasp_category,
        "confidence": result.confidence,
        "risk_score": result.risk_score,
        "risk_label": result.risk_label,
        "verdict": verdict,
        "evidence": evidence_items,
        "candidates": alt_candidates[:5],
        "tags": result.tags,
        "_evidence_paths": result.evidence,
        "_graph_nodes": result.graph_nodes,
        "_graph_edges": result.graph_edges,
    }
