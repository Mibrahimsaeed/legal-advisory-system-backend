"""
Seam to the AI/RAG pipeline (built separately by the AI/ML team members,
covering the knowledge graph, embeddings, and retrieval).

The app talks to whatever get_pipeline() returns. Today that is
SimulatedPipeline, so the rest of the chat system (history, storage, quota,
API contract) can be built and tested without the real pipeline. To connect
the real one, write a class with the same three methods and return it from
build_pipeline(); nothing else in the app changes.
"""

from dataclasses import dataclass, field
from typing import Protocol

from app.chat.answer import AnswerSegment, LegalAnswer


@dataclass
class AnswerResult:
    content: str  # plain-text rendering of the answer (history, streaming, admin stats)
    sources: list[str] = field(default_factory=list)  # citations / document references, once real
    # Structured answer for the web app. If the pipeline only produces text,
    # leave this None and the chat service wraps `content` automatically.
    structured: LegalAnswer | None = None


class Pipeline(Protocol):
    async def query(self, question: str, context_docs: list[str], history: list[dict]) -> AnswerResult:
        """question: the user's latest message; context_docs: text of attached documents;
        history: prior turns as [{"role": ..., "content": ...}, ...] (oldest first)."""
        ...

    async def ingest(self, title: str, text: str, metadata: dict) -> None:
        """Add a legal source (statute, act, ordinance, regulation) to the knowledge base."""
        ...

    def status(self) -> dict:
        """{"status": "ok" | "simulated" | "error", "detail": str} for the admin system page."""
        ...


class SimulatedPipeline:
    """Placeholder answers. No statutes or cases are invented: the structured
    answer carries the placeholder text only, with empty law/case/source lists."""

    async def query(self, question: str, context_docs: list[str], history: list[dict]) -> AnswerResult:
        context_note = f" (using {len(context_docs)} attached document(s))" if context_docs else ""
        content = (
            f"[Simulated response] I received your question: \"{question}\"{context_note}. "
            "This is a placeholder answer used to validate the chat workflow end-to-end. "
            "Once the AI/RAG pipeline is connected, this will be replaced with a real, "
            "grounded legal answer."
        )
        structured = LegalAnswer(issue=question.strip()[:300], analysis=[AnswerSegment(text=content)])
        return AnswerResult(content=content, sources=[], structured=structured)

    async def ingest(self, title: str, text: str, metadata: dict) -> None:
        # Nothing is indexed until the AI/ML team implements ingestion.
        return None

    def status(self) -> dict:
        return {"status": "simulated", "detail": "Placeholder answers until the GraphRAG pipeline is connected"}


def build_pipeline() -> Pipeline:
    return SimulatedPipeline()


_pipeline: Pipeline | None = None


def get_pipeline() -> Pipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = build_pipeline()
    return _pipeline


def set_pipeline(pipeline: Pipeline | None) -> None:
    global _pipeline
    _pipeline = pipeline
