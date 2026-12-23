"""Offline Russian/English command grammar -> a plan of Engine calls. No LLM, no network.

Examples it understands:
  "выбери группы 1 2 3 4 круг наружу ширина 50 скорость 120"
  "группа 1 позиция 5"                       "groups 12 14 colour 7 intensity 80"
  "группы с 1 по 8 диммер чейз вперёд по всем"
  "запиши на плейбек 3"                        "go playback 2"            "блэкаут"
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..fxwords import DIR_INFO, KIND_INFO, norm as _norm

# ----------------------------------------------------------------- numbers
_RU_UNITS = {"ноль": 0, "нуль": 0, "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
             "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
             "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17,
             "восемнадцать": 18, "девятнадцать": 19}
_RU_TENS = {"двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70,
            "восемьдесят": 80, "девяносто": 90}
_RU_HUND = {"сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500, "шестьсот": 600,
            "семьсот": 700, "восемьсот": 800, "девятьсот": 900}
_EN_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
             "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
UNITS = {**_RU_UNITS, **_EN_UNITS}
TENS = {**_RU_TENS, **_EN_TENS}
HUND = {**_RU_HUND, "hundred": 100}


def _numberize(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in HUND or t in TENS or t in UNITS:
            total, stage, j = 0, 3, i  # stage: 3 hundreds, 2 tens, 1 units (must not go back up)
            while j < len(tokens):
                w = tokens[j]
                if w in HUND and stage >= 3:
                    total += HUND[w]; stage = 2
                elif w in TENS and stage >= 2:
                    total += TENS[w]; stage = 1
                elif w in UNITS and stage >= 1 and not (UNITS[w] >= 10 and stage < 3 and total % 100):
                    total += UNITS[w]; stage = 0
                    j += 1
                    break
                else:
                    break
                j += 1
            if j == i:
                out.append(t); i += 1
            else:
                out.append(str(total)); i = j
        else:
            out.append(t); i += 1
    return out


def tokenize(text: str) -> list[str]:
    s = text.lower().replace("ё", "е")
    s = re.sub(r"(\d)\s*(?:-?(?:й|я|ю|ая|ой|го))\b", r"\1", s)       # "1-й"
    s = re.sub(r"(\d+)\s*%", r"\1 процентов", s)
    s = re.sub(r"(\d)\.(\d)", r"\1_\2", s)                          # keep 2.5
    s = re.sub(r"[^\w_%]+", " ", s)
    toks = s.split()
    return [t.replace("_", ".") for t in _numberize(toks)]


def _is_num(t: str) -> bool:
    return bool(re.fullmatch(r"\d+(\.\d+)?", t))


# -------------------------------------------------------------- vocabularies
GROUP_W = ("групп", "group", "grp", "гр")
POS_W = ("позици", "position", "pos")
COL_W = ("цвет", "colour", "color", "col", "колор")
BEAM_W = ("бим", "beam", "луч")
PAL_STOP = {"палитра", "палитру", "палитры", "палету", "палета", "палеты", "палитре", "palette", "preset", "пресет", "номер",
            "number", "на", "to", "в", "in", "the", "№", "по", "с", "из", "of", "поставь", "поставить", "установи"}
INT_W = ("яркост", "интенсивн", "intensity", "dimmer", "диммер", "уровен", "level", "brightness")
SPEED_W = ("скорост", "speed", "bpm", "бпм", "темп", "tempo")
WIDTH_W = ("ширин", "width", "wide", "размер", "size")
CONNECT = {"и", "and", "потом", "then", "затем", "следом", "дальше", "после", "плюс", "plus", "также", "еще"}

_DIM_AMBIGUOUS = {"dim", "dimmer", "intensity", "яркость", "диммер", "интенсивность"}  # also plain intensity words
_DIM_EXTRA = ["dim chase", "dimmer chase", "dim fx", "dimmer fx", "диммер чейз", "диммер эффект", "чейз яркости",
              "dim effect", "dimmer effect", "яркостной эффект"]
_KIND_ALIASES: list[tuple[str, str]] = sorted(
    ((_norm(a), k) for k, names in KIND_INFO.items()
     for a in [x for x in names + [k] if not (k == "dim chase" and _norm(x) in _DIM_AMBIGUOUS)] + (_DIM_EXTRA if k == "dim chase" else [])),
    key=lambda x: -len(x[0]))
_DIR_ALIASES = sorted(((_norm(a), k) for k, names in DIR_INFO.items() for a in [*names, k] if len(a) > 2), key=lambda x: -len(x[0]))
# spread words must not collide with the "group(s)" keyword used to select groups
_SPREAD_ALIASES = sorted(
    ((_norm(a), k) for k, names in {"within": ["within", "within groups", "внутри групп", "в пределах групп"],
                                    "groups": ["по группам", "by groups", "per group", "group spread"],
                                    "all": ["all", "all chans", "all fixtures", "по всем", "всеми"]}.items() for a in names),
    key=lambda x: -len(x[0]))


# ------------------------------------------------------------ rig vocabulary (editable: data/voice_aliases.json)
import json as _json
from pathlib import Path as _Path

# {"groups": {"spots": [ids], "strobes": [ids], "bars": [ids]}, "colours": {"<prefix of a colour word>": <colour palette id>}}
DEFAULT_RIG: dict = {"groups": {}, "colours": {}}      # nothing is assumed about the rig: see data/voice_aliases.example.json
_RIG_FILE = _Path(__file__).resolve().parents[2] / "data" / "voice_aliases.json"


def _load_rig() -> dict:
    rig = {"groups": dict(DEFAULT_RIG["groups"]), "colours": dict(DEFAULT_RIG["colours"])}
    try:
        user = _json.loads(_RIG_FILE.read_text(encoding="utf-8"))
        rig["groups"].update({k: [int(x) for x in v] for k, v in user.get("groups", {}).items()})
        rig["colours"].update({k.lower(): int(v) for k, v in user.get("colours", {}).items()})
    except (OSError, ValueError):
        pass
    return rig


RIG = _load_rig()
_RIG_WORDS = {"spots": r"(?:спот\w*|spots?)", "strobes": r"(?:строб\w*|strobes?)",
              "bars": r"(?:(?:лэд|лед|led)\s*-?\s*бар\w*|бар(?:ы|ов|а)?|(?:led\s*)?bars?)"}


def expand_rig(text: str) -> str:
    """'выбери споты и стробы' -> 'выбери группы 1 2 ... 5 6 ...' (so the normal group grammar applies)."""
    low = text.lower().replace("ё", "е")
    for name, rx in _RIG_WORDS.items():
        ids = " ".join(str(g) for g in RIG["groups"].get(name, []))
        if ids:
            low = _re_sub(rf"(?<![\w]){rx}(?![\w])", f"группы {ids}", low)
    # "группы A и группы B" -> one group list
    return _re_sub(r"(\d)\s+(?:и|and|плюс|plus|\+|,)?\s*групп\w*\s+(?=\d)", r"\1 ", low)


def _re_sub(pat: str, rep: str, text: str) -> str:
    return re.sub(pat, rep, text)


def _colour_by_name(tokens: list[str]) -> int | None:
    for t in tokens:
        if t.isdigit():
            continue
        for pref, pid in RIG["colours"].items():
            if t.startswith(pref) and (len(pref) >= 3 or t == pref):
                return pid
    return None


@dataclass
class Plan:
    ok: bool
    calls: list[dict] = field(default_factory=list)
    summary: str = ""
    needs_confirm: bool = False
    error: str | None = None


def _starts(tok: str, words: tuple[str, ...]) -> bool:
    return any(tok.startswith(w) for w in words)


def _find_phrase(text: str, aliases: list[tuple[str, str]]) -> str | None:
    padded = f" {text} "
    for alias, key in aliases:
        if f" {alias} " in padded or (len(alias) >= 4 and f" {alias}" in padded and alias.isascii() is False):
            return key
    return None


def _first_number_after(tokens: list[str], idx: int, window: int = 4) -> tuple[str | None, int]:
    for j in range(idx + 1, min(len(tokens), idx + 1 + window)):
        t = tokens[j]
        if _is_num(t):
            return t, j
        if t in PAL_STOP or t.startswith("процент") or t in ("на", "to"):
            continue
        break
    return None, idx


def _groups(tokens: list[str]) -> list[int]:
    ids: list[int] = []
    i = 0
    while i < len(tokens):
        if _starts(tokens[i], GROUP_W):
            j = i + 1
            while j < len(tokens):
                t = tokens[j]
                if _is_num(t) and "." not in t:
                    # range: "с 1 по 8", "from 1 to 8", "1 до 8"
                    if j + 2 < len(tokens) and tokens[j + 1] in ("по", "до", "to", "thru", "through") and _is_num(tokens[j + 2]):
                        a, b = int(t), int(tokens[j + 2])
                        ids += list(range(a, b + 1)) if a <= b else list(range(a, b - 1, -1))
                        j += 3
                        continue
                    ids.append(int(t)); j += 1
                elif t in ("с", "from") and j + 1 < len(tokens) and _is_num(tokens[j + 1]):
                    j += 1
                elif t in CONNECT and j + 1 < len(tokens) and _is_num(tokens[j + 1]):
                    j += 1
                elif _starts(t, GROUP_W):
                    j += 1  # "группа 5 группа 6"
                else:
                    break
            i = j
        else:
            i += 1
    seen: set[int] = set()
    return [g for g in ids if not (g in seen or seen.add(g))]


def _typed_palette(tokens: list[str], words: tuple[str, ...]) -> int | None:
    for i, t in enumerate(tokens):
        if _starts(t, words) and not (words is COL_W and t in ("колонка",)):
            n, _ = _first_number_after(tokens, i)
            if n and "." not in n:
                return int(n)
    return None


def _number_near(tokens: list[str], words: tuple[str, ...], window: int = 3) -> int | None:
    for i, t in enumerate(tokens):
        if _starts(t, words):
            n, _ = _first_number_after(tokens, i, window)
            if n:
                return int(float(n))
    return None


def _clause_to_step(tokens: list[str]) -> dict:
    step: dict = {}
    text = " ".join(tokens)
    groups = _groups(tokens)
    if groups:
        step["groups"] = groups
    for key, words in (("position", POS_W), ("colour", COL_W), ("beam", BEAM_W)):
        v = _typed_palette(tokens, words)
        if v is not None:
            step[key] = v
    if "colour" not in step:
        cname = _colour_by_name(tokens)
        if cname is not None:
            step["colour"] = cname
    # intensity: "яркость 80" or "80 процентов"
    inten = _number_near(tokens, INT_W)
    if inten is None:
        for i, t in enumerate(tokens):
            if t.startswith("процент") or t == "percent":
                if i > 0 and _is_num(tokens[i - 1]):
                    inten = int(float(tokens[i - 1]))
    if inten is None and re.search(r"\b(полная яркость|на полную|на фулл|full)\b", text):
        inten = 100
    if inten is not None:
        step["intensity"] = max(0, min(100, inten))
    if re.search(r"\b(locate|локейт|локат)\w*", text):
        step["locate"] = True
    kind = _find_phrase(text, _KIND_ALIASES)
    if kind:
        fx: dict = {"kind": kind}
        d = _find_phrase(text, _DIR_ALIASES)
        if d:
            fx["direction"] = d
        s = _find_phrase(text, _SPREAD_ALIASES)
        if s:
            fx["spread"] = s
        w = _number_near(tokens, WIDTH_W)
        if w is not None:
            fx["width"] = w
        sec = re.search(r"\b(?:скорост\w*|speed|период)\s*(\d+(?:[.,]\d+)?)\s*(?:сек\w*|с|s|sec\w*|seconds?)\b", text)
        if sec:                                   # "скорость 0.5 секунды" = seconds per cycle, not BPM
            fx["speed"] = float(sec.group(1).replace(",", "."))
        else:
            bpm = _number_near(tokens, SPEED_W)
            if bpm is not None:
                fx["bpm"] = bpm
        sm = re.search(r"\b(?:sp|спид мастер\w*|speed master)\s*(\d)\b", text)
        if sm:
            fx["speed_master"] = int(sm.group(1))
        step["fx"] = fx
    return step


_STEP_KEYS = ("position", "colour", "beam", "intensity", "fx", "locate")


def _split_clauses(tokens: list[str]) -> list[list[str]]:
    starts = [i for i, t in enumerate(tokens) if _starts(t, GROUP_W) and (i == 0 or not _starts(tokens[i - 1], GROUP_W))
              and not (i > 0 and tokens[i - 1] in ("по", "by"))      # "по группам" is a spread, not a new group list
              and not (i > 0 and _is_num(tokens[i - 1]) and False)]
    # a new clause starts only at a group keyword that follows a non-group-number context
    clauses: list[list[str]] = []
    if not starts:
        return [tokens]
    pre = tokens[:starts[0]]
    bounds = starts + [len(tokens)]
    for a, b in zip(bounds, bounds[1:]):
        clauses.append(tokens[a:b])
    if pre:
        clauses.insert(0, pre)
    return clauses


def _parse_look(tokens: list[str]) -> list[dict]:
    clauses = _split_clauses(tokens)
    steps = [(_clause_to_step(c)) for c in clauses]
    # preamble without groups: "сделай круг наружу ... для групп 1 2" -> merge into the first group step
    merged: list[dict] = []
    carry: dict = {}
    for s in steps:
        if "groups" not in s:
            carry.update({k: v for k, v in s.items() if k in _STEP_KEYS})
        else:
            for k, v in carry.items():
                s.setdefault(k, v)
            carry = {}
            merged.append(s)
    if carry and merged:
        for k, v in carry.items():
            merged[-1].setdefault(k, v)
    elif carry:                      # no groups at all: the step acts on the CURRENT selection
        merged.append(carry)
    return merged


# --------------------------------------------------------------- full parse
PB_W = ("плейбек", "плэйбек", "playback", "pb", "плей")
RECORD_W = ("запиш", "записать", "record", "сохран", "save", "store", "залей")


def _pb_number(tokens: list[str]) -> int | None:
    for i, t in enumerate(tokens):
        if any(t.startswith(w) for w in PB_W):
            n, _ = _first_number_after(tokens, i, 2)
            if n:
                return int(float(n))
    return None


def parse(text: str) -> Plan:
    text = expand_rig(text)
    tokens = tokenize(text)
    if not tokens:
        return Plan(False, error="empty")
    ru = bool(re.search(r"[а-я]", text.lower()))
    joined = " ".join(tokens)
    has = lambda *ws: any(w in joined for w in ws)  # noqa: E731

    # ---- global one-shot commands (no look building)
    if re.search(r"\b(?:сними|сбрось|сброс|убери|отмени|снять|сними с)\s+(?:выделени\w*|выбор\w*|селект\w*)|\bdeselect\b|\bunselect\b|\bничего не выбран", joined):
        return Plan(True, [{"tool": "deselect_all", "args": {}}], "Выделение снято" if ru else "Selection cleared")
    if re.search(r"\b(блэкаут|блекаут|затемнен\w*|blackout|black out)\b", joined):
        off = has("сними", "выключи", "отключи", "убери", "off", "отмени", "снять", "release")
        return Plan(True, [{"tool": "blackout", "args": {"on": not off}}],
                    ("Блэкаут выключен" if off else "Блэкаут включён") if ru else f"Blackout {'off' if off else 'on'}")
    if re.search(r"\b(очист\w*|сброс\w*|clear|reset|убери эффект\w*|сними эффект\w*|fx off|stop fx|останови эффект\w*|убери все)\b", joined) \
            and not any(_starts(t, GROUP_W) for t in tokens):
        return Plan(True, [{"tool": "clear_programmer", "args": {}}], "Программатор очищен" if ru else "Programmer cleared")
    pbn = _pb_number(tokens)
    page = next((int(tokens[i + 1]) for i, t in enumerate(tokens[:-1]) if t in ("страница", "страницу", "page") and _is_num(tokens[i + 1])), None)
    if page is not None and pbn is None:
        return Plan(True, [{"tool": "playback", "args": {"action": "page", "page": page}}], f"Страница {page}" if ru else f"Page {page}")

    wants_record = any(any(t.startswith(w) for w in RECORD_W) for t in tokens)
    if wants_record and pbn is not None and not has("go ", "гоу"):
        cue = next((t for i, t in enumerate(tokens[:-1]) if t in ("кью", "cue", "q") and _is_num(tokens[i + 1]) for t in [tokens[i + 1]]), None)
        mode = "replace" if has("замен", "перезапиш", "replace", "overwrite") else "merge" if has("добавь в", "merge", "дополни") else "new"
        # allow "... запиши на плейбек 3" appended to a look
        calls: list[dict] = []
        steps = _parse_look(tokens) if any(_starts(t, GROUP_W) for t in tokens) else []
        rec = {"pb": pbn, "mode": mode, **({"cue": cue} if cue else {})}
        if steps:
            calls.append({"tool": "apply_look", "args": {"steps": steps, "record": rec, "clear_after": True}})
        else:
            calls.append({"tool": "record_cue", "args": {"pb": pbn, "mode": mode, **({"cue": cue} if cue else {})}})
        return Plan(True, calls, (f"Записать на PB{pbn}" if ru else f"Record to PB{pbn}"), needs_confirm=True)

    if pbn is not None and not any(_starts(t, GROUP_W) for t in tokens):
        if has("jump", "прыгни", "перейди на кью", "кью", "cue"):
            cue = next((tokens[i + 1] for i, t in enumerate(tokens[:-1]) if t in ("кью", "cue", "q") and _is_num(tokens[i + 1])), None)
            if cue:
                return Plan(True, [{"tool": "playback", "args": {"action": "jump", "pb": pbn, "cue": cue}}], f"PB{pbn} → cue {cue}")
        lvl = re.search(r"(?:уровень|level|фейдер|fader|на)\s+(\d{1,3})", joined)
        simple = [
            (("go", "гоу", "запусти", "старт", "следующ", "next", "вперед", "play", "пуск"), "go"),
            (("стоп", "stop", "назад", "back", "пауза", "pause"), "back"),
            (("отпусти", "release", "выключи", "погаси", "off"), "release"),
            (("включи", "активируй", "activate", "on"), "activate"),
            (("вспышк", "flash"), "flash"),
        ]
        if lvl and has("уровень", "level", "фейдер", "fader") :
            return Plan(True, [{"tool": "playback", "args": {"action": "level", "pb": pbn, "level": int(lvl.group(1))}}],
                        f"PB{pbn} уровень {lvl.group(1)}%" if ru else f"PB{pbn} level {lvl.group(1)}%")
        for words, action in simple:
            if any(re.search(rf"(?:^| ){re.escape(w)}", joined) for w in words):
                return Plan(True, [{"tool": "playback", "args": {"action": action, "pb": pbn}}], f"PB{pbn} {action}")

    bpm_only = re.search(r"\b(?:bpm|бпм|темп\w*|tempo|tap)\s*(?:на|to)?\s*(\d{2,3})\b", joined)
    if bpm_only and not any(_starts(t, GROUP_W) for t in tokens) and _find_phrase(joined, _KIND_ALIASES) is None:
        sm = re.search(r"\b(?:sp|спид мастер\w*|speed master)\s*(\d)\b", joined)
        return Plan(True, [{"tool": "set_bpm", "args": {"bpm": float(bpm_only.group(1)), "speed_master": int(sm.group(1)) if sm else 3}}],
                    f"Темп {bpm_only.group(1)} BPM" if ru else f"Tempo {bpm_only.group(1)} BPM")

    # ---- look building
    steps = _parse_look(tokens)
    steps = [s for s in steps if any(k in s for k in ("groups",) + _STEP_KEYS)]
    if not steps:
        return Plan(False, error="не понял команду (нужна группа / плейбек / действие)" if ru else "could not understand (need a group / playback / action)")
    bits = []
    for s in steps:
        b = ("G" + "+".join(str(g) for g in s["groups"])) if s.get("groups") else "выбранные"
        if "position" in s: b += f" pos{s['position']}"
        if "colour" in s: b += f" col{s['colour']}"
        if "beam" in s: b += f" beam{s['beam']}"
        if "intensity" in s: b += f" @{s['intensity']}%"
        if "fx" in s: b += " fx:" + "/".join(str(v) for v in s["fx"].values())
        bits.append(b)
    return Plan(True, [{"tool": "apply_look", "args": {"steps": steps}}], " ; ".join(bits))
