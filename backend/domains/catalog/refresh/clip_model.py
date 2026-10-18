"""Shared CLIP model loading for the Card Scan feature's image-embedding
match (see clip_embed.py, routers/scan.py, and documentation/decisions.md's
"Card Scan Recognition"). Mirrors the model/weights choice of the
`ml_pkm_card` prototype this feature was ported in from -- zero-training,
frozen CLIP embeddings + cosine similarity, no fine-tuning.
"""

import open_clip
import torch

MODEL_NAME = "ViT-B-32-quickgelu"
PRETRAINED = "openai"

_MODEL = None
_PREPROCESS = None
_DEVICE = None


def load_model():
    """Loads (once) and returns (model, preprocess, device). Cached at
    module level -- CLIP's weights are loaded from disk/HF cache once per
    process, not once per request or per backfill row."""
    global _MODEL, _PREPROCESS, _DEVICE
    if _MODEL is None:
        _DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
        _MODEL, _, _PREPROCESS = open_clip.create_model_and_transforms(
            MODEL_NAME, pretrained=PRETRAINED
        )
        _MODEL.eval().to(_DEVICE)
    return _MODEL, _PREPROCESS, _DEVICE
