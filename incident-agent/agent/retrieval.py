"""Postmortem retrieval behind a ``Retriever`` interface (D-03: BM25, no Qdrant, no
embeddings).

Each postmortem is split into its Symptoms / Cause / Fix sections (FR-12). Every chunk is
indexed together with the title, services and alerts header so short sections still
match on the alert name. Search scores chunks with Okapi BM25, keeps the best chunk per
document and drops documents below ``min_score`` (FR-13).
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

SECTIONS = ("symptoms", "cause", "fix")

_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_STOP_WORDS = """a an and are as at be been but by for from has have in into is it its of on or so
    that the their then there these this to was were when which while with not no after
    before during every all any our we they them than also only"""
_STOP = frozenset(_STOP_WORDS.split())


def _stem(tok: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(tok) > len(suffix) + 3 and tok.endswith(suffix):
            return tok[: -len(suffix)]
    return tok


def tokenize(text: str) -> list[str]:
    """Lowercased words, plus camel-case parts of identifiers (SmarthrPodOOMKilled ->
    smarthrpodoomkilled, smarthr, pod, oom, killed), light suffix stemming, no stopwords."""
    out: list[str] = []
    for word in _WORD_RE.findall(text):
        parts = [word]
        camel = _CAMEL_RE.findall(word)
        if len(camel) > 1:
            parts += camel
        for p in parts:
            tok = p.lower()
            if tok in _STOP or len(tok) < 2:
                continue
            out.append(_stem(tok))
    return out


@dataclass
class Chunk:
    doc_id: str
    section: str
    text: str
    tokens: list[str] = field(default_factory=list)


@dataclass
class Postmortem:
    doc_id: str  # file name, e.g. pm-001-employee-oomkilled-export.md
    title: str
    header: dict[str, str]
    sections: dict[str, str]


@dataclass
class Hit:
    doc_id: str
    title: str
    score: float
    section: str
    cause: str
    fix: str


class Retriever(Protocol):
    version: str

    def search(self, query: str, k: int = 3) -> list[Hit]: ...


def parse_postmortem(path: Path) -> Postmortem:
    title, header, sections = path.stem, {}, {}
    current: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if current:
            sections[current] = "\n".join(buf).strip()

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            current, buf = line[3:].strip().lower(), []
        elif current:
            buf.append(line)
        elif line.startswith("- ") and ":" in line:
            key, value = line[2:].split(":", 1)
            header[key.strip().lower()] = value.strip()
    flush()
    missing = [s for s in SECTIONS if not sections.get(s)]
    if missing:
        raise ValueError(f"{path.name}: missing sections {missing}")
    return Postmortem(path.name, title, header, sections)


class BM25Retriever:
    def __init__(
        self, docs: list[Postmortem], *, k1: float = 1.5, b: float = 0.75, min_score: float = 0.0
    ) -> None:
        self.docs = {d.doc_id: d for d in docs}
        self.k1, self.b, self.min_score = k1, b, min_score
        self.chunks: list[Chunk] = []
        for d in docs:
            context = " ".join([d.title, d.header.get("services", ""), d.header.get("alerts", "")])
            for section in SECTIONS:
                text = d.sections[section]
                self.chunks.append(Chunk(d.doc_id, section, text, tokenize(f"{context}\n{text}")))
        n = len(self.chunks)
        self._avgdl = sum(len(c.tokens) for c in self.chunks) / n if n else 0.0
        df: Counter[str] = Counter()
        for c in self.chunks:
            df.update(set(c.tokens))
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._tf = [Counter(c.tokens) for c in self.chunks]
        digest = hashlib.sha256()
        for d in sorted(docs, key=lambda x: x.doc_id):
            digest.update(d.doc_id.encode())
            for s in SECTIONS:
                digest.update(d.sections[s].encode())
        self.version = digest.hexdigest()[:12]

    @classmethod
    def from_dir(cls, directory: Path, **kw: float) -> BM25Retriever:
        files = sorted(p for p in directory.glob("*.md") if p.name.lower() != "readme.md")
        return cls([parse_postmortem(p) for p in files], **kw)

    def _score(self, i: int, query: list[str]) -> float:
        tf, dl = self._tf[i], len(self.chunks[i].tokens)
        score = 0.0
        for t in query:
            f = tf.get(t, 0)
            if f:
                norm = f + self.k1 * (1 - self.b + self.b * dl / self._avgdl)
                score += self._idf[t] * f * (self.k1 + 1) / norm
        return score

    def search(self, query: str, k: int = 3) -> list[Hit]:
        q = list(dict.fromkeys(tokenize(query)))  # unique terms, order kept
        if not q or not self.chunks:
            return []
        best: dict[str, tuple[float, str]] = {}
        for i, chunk in enumerate(self.chunks):
            s = self._score(i, q)
            if s > best.get(chunk.doc_id, (0.0, ""))[0]:
                best[chunk.doc_id] = (s, chunk.section)
        ranked = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)
        hits: list[Hit] = []
        for doc_id, (score, section) in ranked:
            if score < self.min_score or len(hits) >= k:
                break
            d = self.docs[doc_id]
            hits.append(
                Hit(
                    doc_id,
                    d.title,
                    round(score, 2),
                    section,
                    d.sections["cause"],
                    d.sections["fix"],
                )
            )
        return hits
