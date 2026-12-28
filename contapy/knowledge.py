"""Searchable in-app documentation built from the project README."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .resources import docs_path
from .search_text import fold_search

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = {
    "a",
    "about",
    "an",
    "and",
    "are",
    "can",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "my",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "want",
    "what",
    "when",
    "where",
    "with",
    "would",
}

_FALLBACK_DOCS = """# LetoBank Help

## Reverting an import

Open **File → Import Transactions → Revert Last Import…** to remove the
transactions created by the last main-window import. A confirmation shows the
pre-import backup path, and a second safety backup is written before the revert.

Imports started from inside an account ledger are reverted with the ledger's
**Ctrl+Z**.
"""


@dataclass(frozen=True, slots=True)
class KnowledgeArticle:
    """One README heading section that can be searched and displayed."""

    title: str
    path: tuple[str, ...]
    body: str
    order: int

    @property
    def breadcrumb(self) -> str:
        return " › ".join(self.path)

    @property
    def display_title(self) -> str:
        if len(self.path) > 1:
            return f"{self.title}\n{' › '.join(self.path[:-1])}"
        return self.title


def documentation_text() -> str:
    """Return the bundled README text, with a small offline fallback."""
    path = docs_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return _FALLBACK_DOCS
    return text if text.strip() else _FALLBACK_DOCS


def parse_articles(text: str | None = None) -> list[KnowledgeArticle]:
    """Split Markdown documentation into articles by heading."""
    text = documentation_text() if text is None else text
    articles: list[KnowledgeArticle] = []
    heading_stack: dict[int, str] = {}
    title: str | None = None
    path: tuple[str, ...] = ()
    level = 0
    body_lines: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal title
        if title is None or level < 2:
            title = None
            body_lines.clear()
            return
        body = "\n".join(body_lines).strip()
        if body:
            articles.append(
                KnowledgeArticle(
                    title=title,
                    path=path,
                    body=body,
                    order=len(articles),
                )
            )
        title = None
        body_lines.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            body_lines.append(line)
            continue
        match = None if in_fence else _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            heading_stack = {
                key: value
                for key, value in heading_stack.items()
                if key < level
            }
            heading_stack[level] = title
            path = tuple(
                heading_stack[key] for key in sorted(heading_stack)
            )
            continue
        if title is not None:
            body_lines.append(line)
    flush()
    return articles


def _query_tokens(query: str) -> list[str]:
    folded = fold_search(query)
    tokens = _TOKEN_RE.findall(folded)
    meaningful = [token for token in tokens if token not in _STOP_WORDS]
    return meaningful or tokens


def search_articles(
    query: str, articles: list[KnowledgeArticle] | None = None
) -> list[KnowledgeArticle]:
    """Return articles matching every meaningful query term, best first."""
    if articles is None:
        articles = parse_articles()
    tokens = _query_tokens(query)
    if not tokens:
        return list(articles)
    folded_query = fold_search(query).strip()
    scored: list[tuple[int, int, KnowledgeArticle]] = []
    for article in articles:
        title = fold_search(article.title)
        path = fold_search(article.breadcrumb)
        body = fold_search(article.body)
        haystack = f"{title} {path} {body}"
        if not all(token in haystack for token in tokens):
            continue
        score = 0
        for token in tokens:
            score += title.count(token) * 14
            score += path.count(token) * 4
            score += body.count(token)
            if token in title:
                score += 8
        if folded_query:
            if folded_query in title:
                score += 40
            elif folded_query in body:
                score += 10
        scored.append((score, article.order, article))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [article for _score, _order, article in scored]


def article_snippet(
    article: KnowledgeArticle, query: str = "", width: int = 180
) -> str:
    """A compact plain-text excerpt around the first matching query term."""
    text = re.sub(r"\s+", " ", article.body).strip()
    text = re.sub(r"[`*_]+", "", text)
    if not text:
        return ""
    tokens = _query_tokens(query)
    if tokens:
        folded = fold_search(text)
        found = [
            (folded.count(token), folded.find(token), token)
            for token in tokens
            if folded.find(token) >= 0
        ]
        if found:
            _count, position, _token = min(found)
            ratio = len(text) / max(1, len(folded))
            start = max(0, int(position * ratio) - 45)
            end = start + width
            snippet = text[start:end]
            if start > 0:
                snippet = "…" + snippet
            if end < len(text):
                snippet = snippet + "…"
            return snippet
    if len(text) > width:
        return text[:width] + "…"
    return text
