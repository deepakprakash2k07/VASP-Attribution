from pydantic import BaseModel, Field


class AnalyzeRequest(BaseModel):
    address: str = Field(min_length=8, max_length=160)
    network: str = Field(default="Ethereum")


class Evidence(BaseModel):
    title: str
    description: str
    weight: int


class Candidate(BaseModel):
    name: str
    score: int
    category: str


class PathDetail(BaseModel):
    vasp: str
    hop_count: int
    intermediary: str | None
    vasp_address: str
    vasp_role: str
    source_url: str
    value_eth: float
    age_days: float
    final_score: float
    reason: str


class IntelligenceResult(BaseModel):
    address: str
    network: str
    vasp_name: str
    vasp_category: str
    confidence: int
    risk_score: int
    risk_label: str
    verdict: str
    is_attributed: bool
    evidence: list[Evidence]
    paths: list[PathDetail]
    candidates: list[Candidate]
    tags: list[str]
    graph_url: str
    disclaimer: str = "This is a probable association only. It is an investigative lead, not proof of ownership or a legal conclusion."
