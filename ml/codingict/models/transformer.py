"""Transformer encoder with label-wise attention (LAAT-style) for multi-label coding.

Each code gets its own attention distribution over the note's tokens, so every
prediction comes with the text that drove it. This is the same idea used by
PLM-ICD / LAAT on MIMIC; here the encoder is small and trained from scratch so
the whole project runs on a laptop CPU. Swapping in a pretrained clinical
encoder (e.g. a BERT-family model) only changes `Encoder` - the label attention
head, training loop and evidence extraction stay the same.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import torch
from torch import nn

from ..text import Vocab


@dataclass
class TransformerConfig:
    d_model: int = 128
    n_heads: int = 4
    n_layers: int = 2
    d_ff: int = 256
    dropout: float = 0.1
    max_len: int = 384
    att_dim: int = 128
    epochs: int = 25
    batch_size: int = 32
    lr: float = 1e-3
    seed: int = 13


class LabelAttentionTransformer(nn.Module):
    def __init__(self, vocab_size: int, n_labels: int, cfg: TransformerConfig):
        super().__init__()
        self.cfg = cfg
        self.tok = nn.Embedding(vocab_size, cfg.d_model, padding_idx=0)
        self.pos = nn.Embedding(cfg.max_len, cfg.d_model)
        layer = nn.TransformerEncoderLayer(cfg.d_model, cfg.n_heads, cfg.d_ff, cfg.dropout,
                                           batch_first=True, norm_first=True)
        self.encoder = nn.TransformerEncoder(layer, cfg.n_layers, enable_nested_tensor=False)
        self.norm = nn.LayerNorm(cfg.d_model)
        # LAAT: A = softmax(U tanh(W H^T)), v_l = A_l H, logit_l = <w_l, v_l> + b_l
        self.W = nn.Linear(cfg.d_model, cfg.att_dim, bias=False)
        self.U = nn.Linear(cfg.att_dim, n_labels, bias=False)
        self.out_w = nn.Parameter(torch.empty(n_labels, cfg.d_model))
        self.out_b = nn.Parameter(torch.zeros(n_labels))
        nn.init.xavier_uniform_(self.out_w)

    def encode(self, ids: torch.Tensor, replace: torch.Tensor | None = None,
               replace_with: torch.Tensor | None = None) -> torch.Tensor:
        """Token states (B, T, D). `replace` masks positions whose embedding becomes `replace_with` (JEPA)."""
        pad = ids == 0
        pos = torch.arange(ids.size(1), device=ids.device).unsqueeze(0)
        e = self.tok(ids) * math.sqrt(self.cfg.d_model)
        if replace is not None:
            e = torch.where(replace.unsqueeze(-1), replace_with.expand_as(e), e)
        h = e + self.pos(pos)
        return self.norm(self.encoder(h, src_key_padding_mask=pad))

    def encoder_state(self) -> dict:
        return {k: v for k, v in self.state_dict().items() if k.split(".")[0] in {"tok", "pos", "encoder", "norm"}}

    def forward(self, ids: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        mask = ids == 0  # (B, T) True at padding
        h = self.encode(ids)  # (B, T, D)
        scores = self.U(torch.tanh(self.W(h))).transpose(1, 2)  # (B, L, T)
        scores = scores.masked_fill(mask.unsqueeze(1), float("-inf"))
        att = torch.softmax(scores, dim=-1)
        v = att @ h  # (B, L, D)
        logits = (v * self.out_w).sum(-1) + self.out_b
        return logits, att


def _pad(batch: list[list[int]]) -> torch.Tensor:
    n = max(len(x) for x in batch) or 1
    return torch.tensor([x + [0] * (n - len(x)) for x in batch], dtype=torch.long)


class TransformerCoder:
    """Training / inference wrapper with save/load and token-level evidence."""

    def __init__(self, labels: list[str], vocab: Vocab, cfg: TransformerConfig | None = None):
        self.labels = labels
        self.vocab = vocab
        self.cfg = cfg or TransformerConfig()
        self.model = LabelAttentionTransformer(len(vocab), len(labels), self.cfg)

    # ---------------------------------------------------------------- training
    @classmethod
    def fit(cls, texts: list[str], label_sets: list[list[str]], labels: list[str],
            cfg: TransformerConfig | None = None, log=print, vocab: Vocab | None = None,
            pretrained: dict | None = None) -> "TransformerCoder":
        """Supervised training. `vocab` + `pretrained` encoder weights come from JEPA pretraining."""
        cfg = cfg or TransformerConfig()
        torch.manual_seed(cfg.seed)
        random.seed(cfg.seed)
        vocab = vocab or Vocab.build(texts)
        self = cls(labels, vocab, cfg)
        if pretrained:
            missing = self.model.load_state_dict(pretrained, strict=False)
            log(f"  initialised encoder from JEPA pretraining ({len(pretrained)} tensors, "
                f"{len(missing.missing_keys)} head tensors trained from scratch)")
        idx = {l: i for i, l in enumerate(labels)}
        X = [vocab.encode(t, cfg.max_len)[0] for t in texts]
        Y = np.zeros((len(texts), len(labels)), dtype=np.float32)
        for i, ls in enumerate(label_sets):
            for l in ls:
                if l in idx:
                    Y[i, idx[l]] = 1.0
        opt = torch.optim.AdamW(self.model.parameters(), lr=cfg.lr, weight_decay=0.01)
        steps = cfg.epochs * math.ceil(len(X) / cfg.batch_size)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=cfg.lr, total_steps=steps, pct_start=0.1 if steps >= 30 else 0.3)
        lossf = nn.BCEWithLogitsLoss()
        order = list(range(len(X)))
        for ep in range(cfg.epochs):
            self.model.train()
            random.shuffle(order)
            total = 0.0
            for b in range(0, len(order), cfg.batch_size):
                bi = order[b : b + cfg.batch_size]
                ids = _pad([X[i] for i in bi])
                y = torch.from_numpy(Y[bi])
                logits, _ = self.model(ids)
                loss = lossf(logits, y)
                opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                opt.step()
                sched.step()
                total += loss.item() * len(bi)
            log(f"  epoch {ep + 1}/{cfg.epochs}  loss {total / len(X):.4f}")
        return self

    # ---------------------------------------------------------------- inference
    @torch.no_grad()
    def predict_proba(self, texts: list[str], batch_size: int = 64) -> np.ndarray:
        self.model.eval()
        out = []
        for b in range(0, len(texts), batch_size):
            ids = _pad([self.vocab.encode(t, self.cfg.max_len)[0] for t in texts[b : b + batch_size]])
            logits, _ = self.model(ids)
            out.append(torch.sigmoid(logits).numpy())
        return np.concatenate(out) if out else np.zeros((0, len(self.labels)))

    @torch.no_grad()
    def explain(self, text: str, top_k: int = 3) -> tuple[np.ndarray, dict[str, list[dict]]]:
        """Probabilities plus, for every label, the highest-attention character spans."""
        self.model.eval()
        ids, spans = self.vocab.encode(text, self.cfg.max_len)
        logits, att = self.model(_pad([ids]))
        probs = torch.sigmoid(logits)[0].numpy()
        att = att[0].numpy()  # (L, T)
        evidence: dict[str, list[dict]] = {}
        for li, label in enumerate(self.labels):
            top = np.argsort(-att[li])[:top_k]
            windows = []
            for t in sorted(top):
                s, e = spans[max(t - 1, 0)][0], spans[min(t + 1, len(spans) - 1)][1]
                if windows and s <= windows[-1]["end"]:
                    windows[-1]["end"] = max(windows[-1]["end"], e)
                    windows[-1]["weight"] += float(att[li, t])
                else:
                    windows.append({"start": s, "end": e, "weight": float(att[li, t])})
            for w in windows:
                w["text"] = text[w["start"] : w["end"]]
            evidence[label] = sorted(windows, key=lambda w: -w["weight"])
        return probs, evidence

    # ---------------------------------------------------------------- persistence
    def save(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        torch.save(self.model.state_dict(), path / "transformer.pt")
        (path / "transformer.json").write_text(json.dumps(
            {"labels": self.labels, "vocab": self.vocab.itos, "config": asdict(self.cfg)}))

    @classmethod
    def load(cls, path: Path) -> "TransformerCoder":
        meta = json.loads((path / "transformer.json").read_text())
        self = cls(meta["labels"], Vocab(meta["vocab"]), TransformerConfig(**meta["config"]))
        self.model.load_state_dict(torch.load(path / "transformer.pt", map_location="cpu"))
        self.model.eval()
        return self
