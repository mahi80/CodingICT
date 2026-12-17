"""Mediclaim Check: reads an Indian health policy wording and explains what it will and will not pay.

Shares the policy calculator with CodingICT (imported from ../ml, never copied or changed).
"""
import sys
from pathlib import Path

_ML = Path(__file__).resolve().parents[2] / "ml"
if str(_ML) not in sys.path:
    sys.path.insert(0, str(_ML))
