"""Store only numeric edits, tied to a validated local query. Never replay a project-supplied HTTP body."""

import hashlib
import json
import re
from copy import deepcopy

from . import voicevox as vv


def check_data(raw):
    vv.check(type(raw) is str and 0 < len(raw) <= 100000)
    data = vv.decode(raw.encode())
    vv.check(type(data) is list and len(data) == 2)
    digest, rows = data
    vv.check(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest))
    vv.check(type(rows) is list and 1 <= len(rows) <= 1024)
    total = 0
    for row in rows:
        vv.check(type(row) is list and len(row) == 3)
        nucleus, pause, notes = row
        vv.check(type(notes) is list and type(nucleus) is int and 1 <= nucleus <= len(notes))
        total += len(notes)
        vv.check(total <= 2048 and type(pause) in (float, int) and 0 <= pause <= 5)
        vv.check(all(type(v) in (float, int) and 0 <= v <= 20 for v in notes))
    return digest, rows


def check_duration(query):
    seconds = query["prePhonemeLength"] + query["postPhonemeLength"]
    for p in query["accent_phrases"]:
        seconds += sum((m["consonant_length"] or 0) + m["vowel_length"] for m in p["moras"])
        if p["pause_mora"]:
            seconds += p["pause_mora"]["vowel_length"] * query.get("pauseLengthScale", 1)
    vv.check(seconds / query["speedScale"] <= 180)


def rows_of(query):
    return [
        [
            p["accent"],
            p["pause_mora"]["vowel_length"] if p["pause_mora"] else 0,
            [m["pitch"] for m in p["moras"]],
        ]
        for p in query["accent_phrases"]
    ]


def encode(base, rows):
    return json.dumps([hashlib.sha256(base).hexdigest(), rows], allow_nan=False, separators=(",", ":"))


def apply(base, raw):
    digest, rows = check_data(raw)
    if digest != hashlib.sha256(base).hexdigest():
        raise vv.VoiceError("読みが変わりました。「アクセント編集」で初期化してください。")
    query = vv.decode(base)
    vv.check(len(rows) == len(query["accent_phrases"]))
    query.pop("pauseLength", None)
    query["pauseLengthScale"] = 1.0
    for p, (n, pause, pitches) in zip(query["accent_phrases"], rows, strict=True):
        p["accent"] = n
        p["pause_mora"] = dict(text="、", vowel="pau", vowel_length=pause, pitch=0) if pause else None
        vv.check(len(pitches) == len(p["moras"]))
        for m, value in zip(p["moras"], pitches, strict=True):
            m["pitch"] = value
    result = vv.query_body(query)
    check_duration(vv.decode(result))
    return result


def adjust(engine, style, base, old, rows):
    body = apply(base, encode(base, rows))
    if any(a[0] != b[0] for a, b in zip(old, rows, strict=True)):
        phrases = vv.decode(body)["accent_phrases"]
        payload = json.dumps(phrases, ensure_ascii=False).encode()
        vv.check(len(payload) <= vv.MAX_JSON)
        updated = vv.decode(engine._request("POST", f"/mora_pitch?speaker={style}", payload))
        vv.check(type(updated) is list and len(updated) == len(phrases))
        check = deepcopy(phrases)
        for i, (phrase, result) in enumerate(zip(check, updated, strict=True)):
            vv.check(
                type(result) is dict
                and type(result.get("moras")) is list
                and len(result["moras"]) == len(phrase["moras"])
            )
            for j, (m, r) in enumerate(zip(phrase["moras"], result["moras"], strict=True)):
                vv.check(type(r) is dict)
                m["pitch"] = vv.numeric(r, "pitch", 0, 20)
                vv.check(m == r)
                if old[i][0] != rows[i][0] and old[i][2][j] == rows[i][2][j]:
                    rows[i][2][j] = m["pitch"]
            vv.check(phrase == result)
    tuned = encode(base, rows)
    apply(base, tuned)
    return tuned
