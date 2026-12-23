"""Russian / English words for the STANDARD MagicQ FX. Keys are the names MagicQ itself uses in Prog > View FX."""
from __future__ import annotations

import re

KIND_INFO: dict[str, list[str]] = {
    "dim chase": ["dim", "dimmer", "intensity", "chase", "dimmer chase", "диммер чейз", "димер чейз", "димм чейз",
                  "яркость", "диммер", "интенсивность", "чейз", "волна"],
    "pan": ["пан", "панорама", "качание"],
    "tilt": ["тилт", "наклон"],
    "circle": ["круг", "окружность", "кружок"],
    "square": ["квадрат"],
    "diamond": ["ромб"],
    "figof8": ["figure 8", "figure8", "figure of 8", "figure eight", "восьмерка"],
    "figof8vert": ["vertical figure 8", "vertical eight", "вертикальная восьмерка"],
}
DIR_INFO: dict[str, list[str]] = {
    "centre out": ["out", "outward", "outwards", "center out", "центр наружу", "центр аут", "из центра", "наружу", "от центра"],
    "centre in": ["in", "inward", "inwards", "center in", "центр внутрь", "центр ин", "в центр", "внутрь", "к центру"],
    "fwd": ["forward", "forwards", "вперед", "прямо", "слева направо"],
    "fwd bounce": ["bounce", "forward bounce", "ping pong", "туда обратно", "пинг понг", "отскок", "маятник"],
}
SPREAD_INFO: dict[str, list[str]] = {
    "within": ["within groups", "внутри групп", "внутри"],
    "groups": ["group", "по группам", "группы", "группа"],
    "all": ["all chans", "все", "по всем"],
}


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("ё", "е").replace("_", " ").replace("-", " ")).strip()


def lookup(table: dict[str, list[str]], value: str, what: str) -> str:
    v = norm(str(value))
    for key, names in table.items():
        if v == key or v in {norm(n) for n in names}:
            return key
    raise ValueError(f"unknown {what}: {value!r}; known: {', '.join(table)}")
