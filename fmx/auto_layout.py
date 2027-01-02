"""Shared output geometry for local auto-generation templates."""

from .model import require

PORTRAIT = "portrait"
LANDSCAPE = "landscape"
OPTIONS = (
    (PORTRAIT, "縦型  9:16  (1080 × 1920)"),
    (LANDSCAPE, "横型  16:9  (1920 × 1080)"),
)


def dimensions(direction):
    require(type(direction) is str and direction in (PORTRAIT, LANDSCAPE), "動画の向きを選んでください。")
    return (1920, 1080) if direction == LANDSCAPE else (1080, 1920)


def fit_scale(asset, canvas, box):
    """Scale the renderer's native contain fit into a smaller centered safe box."""
    width, height = canvas
    bw, bh = box
    require(asset.width > 0 and asset.height > 0, "画像の解像度が不正です。")
    native = min(width / asset.width, height / asset.height)
    return min(bw / asset.width, bh / asset.height) / native


def direction_combo(combo, name):
    result = combo([], name)
    result.setAccessibleName("動画の向き・解像度")
    for value, label in OPTIONS:
        result.addItem(label, value)
    return result
