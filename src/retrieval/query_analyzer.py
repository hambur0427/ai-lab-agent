"""Query analysis: bilingual terminology expansion and metadata filter extraction."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from src.models import QueryAnalysis

_YEAR_RE = re.compile(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)")


class QueryAnalyzer:
    """Expands queries using lab terminology and extracts implicit metadata filters."""

    def __init__(self, terminology_path: Path | None = None) -> None:
        self.term_groups: list[list[str]] = []
        if terminology_path and terminology_path.exists():
            self._load_terminology(terminology_path)

    def _load_terminology(self, path: Path) -> None:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        terms_dict = raw.get("terms", {})
        if not isinstance(terms_dict, dict):
            return
        for canonical, aliases in terms_dict.items():
            group = [str(canonical).strip()]
            if isinstance(aliases, list):
                group.extend(str(a).strip() for a in aliases if str(a).strip())
            self.term_groups.append(group)

    def _expand_bilingual_terms(self, query: str) -> tuple[str | None, list[str]]:
        query_lower = query.lower()
        additions: list[str] = []
        matched: list[str] = []

        for group in self.term_groups:
            hit_terms = [t for t in group if t.lower() in query_lower]
            if not hit_terms:
                continue
            matched.extend(hit_terms)
            for sibling in group:
                if sibling.lower() not in query_lower and sibling not in additions:
                    additions.append(sibling)

        if not additions:
            return None, []

        expanded = f"{query} ({' '.join(additions[:6])})"
        return expanded, matched

    def _extract_implicit_filters(self, query: str) -> dict[str, Any]:
        filters: dict[str, Any] = {}
        current_year = datetime.now().year

        year_match = _YEAR_RE.search(query)
        if year_match:
            filters["year"] = int(year_match.group(1))
        elif "去年" in query:
            filters["year"] = current_year - 1
        elif "前年" in query:
            filters["year"] = current_year - 2
        elif "今年" in query:
            filters["year"] = current_year

        return filters

    def analyze(
        self,
        query: str,
        explicit_filters: dict[str, Any] | None = None,
        enable_expansion: bool = True,
    ) -> QueryAnalysis:
        """Return search queries and merged metadata filters (explicit filters take precedence)."""
        cleaned = query.strip()
        search_queries = [cleaned]
        matched_terms: list[str] = []

        if enable_expansion:
            expanded, matched_terms = self._expand_bilingual_terms(cleaned)
            if expanded and expanded != cleaned:
                search_queries.append(expanded)

        filters = self._extract_implicit_filters(cleaned)
        if explicit_filters:
            for k, v in explicit_filters.items():
                if v is not None and v != "":
                    filters[k] = v

        return QueryAnalysis(
            original_query=cleaned,
            search_queries=search_queries,
            filters=filters,
            matched_terms=matched_terms,
        )
