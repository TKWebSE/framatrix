"""Bounded, offline scene vocabulary. Not a general Japanese translator.

Only complete recognized phrases are converted; never drop or guess unknown
words. No package, model, file, network, or subprocess is loaded here.
"""

import re
from unicodedata import normalize

from . import comfyui

# A small curated vocabulary for visual prompts, not machine translation.
PHRASES = {
    "海": "ocean",
    "海辺": "seashore",
    "浜辺": "beach",
    "砂浜": "sandy beach",
    "波": "ocean waves",
    "空": "sky",
    "青空": "blue sky",
    "雲": "clouds",
    "白い雲": "white clouds",
    "夕日": "sunset",
    "朝日": "sunrise",
    "夕焼け": "sunset sky",
    "星空": "starry night sky",
    "夜空": "night sky",
    "月": "moon",
    "山": "mountain",
    "森": "forest",
    "川": "river",
    "湖": "lake",
    "草原": "meadow",
    "花畑": "flower field",
    "雪景色": "snowy landscape",
    "街": "cityscape",
    "夜景": "night cityscape",
    "雨": "rain",
    "雪": "snow",
    "霧": "mist",
    "猫": "cat",
    "犬": "dog",
    "鳥": "bird",
    "桜": "cherry blossoms",
    "机": "desk",
    "ティーポット": "teapot",
    "赤いティーポットが机にある": "a red teapot on a desk",
    "海に夕日が沈む": "sun setting over the ocean",
    "海に夕日が沈んでいる": "sun setting over the ocean",
    "海に波が打ち寄せる": "waves breaking on the shore",
    "星が輝く夜空": "starry night sky",
    "夕日が沈む海": "ocean at sunset",
    "夕暮れの海": "ocean at dusk",
    "夕焼けの海": "ocean at sunset",
    "写真風": "photographic",
    "写実的": "realistic",
    "アニメ風": "anime illustration",
    "水彩画": "watercolor painting",
    "映画風": "cinematic",
}
MODIFIERS = {
    "青い": "blue",
    "赤い": "red",
    "白い": "white",
    "黒い": "black",
    "緑の": "green",
    "黄色い": "yellow",
    "紫の": "purple",
    "穏やかな": "calm",
    "静かな": "quiet",
    "美しい": "beautiful",
    "広い": "wide",
    "大きな": "large",
    "小さな": "small",
    "晴れた": "sunny",
}
NOUNS = frozenset(
    (
        "海",
        "海辺",
        "浜辺",
        "砂浜",
        "空",
        "雲",
        "山",
        "森",
        "川",
        "湖",
        "草原",
        "花畑",
        "街",
        "猫",
        "犬",
        "鳥",
        "月",
        "机",
        "ティーポット",
    )
)
TIMES = {"朝の": "in the morning", "昼の": "at midday", "夜の": "at night", "夕暮れの": "at dusk"}


def valid_source(text):
    return (
        isinstance(text, str)
        and 0 < len(text) <= comfyui.MAX_PROMPT
        and bool(text.strip())
        and all(c == "\n" or c.isprintable() for c in text)
        and "embedding:" not in normalize("NFKC", text).lower()
    )


def _phrase(text):
    if text in PHRASES:
        return PHRASES[text]
    for prefix, suffix in TIMES.items():
        noun = text.removeprefix(prefix)
        if noun != text and noun in NOUNS:
            return f"{PHRASES[noun]} {suffix}"
    for prefix, adjective in MODIFIERS.items():
        noun = text.removeprefix(prefix)
        if noun != text and noun in NOUNS:
            return f"{adjective} {PHRASES[noun]}"
    if comfyui.valid_prompt(text):
        return text
    raise comfyui.ComfyError(
        "この日本語は簡易辞書の対応範囲外です。一般文の翻訳モデルは未導入です。"
        "例：海、青い海、夕暮れの海、森、星空。英語でも直接入力できます。"
    )


def resolve(text):
    """Return the complete model-ready prompt and whether dictionary conversion occurred."""
    if not valid_source(text):
        raise comfyui.ComfyError("場面の文章は1〜500文字で入力してください。禁止された指示は使えません。")
    if not comfyui.japanese(text):
        if not comfyui.valid_prompt(text):
            raise comfyui.ComfyError("モデルに送る文章が不正です。")
        return text, False
    parts = re.split(r"[、,。\n]+", normalize("NFKC", text).strip())
    words = [part.strip() for part in parts if part.strip()]
    if not words:
        raise comfyui.ComfyError("場面の文章を入力してください。")
    result = ", ".join(_phrase(word) for word in words)
    if not comfyui.valid_prompt(result):
        raise comfyui.ComfyError("変換後の文章が500文字を超えたか不正です。短くしてください。")
    return result, True
