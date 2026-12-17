"""JEPA-style self-supervised pretraining of the note encoder on *unlabeled* notes.

Joint-Embedding Predictive Architecture (I-JEPA / V-JEPA, adapted to text):

* a **context encoder** reads the note with several contiguous spans masked out;
* a **target encoder** (an exponential moving average of the context encoder,
  with no gradients) reads the full note;
* a small **predictor** has to predict the target encoder's representations of
  the masked spans from the context, in embedding space. It never reconstructs tokens.

Predicting in latent space pushes the encoder to learn what a span *means*
("CKD 3b" ≈ "chronic kidney disease stage 3b") without spending capacity on
surface form. The payoff is largest when you have many unlabeled notes and few
coded ones, which is the usual situation when onboarding a new client or
specialty. The context encoder's weights then initialise the supervised
transformer (`TransformerCoder.fit(pretrained=...)`).

JEPA is established for images and video. For clinical text it is
experimental; `experiments/jepa_ablation.py` measures whether it helps.
"""

from __future__ import annotations

import copy
import math
import random

import numpy as np
import torch
from torch import nn

from ..text import Vocab
from .transformer import LabelAttentionTransformer, TransformerConfig, _pad


class Predictor(nn.Module):
    def __init__(self, d: int, max_len: int, layers: int = 1, heads: int = 4):
        super().__init__()
        self.pos = nn.Embedding(max_len, d)
        self.mask_query = nn.Parameter(torch.zeros(d))
        layer = nn.TransformerEncoderLayer(d, heads, 2 * d, 0.0, batch_first=True, norm_first=True)
        self.net = nn.TransformerEncoder(layer, layers, enable_nested_tensor=False)
        self.out = nn.Linear(d, d)
        nn.init.normal_(self.mask_query, std=0.02)

    def forward(self, ctx: torch.Tensor, target_mask: torch.Tensor, pad: torch.Tensor) -> torch.Tensor:
        pos = torch.arange(ctx.size(1), device=ctx.device).unsqueeze(0)
        x = torch.where(target_mask.unsqueeze(-1), self.mask_query.expand_as(ctx), ctx) + self.pos(pos)
        return self.out(self.net(x, src_key_padding_mask=pad))


def _span_mask(lengths: list[int], T: int, ratio: float, rng: random.Random) -> torch.Tensor:
    """Mask ~ratio of each sequence in 2-4 contiguous blocks (JEPA uses large blocks, not single tokens)."""
    m = torch.zeros(len(lengths), T, dtype=torch.bool)
    for i, n in enumerate(lengths):
        budget = max(1, int(n * ratio))
        blocks = rng.randint(2, 4)
        for _ in range(blocks):
            span = max(1, budget // blocks + rng.randint(-2, 2))
            if n - span <= 1:
                continue
            s = rng.randint(1, n - span)
            m[i, s : s + span] = True
    return m


def pretrain_jepa(texts: list[str], vocab: Vocab, cfg: TransformerConfig, epochs: int = 5,
                  mask_ratio: float = 0.3, ema: float = 0.996, lr: float = 1e-3, batch_size: int = 32,
                  n_labels_placeholder: int = 1, log=print) -> tuple[dict, list[float]]:
    """Returns (encoder state_dict for LabelAttentionTransformer, per-epoch losses)."""
    torch.manual_seed(cfg.seed)
    rng = random.Random(cfg.seed)
    student = LabelAttentionTransformer(len(vocab), n_labels_placeholder, cfg)
    teacher = copy.deepcopy(student)
    for p in teacher.parameters():
        p.requires_grad_(False)
    predictor = Predictor(cfg.d_model, cfg.max_len)
    enc_params = [p for n, p in student.named_parameters() if n.split(".")[0] in {"tok", "pos", "encoder", "norm"}]
    mask_token = nn.Parameter(torch.zeros(cfg.d_model))
    params = enc_params + list(predictor.parameters()) + [mask_token]
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.04)
    X = [vocab.encode(t, cfg.max_len)[0] for t in texts]
    steps = max(1, epochs * math.ceil(len(X) / batch_size))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps,
                                                pct_start=0.1 if steps >= 30 else 0.3)
    losses = []
    step = 0
    for ep in range(epochs):
        order = list(range(len(X)))
        rng.shuffle(order)
        total, count = 0.0, 0
        student.train()
        predictor.train()
        for b in range(0, len(order), batch_size):
            batch = [X[i] for i in order[b : b + batch_size]]
            ids = _pad(batch)
            pad = ids == 0
            tmask = _span_mask([len(x) for x in batch], ids.size(1), mask_ratio, rng) & ~pad
            if not tmask.any():
                continue
            with torch.no_grad():
                target = teacher.encode(ids)
                target = nn.functional.layer_norm(target, target.shape[-1:])
            ctx = student.encode(ids, replace=tmask, replace_with=mask_token)
            pred = predictor(ctx, tmask, pad)
            loss = nn.functional.smooth_l1_loss(pred[tmask], target[tmask])
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            step += 1
            # EMA teacher; momentum ramps from `ema` towards 1.0 (as in I-JEPA)
            m = 1.0 - (1.0 - ema) * (math.cos(math.pi * step / steps) + 1) / 2
            with torch.no_grad():
                for pt, ps in zip(teacher.parameters(), student.parameters()):
                    pt.mul_(m).add_(ps.detach(), alpha=1 - m)
            total += loss.item() * len(batch)
            count += len(batch)
        losses.append(total / max(1, count))
        log(f"  JEPA epoch {ep + 1}/{epochs}  latent-prediction loss {losses[-1]:.4f}")
    # Sanity signal against representation collapse: average std of token states across a batch.
    with torch.no_grad():
        ids = _pad(X[: min(64, len(X))])
        h = student.encode(ids)[ids != 0]
        log(f"  JEPA representation std {float(h.std(0).mean()):.3f} (near 0 would mean collapse)")
    return student.encoder_state(), losses
