"""Document intake (implementation plan, package 5): secure intake, layout, classification, normalisation.

process() runs the four steps and decides the route: "auto" when every step is confident, otherwise "human_review"
with the reasons. The original bytes are stored once, by their SHA-256, and never changed.
"""
from .pipeline import process  # noqa: F401
from .secure import Rejected  # noqa: F401
