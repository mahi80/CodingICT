"""Graph store protocol shared by the local NetworkX adapter and the openCypher Neptune adapter."""
from __future__ import annotations

from typing import Protocol


class GraphStore(Protocol):
    def upsert(self, nodes: list[dict], edges: list[dict]) -> dict:
        """Validate and store nodes and edges; return counts."""
        ...

    def neighbors(self, id: str, rel: str | None = None, as_of=None) -> list[dict]:
        """Adjacent nodes (direction ignored) filtered by relationship and date/edition.

        Each item has the neighbour's id, its properties for the edition in force on `as_of`, `rel`, and
        `edge` (the relationship properties).
        """
        ...

    def path(self, a: str, b: str, as_of=None) -> list[str]:
        """Shortest node-id path from a to b, or [] when either is unknown/disconnected.

        When `as_of` is given, only nodes and edges valid on that date are traversed.
        """
        ...

    def evidence_for(self, encounter: str, code: str) -> list[dict]:
        """Edges that tie a cited span or evidence node to `code` for this encounter."""
        ...
