"""Research retrieval contract. Engines supply references; they do not own evidence or judgements."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from research_index import EvidenceCatalog


@dataclass(frozen=True)
class SearchCandidate:
    chunk_id: str
    score: float = 0.0
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SearchBatch:
    backend: str
    candidates: tuple[SearchCandidate, ...]
    total_candidates: int | None = None
    truncated: bool = False
    diagnostics: tuple[dict, ...] = ()


class SearchBackend(Protocol):
    def search(self, queries: list[str], catalog: EvidenceCatalog, limit: int) -> SearchBatch: ...
