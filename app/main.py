"""FastAPI service.  Run:  uvicorn app.main:app --reload"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.executor import PostgresExecutor
from app.llm import HTTPLLM
from app.pipeline import Pipeline
from app.schemas import ChatRequest, ChatResponse

app = FastAPI(title="Text-to-SQL with Intelligent Clarification Engine")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_pipeline: Pipeline | None = None


def get_pipeline() -> Pipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = Pipeline(HTTPLLM(), PostgresExecutor())
    return _pipeline


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    return get_pipeline().handle(req.session_id, req.message)


@app.delete("/session/{session_id}")
def reset(session_id: str):
    get_pipeline().store.clear(session_id)
    return {"status": "cleared"}
