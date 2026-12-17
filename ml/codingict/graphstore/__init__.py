"""Graph store interface and adapters: NetworkX locally, openCypher for Neptune."""
from .base import GraphStore
from .networkx_store import NetworkXStore
from .neptune_store import NeptuneStore

__all__ = ["GraphStore", "NetworkXStore", "NeptuneStore"]
