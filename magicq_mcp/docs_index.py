"""Offline docs search: project markdown docs + the MagicQ manual + our own notes. BM25, no deps."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .config import DATA, ROOT, is_forbidden_path

_WORD = re.compile(r"[0-9a-zа-я]+", re.I)


def tokenize(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(text.lower().replace("ё", "е")):
        out.append(w[:6] if len(w) > 6 else w)  # crude prefix stemming works for RU + EN
    return out


@dataclass
class Chunk:
    id: str
    source: str       # "project" | "manual" | "notes"
    title: str
    text: str
    page: int | None = None


class DocsIndex:
    def __init__(self, project_docs: list[str], manual_txt: str, manual_pdf: str):
        self.chunks: list[Chunk] = []
        self._tf: list[Counter] = []
        self._df: Counter = Counter()
        self._len: list[int] = []
        self.warnings: list[str] = []
        self._load_notes()
        for root in project_docs:
            self._load_markdown_tree(Path(root))
        self._load_manual(Path(manual_txt), Path(manual_pdf))
        self._build()

    # ---------------------------------------------------------------- loading
    def _add(self, chunk: Chunk) -> None:
        self.chunks.append(chunk)

    def _split_markdown(self, text: str, base: str, source: str) -> None:
        parts = re.split(r"(?m)^(?=#{1,3} )", text)
        buf_title = base
        for part in parts:
            if not part.strip():
                continue
            m = re.match(r"#{1,3} (.+)", part)
            title = m.group(1).strip() if m else base
            body = part
            for i in range(0, len(body), 3500):
                piece = body[i:i + 3500]
                self._add(Chunk(f"{source}:{base}#{len(self.chunks)}", source, f"{base} / {title}", piece))
            buf_title = title

    def _load_notes(self) -> None:
        for f in sorted((ROOT / "notes").glob("*.md")) if (ROOT / "notes").exists() else []:
            self._split_markdown(f.read_text(encoding="utf-8"), f.name, "notes")

    def _load_markdown_tree(self, root: Path) -> None:
        if not root.exists():
            self.warnings.append(f"docs root missing: {root}")
            return
        for f in sorted(root.rglob("*.md")):
            if is_forbidden_path(f):
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = f.relative_to(root).as_posix()
            self._split_markdown(text, rel, "project")

    def _load_manual(self, txt: Path, pdf: Path) -> None:
        if not txt.exists() and pdf.exists():
            try:
                import pymupdf  # type: ignore
                with pymupdf.open(str(pdf)) as doc, txt.open("w", encoding="utf-8") as out:
                    txt.parent.mkdir(parents=True, exist_ok=True)
                    for i, page in enumerate(doc, 1):
                        out.write(f"\n=== PAGE {i} ===\n{page.get_text()}")
            except Exception as exc:
                self.warnings.append(f"manual PDF extract failed: {exc}")
        if not txt.exists():
            self.warnings.append("manual text not available (set manual_pdf in data/config.json)")
            return
        raw = txt.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"=== PAGE (\d+) ===\n(.*?)(?==== PAGE \d+ ===|\Z)", raw, re.S):
            page, body = int(m.group(1)), m.group(2).strip()
            if len(body) < 40:
                continue
            first = next((ln.strip() for ln in body.splitlines() if len(ln.strip()) > 3), f"page {page}")
            self._add(Chunk(f"manual:p{page}", "manual", f"Manual p.{page}: {first[:70]}", body, page))

    # ----------------------------------------------------------------- search
    def _build(self) -> None:
        for c in self.chunks:
            toks = tokenize(c.title + " " + c.text)
            tf = Counter(toks)
            self._tf.append(tf)
            self._len.append(len(toks))
            for t in tf:
                self._df[t] += 1
        self._avg = (sum(self._len) / len(self._len)) if self._len else 1.0

    def search(self, query: str, scope: str = "all", limit: int = 6) -> list[dict]:
        q = tokenize(query)
        if not q or not self.chunks:
            return []
        n = len(self.chunks)
        k1, b = 1.5, 0.75
        scored = []
        for i, c in enumerate(self.chunks):
            if scope != "all" and c.source != scope:
                continue
            tf = self._tf[i]
            s = 0.0
            for t in q:
                f = tf.get(t, 0)
                if not f:
                    continue
                idf = math.log(1 + (n - self._df[t] + 0.5) / (self._df[t] + 0.5))
                s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * self._len[i] / self._avg))
            if c.source == "notes":
                s *= 1.25  # our curated notes outrank raw manual pages on ties
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        res = []
        for s, i in scored[:limit]:
            c = self.chunks[i]
            res.append({"id": c.id, "source": c.source, "title": c.title, "score": round(s, 2),
                        "snippet": self._snippet(c.text, q)})
        return res

    @staticmethod
    def _snippet(text: str, q: list[str], width: int = 520) -> str:
        low = text.lower().replace("ё", "е")
        pos = -1
        for t in q:
            pos = low.find(t)
            if pos >= 0:
                break
        start = max(0, pos - 120) if pos >= 0 else 0
        return re.sub(r"\s+", " ", text[start:start + width]).strip()

    def get(self, chunk_id: str, max_chars: int = 6000) -> dict | None:
        for c in self.chunks:
            if c.id == chunk_id:
                return {"id": c.id, "source": c.source, "title": c.title, "text": c.text[:max_chars]}
        m = re.match(r"^manual:p(\d+)$", chunk_id)
        return None if not m else None

    def manual_pages(self, first: int, last: int, max_chars: int = 12000) -> str:
        out = []
        for c in self.chunks:
            if c.source == "manual" and c.page and first <= c.page <= last:
                out.append(f"--- page {c.page} ---\n{c.text}")
        return "\n".join(out)[:max_chars]

    def stats(self) -> dict:
        by = Counter(c.source for c in self.chunks)
        return {"chunks": len(self.chunks), "by_source": dict(by), "warnings": self.warnings}
