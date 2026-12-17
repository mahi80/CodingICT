"""Tokenization with character offsets, so model attention can be mapped back to note text."""

from __future__ import annotations

import re
from collections import Counter

# Keeps clinically meaningful tokens intact: "3a", "e11.9", "30.4", "a-fib".
TOKEN_RE = re.compile(r"[a-z]+(?:-[a-z]+)*|\d+(?:\.\d+)?[a-z]?|[^\sa-z\d]")

PAD, UNK = "<pad>", "<unk>"


def tokenize(text: str) -> list[tuple[str, int, int]]:
    low = text.lower()
    return [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(low)]


class Vocab:
    def __init__(self, itos: list[str]):
        self.itos = itos
        self.stoi = {t: i for i, t in enumerate(itos)}

    @classmethod
    def build(cls, texts: list[str], min_freq: int = 2) -> "Vocab":
        counts = Counter(tok for t in texts for tok, _, _ in tokenize(t))
        itos = [PAD, UNK] + sorted(t for t, c in counts.items() if c >= min_freq)
        return cls(itos)

    def encode(self, text: str, max_len: int) -> tuple[list[int], list[tuple[int, int]]]:
        toks = tokenize(text)[:max_len]
        ids = [self.stoi.get(t, 1) for t, _, _ in toks]
        spans = [(s, e) for _, s, e in toks]
        return ids, spans

    def oov_rate(self, text: str) -> float:
        toks = tokenize(text)
        if not toks:
            return 0.0
        return sum(1 for t, _, _ in toks if t not in self.stoi) / len(toks)

    def __len__(self) -> int:
        return len(self.itos)
