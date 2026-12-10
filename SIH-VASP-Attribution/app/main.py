from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.models import AnalyzeRequest, IntelligenceResult, PathDetail
from app.services.graph import GRAPH_DIRECTORY, build_transaction_graph
from app.services.intelligence import analyze_wallet

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="SIH VASP Attribution API", version="2.0.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(BASE_DIR / "static" / "intelligence.html")


@app.post("/api/analyze", response_model=IntelligenceResult)
def analyze(request: AnalyzeRequest):
    try:
        data = analyze_wallet(request.address.strip(), request.network)
        data["address"] = request.address.strip()
        data["network"] = request.network

        # Build graph with real node/edge data if available
        graph_nodes = data.pop("_graph_nodes", None)
        graph_edges = data.pop("_graph_edges", None)
        data["graph_url"] = build_transaction_graph(
            request.address.strip(),
            data["vasp_name"],
            data["confidence"],
            graph_nodes=graph_nodes,
            graph_edges=graph_edges,
        )

        # Convert raw path evidence from matcher if present
        if "_evidence_paths" in data:
            raw_paths = data.pop("_evidence_paths")
            data["paths"] = [
                PathDetail(
                    vasp=p.vasp,
                    hop_count=p.hop_count,
                    intermediary=p.intermediary,
                    vasp_address=p.vasp_address,
                    vasp_role=p.vasp_role,
                    source_url=p.vasp_source,
                    value_eth=p.value_eth,
                    age_days=p.age_days,
                    final_score=p.final_score,
                    reason=p.reason,
                )
                for p in raw_paths
            ]
        else:
            data.setdefault("paths", [])

        data.setdefault("is_attributed", data["vasp_name"] != "Unknown / insufficient evidence")
        return data
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(status_code=502, detail=f"Intelligence analysis failed: {error}") from error


@app.get("/api/evaluate", include_in_schema=True)
def evaluate():
    """Run the held-out evaluation suite and return metrics."""
    try:
        from app.services.evaluator import run_evaluation
        report = run_evaluation(verbose=False)
        return JSONResponse({
            "precision": round(report.precision, 4),
            "recall": round(report.recall, 4),
            "top3_accuracy": round(report.top3_accuracy, 4),
            "fpr": round(report.fpr, 4),
            "test_cases": len(report.results),
            "results": [
                {
                    "address": r.address,
                    "expected": r.expected,
                    "predicted": r.predicted,
                    "confidence": r.confidence,
                    "top3": r.top3,
                    "correct": r.correct,
                    "category": r.category,
                }
                for r in report.results
            ],
        })
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/graphs/{graph_file}", include_in_schema=False)
def graph(graph_file: str):
    path = GRAPH_DIRECTORY / Path(graph_file).name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Graph not found")
    return FileResponse(path)
