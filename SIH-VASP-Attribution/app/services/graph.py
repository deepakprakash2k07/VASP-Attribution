"""Graph visualisation – builds a real transaction subgraph using NetworkX + PyVis.

Called with the MatchResult produced by matcher.run_matcher().
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import networkx as nx
from pyvis.network import Network

GRAPH_DIRECTORY = Path("generated_graphs")


def build_transaction_graph(
    address: str,
    vasp_name: str,
    confidence: int,
    graph_nodes: list[dict] | None = None,
    graph_edges: list[dict] | None = None,
) -> str:
    """Render an interactive transaction subgraph and return the relative URL."""
    GRAPH_DIRECTORY.mkdir(exist_ok=True)

    G = nx.DiGraph()

    # ── Nodes ──────────────────────────────────────────────────────────────
    if graph_nodes:
        for node in graph_nodes:
            G.add_node(node["id"], label=node.get("label", node["id"]),
                       role=node.get("role", ""), color=node.get("color", "#9ab5aa"),
                       size=node.get("size", 18))
    else:
        # Fallback: minimal graph matching the old static layout
        wallet = address[:12] + "…"
        G.add_node(wallet, role="investigated", color="#0d7862", size=32, label=f"{wallet}\n(Investigated)")
        G.add_node("Counterparty A", role="counterparty", color="#9ab5aa", size=18, label="Counterparty A")
        G.add_node("Counterparty B", role="counterparty", color="#9ab5aa", size=18, label="Counterparty B")
        G.add_node(f"{vasp_name} cluster", role="vasp", color="#f2b929", size=32, label=f"{vasp_name}\ncluster")
        G.add_edges_from([
            (wallet, "Counterparty A"),
            (wallet, "Counterparty B"),
            ("Counterparty A", f"{vasp_name} cluster"),
            ("Counterparty B", f"{vasp_name} cluster"),
        ])

    # ── Edges ──────────────────────────────────────────────────────────────
    if graph_edges:
        for edge in graph_edges:
            G.add_edge(
                edge["from"], edge["to"],
                title=edge.get("title", ""),
                value=edge.get("value", 1),
                dashes=edge.get("dashes", False),
            )

    # ── PyVis render ───────────────────────────────────────────────────────
    net = Network(
        height="470px",
        width="100%",
        directed=True,
        bgcolor="#ffffff",
        font_color="#15221e",
        cdn_resources="remote",
    )
    net.from_nx(G)

    # Apply colours, sizes, and tooltips from node attributes
    nx_attrs = {n: d for n, d in G.nodes(data=True)}
    for node in net.nodes:
        nid = node["id"]
        attrs = nx_attrs.get(nid, {})
        role = attrs.get("role", "")
        label = attrs.get("label", str(nid))
        node["label"] = label
        if role == "investigated":
            node.update(color="#0d7862", size=32, title=f"Investigated wallet\n{nid}")
        elif role == "vasp":
            node.update(color="#f2b929", size=28, title=f"Probable VASP · confidence {confidence}/100\n{nid}")
        else:
            node.update(color="#9ab5aa", size=18, title=str(nid))

    # Edge labels
    for edge in net.edges:
        edge["title"] = G.edges[edge["from"], edge["to"]].get("title", "")
        if G.edges[edge["from"], edge["to"]].get("dashes"):
            edge["dashes"] = True

    net.set_options("""
var options = {
  "physics": { "stabilization": { "iterations": 150 }, "barnesHut": { "gravitationalConstant": -8000 } },
  "edges": { "color": { "color": "#a3b4aa" }, "smooth": true, "arrows": { "to": { "enabled": true, "scaleFactor": 0.6 } } },
  "nodes": { "font": { "size": 11 } }
}
""")
    file_name = f"graph_{uuid4().hex}.html"
    net.write_html(str(GRAPH_DIRECTORY / file_name), open_browser=False)
    return f"/graphs/{file_name}"
