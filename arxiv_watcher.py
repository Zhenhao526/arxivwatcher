#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import datetime as dt
import html
from html.parser import HTMLParser
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
APP_USER_AGENT = "arxiv-watcher/0.1 (+https://arxiv.org/help/api/user-manual)"
REVIEW_SCORE_WEIGHTS = {
    "relevance": 0.30,
    "evidence": 0.20,
    "novelty": 0.15,
    "impact": 0.15,
    "reproducibility": 0.10,
    "author_prior": 0.05,
    "early_signal": 0.05,
}
REVIEW_CONFIDENCE = {"low", "medium", "high"}
REVIEW_VERDICTS = {"must-read", "read", "monitor", "skip"}
FEEDBACK_STATES = {"unread", "saved", "read", "hidden"}


class VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "svg", "form", "noscript"}:
            self.skip_depth += 1
        if tag in {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "svg", "form", "noscript"} and self.skip_depth:
            self.skip_depth -= 1
        if tag in {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "li"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip_depth:
            return
        text = html.unescape(data).strip()
        if text:
            self.parts.append(f" {text} ")

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r" *\n *", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


@dataclass
class Topic:
    name: str
    enabled: bool
    categories: list[str]
    include_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    min_keyword_matches: int = 1


@dataclass
class Paper:
    arxiv_id: str
    versioned_id: str
    title: str
    abstract: str
    authors: list[str]
    categories: list[str]
    primary_category: str
    published: dt.datetime
    updated: dt.datetime
    abs_url: str
    pdf_url: str
    topics: list[str] = field(default_factory=list)
    keyword_matches: list[str] = field(default_factory=list)
    author_citation_sum: int = 0
    author_metrics: list[dict[str, Any]] = field(default_factory=list)
    keyword_relevance_score: float = 0.0
    author_prior_score: float = 0.0
    metadata_priority_score: float = 0.0
    review: dict[str, Any] | None = None


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"Config not found: {path}. Copy config.example.toml to config.toml first.")
    try:
        import tomllib  # type: ignore

        with path.open("rb") as fh:
            return tomllib.load(fh)
    except ModuleNotFoundError:
        try:
            import tomli  # type: ignore

            with path.open("rb") as fh:
                return tomli.load(fh)
        except ModuleNotFoundError:
            return parse_simple_toml(path.read_text(encoding="utf-8"))


def parse_simple_toml(text: str) -> dict[str, Any]:
    """Small TOML subset parser for this tool's config on Python 3.9."""
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = strip_toml_comment(raw).strip()
        i += 1
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            section = line[2:-2].strip()
            item: dict[str, Any] = {}
            root.setdefault(section, []).append(item)
            current = item
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            current = root.setdefault(section, {})
            continue
        if "=" not in line:
            raise ValueError(f"Unsupported TOML line: {raw}")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value.startswith("[") and not value.endswith("]"):
            collected = [value]
            while i < len(lines):
                next_line = strip_toml_comment(lines[i]).strip()
                i += 1
                if next_line:
                    collected.append(next_line)
                if next_line.endswith("]"):
                    break
            value = " ".join(collected)
        current[key] = parse_simple_toml_value(value)
    return root


def strip_toml_comment(line: str) -> str:
    in_string = False
    escaped = False
    out = []
    for char in line:
        if char == "\\" and in_string:
            escaped = not escaped
            out.append(char)
            continue
        if char == '"' and not escaped:
            in_string = not in_string
        if char == "#" and not in_string:
            break
        escaped = False
        out.append(char)
    return "".join(out)


def parse_simple_toml_value(value: str) -> Any:
    if value in {"true", "false"}:
        return value == "true"
    if value.startswith('"') and value.endswith('"'):
        return ast.literal_eval(value)
    if value.startswith("[") and value.endswith("]"):
        return ast.literal_eval(value)
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value


def ensure_dirs(config: dict[str, Any], base_dir: Path) -> tuple[Path, Path]:
    run = config.get("run", {})
    data_dir = resolve_path(base_dir, run.get("data_dir", "data"))
    report_dir = resolve_path(base_dir, run.get("report_dir", "reports"))
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "pdfs").mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "summaries").mkdir(parents=True, exist_ok=True)
    (base_dir / "logs").mkdir(parents=True, exist_ok=True)
    return data_dir, report_dir


def resolve_path(base_dir: Path, value: str | os.PathLike[str]) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else base_dir / path


def state_dir(base_dir: Path) -> Path:
    path = base_dir / ".arxiv-watcher"
    for child in ("candidates", "packets", "reviews", "drafts"):
        (path / child).mkdir(parents=True, exist_ok=True)
    return path


def safe_arxiv_filename(arxiv_id: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "-", arxiv_id).strip("-.")
    if not normalized:
        raise ValueError("Invalid arXiv ID")
    return normalized


def review_path(base_dir: Path, arxiv_id: str) -> Path:
    return state_dir(base_dir) / "reviews" / f"{safe_arxiv_filename(arxiv_id)}.json"


def load_review(base_dir: Path, arxiv_id: str) -> dict[str, Any] | None:
    path = review_path(base_dir, arxiv_id)
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def feedback_path(base_dir: Path) -> Path:
    return state_dir(base_dir) / "feedback.json"


def load_feedback(base_dir: Path) -> dict[str, str]:
    path = feedback_path(base_dir)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        str(arxiv_id): str(value)
        for arxiv_id, value in payload.items()
        if str(value) in FEEDBACK_STATES
    }


def save_feedback(base_dir: Path, arxiv_id: str, value: str) -> dict[str, str]:
    if value not in FEEDBACK_STATES:
        raise ValueError(f"Unknown feedback state: {value}")
    payload = load_feedback(base_dir)
    if value == "unread":
        payload.pop(arxiv_id, None)
    else:
        payload[arxiv_id] = value
    path = feedback_path(base_dir)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def connect_db(data_dir: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(data_dir / "watcher.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS papers (
          arxiv_id TEXT PRIMARY KEY,
          versioned_id TEXT,
          title TEXT NOT NULL,
          abstract TEXT NOT NULL,
          authors_json TEXT NOT NULL,
          categories_json TEXT NOT NULL,
          primary_category TEXT,
          published TEXT NOT NULL,
          updated TEXT NOT NULL,
          abs_url TEXT NOT NULL,
          pdf_url TEXT NOT NULL,
          first_seen_at TEXT NOT NULL,
          last_seen_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS author_metrics (
          normalized_name TEXT PRIMARY KEY,
          original_name TEXT NOT NULL,
          provider TEXT NOT NULL,
          provider_id TEXT,
          display_name TEXT,
          institution TEXT,
          cited_by_count INTEGER NOT NULL,
          works_count INTEGER NOT NULL,
          raw_json TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS reported_papers (
          arxiv_id TEXT PRIMARY KEY,
          first_reported_at TEXT NOT NULL,
          last_reported_at TEXT NOT NULL,
          report_path TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def parse_topics(config: dict[str, Any]) -> list[Topic]:
    topics = []
    for raw in config.get("topics", []):
        topic = Topic(
            name=str(raw["name"]),
            enabled=bool(raw.get("enabled", True)),
            categories=list(raw.get("categories", [])),
            include_keywords=list(raw.get("include_keywords", [])),
            exclude_keywords=list(raw.get("exclude_keywords", [])),
            min_keyword_matches=int(raw.get("min_keyword_matches", 1)),
        )
        if topic.enabled:
            topics.append(topic)
    if not topics:
        raise SystemExit("No enabled topics in config.")
    return topics


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def parse_arxiv_datetime(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def request_text(url: str, *, timeout: int = 90, user_agent: str = APP_USER_AGENT) -> str:
    last_error: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == 2:
                break
            time.sleep(2.0 * (attempt + 1))
    assert last_error is not None
    raise last_error


def request_json(url: str, *, timeout: int = 90, user_agent: str = APP_USER_AGENT) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == 2:
                break
            time.sleep(2.0 * (attempt + 1))
    assert last_error is not None
    raise last_error


def request_json_with_headers(
    url: str,
    headers: dict[str, str],
    *,
    timeout: int = 90,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(3):
        merged = {"User-Agent": APP_USER_AGENT, "Accept": "application/json"}
        merged.update(headers)
        req = urllib.request.Request(url, headers=merged)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == 2:
                break
            time.sleep(2.0 * (attempt + 1))
    assert last_error is not None
    raise last_error


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_author_name(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE)
    return normalize_space(value)


def extract_arxiv_id(abs_url: str) -> tuple[str, str]:
    versioned = abs_url.rstrip("/").split("/")[-1]
    base = re.sub(r"v\d+$", "", versioned)
    return base, versioned


def fetch_arxiv_category(category: str, max_results: int) -> list[Paper]:
    query = f"cat:{category}"
    params = {
        "search_query": query,
        "start": "0",
        "max_results": str(max_results),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
    xml_text = request_text(url)
    root = ET.fromstring(xml_text)
    papers = []
    for entry in root.findall("atom:entry", ATOM_NS):
        entry_id = entry.findtext("atom:id", default="", namespaces=ATOM_NS)
        arxiv_id, versioned_id = extract_arxiv_id(entry_id)
        title = normalize_space(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        abstract = normalize_space(entry.findtext("atom:summary", default="", namespaces=ATOM_NS))
        authors = [
            normalize_space(node.findtext("atom:name", default="", namespaces=ATOM_NS))
            for node in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [author for author in authors if author]
        categories = [
            node.attrib.get("term", "")
            for node in entry.findall("atom:category", ATOM_NS)
            if node.attrib.get("term")
        ]
        primary_node = entry.find("arxiv:primary_category", ATOM_NS)
        primary_category = primary_node.attrib.get("term", "") if primary_node is not None else ""
        published = parse_arxiv_datetime(entry.findtext("atom:published", default="", namespaces=ATOM_NS))
        updated = parse_arxiv_datetime(entry.findtext("atom:updated", default="", namespaces=ATOM_NS))
        pdf_url = ""
        for link in entry.findall("atom:link", ATOM_NS):
            if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                pdf_url = link.attrib.get("href", "")
                break
        if not pdf_url:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
        papers.append(
            Paper(
                arxiv_id=arxiv_id,
                versioned_id=versioned_id,
                title=title,
                abstract=abstract,
                authors=authors,
                categories=categories,
                primary_category=primary_category,
                published=published,
                updated=updated,
                abs_url=f"https://arxiv.org/abs/{arxiv_id}",
                pdf_url=pdf_url,
            )
        )
    return papers


def keyword_hits(text: str, keywords: list[str]) -> list[str]:
    lower = text.lower()
    return [kw for kw in keywords if kw.lower() in lower]


def paper_matches_topic(paper: Paper, topic: Topic) -> tuple[bool, list[str]]:
    haystack = f"{paper.title}\n{paper.abstract}".lower()
    if any(kw.lower() in haystack for kw in topic.exclude_keywords):
        return False, []
    hits = keyword_hits(haystack, topic.include_keywords)
    if not topic.include_keywords:
        return True, []
    return len(hits) >= topic.min_keyword_matches, hits


def annotate_topic_matches(paper: Paper, topics: list[Topic]) -> bool:
    paper.topics = []
    paper.keyword_matches = []
    for topic in topics:
        if topic.categories and not set(topic.categories).intersection(paper.categories):
            continue
        ok, hits = paper_matches_topic(paper, topic)
        if ok:
            paper.topics.append(topic.name)
            paper.keyword_matches.extend(hit for hit in hits if hit not in paper.keyword_matches)
    return bool(paper.topics)


def fetch_candidates(topics: list[Topic], since_hours: int, max_results: int) -> list[Paper]:
    cutoff = utc_now() - dt.timedelta(hours=since_hours)
    categories = sorted({cat for topic in topics for cat in topic.categories})
    by_id: dict[str, Paper] = {}
    for index, category in enumerate(categories):
        if index:
            time.sleep(3.0)  # arXiv asks clients to avoid rapid-fire requests.
        for paper in fetch_arxiv_category(category, max_results):
            if paper.published < cutoff:
                continue
            existing = by_id.setdefault(paper.arxiv_id, paper)
            if existing is not paper:
                continue
    matched: dict[str, Paper] = {}
    for paper in by_id.values():
        if annotate_topic_matches(paper, topics):
            matched[paper.arxiv_id] = paper
    return list(matched.values())


def upsert_paper(conn: sqlite3.Connection, paper: Paper) -> None:
    now = utc_now().isoformat()
    conn.execute(
        """
        INSERT INTO papers (
          arxiv_id, versioned_id, title, abstract, authors_json, categories_json,
          primary_category, published, updated, abs_url, pdf_url, first_seen_at, last_seen_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(arxiv_id) DO UPDATE SET
          versioned_id = excluded.versioned_id,
          title = excluded.title,
          abstract = excluded.abstract,
          authors_json = excluded.authors_json,
          categories_json = excluded.categories_json,
          primary_category = excluded.primary_category,
          published = excluded.published,
          updated = excluded.updated,
          abs_url = excluded.abs_url,
          pdf_url = excluded.pdf_url,
          last_seen_at = excluded.last_seen_at
        """,
        (
            paper.arxiv_id,
            paper.versioned_id,
            paper.title,
            paper.abstract,
            json.dumps(paper.authors, ensure_ascii=False),
            json.dumps(paper.categories, ensure_ascii=False),
            paper.primary_category,
            paper.published.isoformat(),
            paper.updated.isoformat(),
            paper.abs_url,
            paper.pdf_url,
            now,
            now,
        ),
    )


def is_reported(conn: sqlite3.Connection, arxiv_id: str) -> bool:
    row = conn.execute("SELECT arxiv_id FROM reported_papers WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
    return row is not None


def mark_reported(conn: sqlite3.Connection, paper: Paper, report_path: Path) -> None:
    now = utc_now().isoformat()
    conn.execute(
        """
        INSERT INTO reported_papers (arxiv_id, first_reported_at, last_reported_at, report_path)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(arxiv_id) DO UPDATE SET
          last_reported_at = excluded.last_reported_at,
          report_path = excluded.report_path
        """,
        (paper.arxiv_id, now, now, str(report_path)),
    )


def cached_author_metric(
    conn: sqlite3.Connection,
    name: str,
    cache_ttl_days: int,
) -> dict[str, Any] | None:
    normalized = normalize_author_name(name)
    row = conn.execute("SELECT * FROM author_metrics WHERE normalized_name = ?", (normalized,)).fetchone()
    if row is None:
        return None
    updated_at = parse_arxiv_datetime(row["updated_at"])
    if updated_at < utc_now() - dt.timedelta(days=cache_ttl_days):
        return None
    if row["provider"] == "openalex" and name_match_score(name, row["display_name"] or "") < 0.75:
        return None
    return {
        "original_name": row["original_name"],
        "display_name": row["display_name"],
        "provider": row["provider"],
        "provider_id": row["provider_id"],
        "institution": row["institution"],
        "cited_by_count": int(row["cited_by_count"]),
        "works_count": int(row["works_count"]),
        "cached": True,
    }


def openalex_author_metric(
    conn: sqlite3.Connection,
    name: str,
    mailto: str,
    cache_ttl_days: int,
    request_delay_seconds: float,
) -> dict[str, Any]:
    cached = cached_author_metric(conn, name, cache_ttl_days)
    if cached:
        return cached
    params = {"search": name, "per-page": "3"}
    if mailto:
        params["mailto"] = mailto
    url = "https://api.openalex.org/authors?" + urllib.parse.urlencode(params)
    data = request_json(url)
    results = data.get("results") or []
    best = choose_openalex_author(name, results)
    if best:
        provider_id = best.get("id", "")
        display_name = best.get("display_name", "")
        cited_by_count = int(best.get("cited_by_count") or 0)
        works_count = int(best.get("works_count") or 0)
        institution = ""
        last_institution = best.get("last_known_institution") or {}
        if isinstance(last_institution, dict):
            institution = last_institution.get("display_name") or ""
    else:
        provider_id = ""
        display_name = ""
        cited_by_count = 0
        works_count = 0
        institution = ""
    metric = {
        "original_name": name,
        "display_name": display_name,
        "provider": "openalex",
        "provider_id": provider_id,
        "institution": institution,
        "cited_by_count": cited_by_count,
        "works_count": works_count,
        "cached": False,
    }
    conn.execute(
        """
        INSERT INTO author_metrics (
          normalized_name, original_name, provider, provider_id, display_name, institution,
          cited_by_count, works_count, raw_json, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(normalized_name) DO UPDATE SET
          original_name = excluded.original_name,
          provider = excluded.provider,
          provider_id = excluded.provider_id,
          display_name = excluded.display_name,
          institution = excluded.institution,
          cited_by_count = excluded.cited_by_count,
          works_count = excluded.works_count,
          raw_json = excluded.raw_json,
          updated_at = excluded.updated_at
        """,
        (
            normalize_author_name(name),
            name,
            "openalex",
            provider_id,
            display_name,
            institution,
            cited_by_count,
            works_count,
            json.dumps(best or {}, ensure_ascii=False),
            utc_now().isoformat(),
        ),
    )
    conn.commit()
    if request_delay_seconds > 0:
        time.sleep(request_delay_seconds)
    return metric


def name_match_score(query_name: str, candidate_name: str) -> float:
    query = normalize_author_name(query_name)
    candidate = normalize_author_name(candidate_name)
    if not query or not candidate:
        return 0.0
    if query == candidate:
        return 1.0
    query_tokens = query.split()
    candidate_tokens = candidate.split()
    if not query_tokens or not candidate_tokens:
        return 0.0
    if query_tokens[-1] != candidate_tokens[-1]:
        return 0.0
    query_set = set(query_tokens)
    candidate_set = set(candidate_tokens)
    overlap = len(query_set.intersection(candidate_set))
    return overlap / max(len(query_set), len(candidate_set))


def choose_openalex_author(name: str, results: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not results:
        return None
    normalized = normalize_author_name(name)
    exact = [item for item in results if normalize_author_name(item.get("display_name", "")) == normalized]
    if exact:
        return max(exact, key=lambda item: int(item.get("cited_by_count") or 0))
    scored = [(name_match_score(name, item.get("display_name", "")), item) for item in results]
    scored.sort(key=lambda pair: (pair[0], float(pair[1].get("relevance_score") or 0)), reverse=True)
    if scored and scored[0][0] >= 0.75:
        return scored[0][1]
    return None


def semantic_scholar_paper_author_metrics(config: dict[str, Any], paper: Paper) -> list[dict[str, Any]] | None:
    s2_cfg = config.get("semantic_scholar", {})
    if not bool(s2_cfg.get("enabled", True)):
        return None
    fields = "title,authors.authorId,authors.name,authors.citationCount,authors.paperCount,authors.hIndex"
    url = (
        "https://api.semanticscholar.org/graph/v1/paper/"
        + urllib.parse.quote(f"ARXIV:{paper.arxiv_id}", safe="")
        + "?"
        + urllib.parse.urlencode({"fields": fields})
    )
    headers: dict[str, str] = {}
    api_key_env = str(s2_cfg.get("api_key_env", "S2_API_KEY"))
    api_key = os.environ.get(api_key_env)
    if api_key:
        headers["x-api-key"] = api_key
    try:
        data = request_json_with_headers(url, headers)
    except urllib.error.HTTPError as exc:
        if exc.code in {404, 429}:
            return None
        raise
    authors = data.get("authors") or []
    if not authors:
        return None
    metrics = []
    for author in authors:
        name = author.get("name") or ""
        metrics.append(
            {
                "original_name": name,
                "display_name": name,
                "provider": "semantic_scholar",
                "provider_id": author.get("authorId") or "",
                "institution": "",
                "cited_by_count": int(author.get("citationCount") or 0),
                "works_count": int(author.get("paperCount") or 0),
                "h_index": int(author.get("hIndex") or 0),
                "cached": False,
            }
        )
    delay = float(s2_cfg.get("request_delay_seconds", 1.0))
    if delay > 0:
        time.sleep(delay)
    return metrics


def enrich_author_citations(conn: sqlite3.Connection, config: dict[str, Any], papers: list[Paper]) -> None:
    openalex = config.get("openalex", {})
    mailto = str(openalex.get("mailto", ""))
    cache_ttl_days = int(openalex.get("cache_ttl_days", 30))
    delay = float(openalex.get("request_delay_seconds", 0.12))
    for paper in papers:
        try:
            s2_metrics = semantic_scholar_paper_author_metrics(config, paper)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            s2_metrics = None
        if s2_metrics:
            paper.author_metrics = s2_metrics
            paper.author_citation_sum = sum(int(metric.get("cited_by_count") or 0) for metric in s2_metrics)
            continue

        metrics = []
        total = 0
        for author in paper.authors:
            try:
                metric = openalex_author_metric(conn, author, mailto, cache_ttl_days, delay)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                metric = {
                    "original_name": author,
                    "display_name": "",
                    "provider": "openalex",
                    "provider_id": "",
                    "institution": "",
                    "cited_by_count": 0,
                    "works_count": 0,
                    "error": str(exc),
                    "cached": False,
                }
            total += int(metric.get("cited_by_count") or 0)
            metrics.append(metric)
        paper.author_citation_sum = total
        paper.author_metrics = metrics


def enrich_author_citations_from_cache(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    papers: list[Paper],
) -> None:
    openalex = config.get("openalex", {})
    cache_ttl_days = int(openalex.get("cache_ttl_days", 30))
    for paper in papers:
        metrics = [
            metric
            for author in paper.authors
            if (metric := cached_author_metric(conn, author, cache_ttl_days)) is not None
        ]
        paper.author_metrics = metrics
        paper.author_citation_sum = sum(int(metric.get("cited_by_count") or 0) for metric in metrics)


def calculate_keyword_relevance(paper: Paper) -> float:
    if not paper.keyword_matches:
        return 48.0
    title = paper.title.lower()
    title_hits = sum(1 for keyword in paper.keyword_matches if keyword.lower() in title)
    abstract_hits = max(0, len(paper.keyword_matches) - title_hits)
    return min(100.0, 54.0 + title_hits * 16.0 + abstract_hits * 6.0)


def calculate_author_prior(paper: Paper) -> float:
    citations = sorted(
        (
            count
            for metric in paper.author_metrics
            if (count := max(0, int(metric.get("cited_by_count") or 0))) > 0
        ),
        reverse=True,
    )[:2]
    if not citations:
        return 50.0
    transformed = sum(math.log1p(value) for value in citations) / len(citations)
    return round(min(95.0, 100.0 * transformed / math.log1p(50000)), 1)


def score_metadata_candidate(paper: Paper, since_hours: int) -> None:
    paper.keyword_relevance_score = round(calculate_keyword_relevance(paper), 1)
    paper.author_prior_score = calculate_author_prior(paper)
    age_hours = max(0.0, (utc_now() - paper.published).total_seconds() / 3600.0)
    recency = max(0.0, 100.0 * (1.0 - age_hours / max(1, since_hours)))
    paper.metadata_priority_score = round(
        0.80 * paper.keyword_relevance_score + 0.15 * recency + 0.05 * paper.author_prior_score,
        1,
    )


def attach_review(paper: Paper, base_dir: Path) -> None:
    paper.review = load_review(base_dir, paper.arxiv_id)


def paper_as_dict(paper: Paper, *, include_author_metrics: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "arxiv_id": paper.arxiv_id,
        "versioned_id": paper.versioned_id,
        "title": paper.title,
        "abstract": paper.abstract,
        "authors": paper.authors,
        "categories": paper.categories,
        "primary_category": paper.primary_category,
        "published": paper.published.isoformat(),
        "updated": paper.updated.isoformat(),
        "abs_url": paper.abs_url,
        "pdf_url": paper.pdf_url,
        "topics": paper.topics,
        "keyword_matches": paper.keyword_matches,
        "author_citation_sum": paper.author_citation_sum,
        "keyword_relevance_score": paper.keyword_relevance_score,
        "author_prior_score": paper.author_prior_score,
        "metadata_priority_score": paper.metadata_priority_score,
        "review": paper.review,
    }
    if include_author_metrics:
        payload["author_metrics"] = paper.author_metrics
    return payload


def ranked_candidate_pool(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    papers: list[Paper],
    since_hours: int,
    limit: int,
    base_dir: Path,
    *,
    cached_author_metrics_only: bool = False,
) -> list[Paper]:
    for paper in papers:
        paper.keyword_relevance_score = calculate_keyword_relevance(paper)
    papers.sort(key=lambda paper: (paper.keyword_relevance_score, paper.published), reverse=True)
    pool = papers[: max(1, limit)]
    if cached_author_metrics_only:
        enrich_author_citations_from_cache(conn, config, pool)
    else:
        enrich_author_citations(conn, config, pool)
    for paper in pool:
        score_metadata_candidate(paper, since_hours)
        attach_review(paper, base_dir)
    pool.sort(
        key=lambda paper: (
            float((paper.review or {}).get("scores", {}).get("overall", -1)),
            paper.metadata_priority_score,
            paper.published,
        ),
        reverse=True,
    )
    return pool


def validate_review(payload: dict[str, Any], expected_arxiv_id: str | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Review must be a JSON object")
    arxiv_id = str(payload.get("arxiv_id") or "").strip()
    if not arxiv_id:
        raise ValueError("Review requires arxiv_id")
    if expected_arxiv_id and arxiv_id != expected_arxiv_id:
        raise ValueError(f"Review arxiv_id {arxiv_id} does not match {expected_arxiv_id}")
    confidence = str(payload.get("confidence") or "").strip()
    if confidence not in REVIEW_CONFIDENCE:
        raise ValueError(f"confidence must be one of {sorted(REVIEW_CONFIDENCE)}")
    verdict = str(payload.get("verdict") or "").strip()
    if verdict not in REVIEW_VERDICTS:
        raise ValueError(f"verdict must be one of {sorted(REVIEW_VERDICTS)}")
    review_mode = str(payload.get("review_mode") or "").strip()
    if review_mode not in {"full_text", "abstract_only"}:
        raise ValueError("review_mode must be full_text or abstract_only")

    raw_scores = payload.get("scores")
    if not isinstance(raw_scores, dict):
        raise ValueError("Review requires a scores object")
    scores: dict[str, float] = {}
    for key in REVIEW_SCORE_WEIGHTS:
        value = raw_scores.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"scores.{key} must be numeric")
        number = float(value)
        if number < 0 or number > 100:
            raise ValueError(f"scores.{key} must be between 0 and 100")
        scores[key] = round(number, 1)
    scores["overall"] = round(
        sum(scores[key] * weight for key, weight in REVIEW_SCORE_WEIGHTS.items()),
        1,
    )

    required_text = ("paper_type", "contribution", "evidence_summary", "novelty_comparison", "summary")
    normalized: dict[str, Any] = {
        "schema_version": 1,
        "arxiv_id": arxiv_id,
        "reviewed_at": str(payload.get("reviewed_at") or utc_now().isoformat()),
        "review_mode": review_mode,
        "confidence": confidence,
        "verdict": verdict,
        "scores": scores,
    }
    for key in required_text:
        value = normalize_space(str(payload.get(key) or ""))
        if not value:
            raise ValueError(f"Review requires {key}")
        normalized[key] = value
    for key in ("recommendation_reasons", "concerns"):
        value = payload.get(key)
        if not isinstance(value, list) or not value:
            raise ValueError(f"Review requires a non-empty {key} array")
        items = [normalize_space(str(item)) for item in value if normalize_space(str(item))]
        if not items:
            raise ValueError(f"Review requires a non-empty {key} array")
        normalized[key] = items[:5]
    return normalized


def save_review(base_dir: Path, payload: dict[str, Any], expected_arxiv_id: str | None = None) -> Path:
    normalized = validate_review(payload, expected_arxiv_id)
    path = review_path(base_dir, normalized["arxiv_id"])
    path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def report_filename(report_dir: Path) -> Path:
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    return report_dir / f"{stamp}_all-top10.md"


def render_report(
    papers: list[Paper],
    candidates_count: int,
    report_path: Path,
    since_hours: int,
    exclude_previously_reported: bool,
    config_display: str,
) -> str:
    lines = [
        "# arXiv Watcher Candidate Report",
        "",
        f"- Generated: {dt.datetime.now().isoformat(timespec='seconds')}",
        f"- Window: last {since_hours} hours by arXiv submitted date",
        f"- Candidate papers after topic filtering: {candidates_count}",
        f"- Exclude previously reported: {exclude_previously_reported}",
        "- Candidate ranking: 80% keyword relevance proxy + 15% recency + 5% capped author prior",
        "",
        "> Candidate scores are triage signals only. Agent-reviewed papers include a separate content-based score and confidence level.",
        "",
    ]
    if not papers:
        lines.extend(["No matching papers found.", ""])
        return "\n".join(lines)
    for index, paper in enumerate(papers, start=1):
        authors = ", ".join(paper.authors)
        topics = ", ".join(paper.topics)
        categories = ", ".join(paper.categories)
        hits = ", ".join(paper.keyword_matches) if paper.keyword_matches else "none"
        lines.extend(
            [
                f"## {index}. {paper.title}",
                "",
                f"- arXiv ID: `{paper.arxiv_id}`",
                f"- Link: {paper.abs_url}",
                f"- PDF: {paper.pdf_url}",
                f"- Published: {paper.published.date().isoformat()}",
                f"- Primary category: `{paper.primary_category}`",
                f"- Categories: {categories}",
                f"- Matched topics: {topics}",
                f"- Keyword hits: {hits}",
                f"- Authors: {authors}",
                f"- Metadata candidate score: **{paper.metadata_priority_score:.1f}**",
                f"- Keyword relevance proxy: {paper.keyword_relevance_score:.1f}",
                f"- Capped author prior (5% weight): {paper.author_prior_score:.1f}",
                f"- Raw author citation sum (diagnostic only): {paper.author_citation_sum:,}",
                "- Author citation matches:",
            ]
        )
        for metric in paper.author_metrics:
            display = metric.get("display_name") or "not found"
            institution = metric.get("institution") or ""
            cited_by = int(metric.get("cited_by_count") or 0)
            works = int(metric.get("works_count") or 0)
            cached = "cached" if metric.get("cached") else "fresh"
            provider = metric.get("provider") or "openalex"
            suffix = f", {institution}" if institution else ""
            lines.append(
                f"  - {metric.get('original_name')}: {display}{suffix}; citations={cited_by:,}; works={works:,}; provider={provider}; {cached}"
            )
        abstract_preview = paper.abstract[:700] + ("..." if len(paper.abstract) > 700 else "")
        if paper.review:
            scores = paper.review.get("scores", {})
            lines.extend(
                [
                    f"- Agent reading priority: **{float(scores.get('overall', 0)):.1f}**",
                    f"- Verdict / confidence: `{paper.review.get('verdict', 'monitor')}` / `{paper.review.get('confidence', 'low')}`",
                    f"- Contribution: {paper.review.get('contribution', '')}",
                    f"- Main concerns: {'; '.join(paper.review.get('concerns', []))}",
                ]
            )
        lines.extend(
            [
                "- Abstract preview:",
                "",
                textwrap.indent(abstract_preview, "  > "),
                "",
                f"To prepare a full-text review packet: `python3 arxiv_watcher.py packet {paper.arxiv_id} --config {config_display}`",
                "",
            ]
        )
    return "\n".join(lines)


def run_command(args: argparse.Namespace) -> None:
    config_path = Path(args.config).expanduser().resolve()
    base_dir = config_path.parent
    config = load_config(config_path)
    data_dir, report_dir = ensure_dirs(config, base_dir)
    conn = connect_db(data_dir)
    topics = parse_topics(config)
    run_cfg = config.get("run", {})
    since_hours = int(args.since_hours or run_cfg.get("since_hours", 24))
    top_n = int(args.top_n or run_cfg.get("top_n", 10))
    max_results = int(args.max_results_per_category or run_cfg.get("max_results_per_category", 200))
    exclude_previously_reported = bool(run_cfg.get("exclude_previously_reported", True))
    if args.include_seen:
        exclude_previously_reported = False

    papers = fetch_candidates(topics, since_hours, max_results)
    for paper in papers:
        upsert_paper(conn, paper)
    conn.commit()

    candidates_count = len(papers)
    if exclude_previously_reported:
        papers = [paper for paper in papers if not is_reported(conn, paper.arxiv_id)]

    pool_limit = min(60, max(top_n * 3, 20))
    top = ranked_candidate_pool(conn, config, papers, since_hours, pool_limit, base_dir)[:top_n]
    path = report_filename(report_dir)
    content = render_report(top, candidates_count, path, since_hours, exclude_previously_reported, config_path.name)
    path.write_text(content, encoding="utf-8")
    for paper in top:
        mark_reported(conn, paper, path)
    conn.commit()
    print(f"Wrote report: {path}")
    print(f"Candidates: {candidates_count}; reported: {len(top)}")


def collect_command(args: argparse.Namespace) -> None:
    config_path = Path(args.config).expanduser().resolve()
    base_dir = config_path.parent
    config = load_config(config_path)
    data_dir, _ = ensure_dirs(config, base_dir)
    conn = connect_db(data_dir)
    run_cfg = config.get("run", {})
    since_hours = int(args.since_hours or run_cfg.get("since_hours", 24))
    top_n = max(1, min(int(args.top_n or 20), 60))
    max_results = int(args.max_results_per_category or run_cfg.get("max_results_per_category", 200))
    topics = parse_topics(config)
    papers = fetch_candidates(topics, since_hours, max_results)
    for paper in papers:
        upsert_paper(conn, paper)
    conn.commit()
    candidates_count = len(papers)
    pool = ranked_candidate_pool(conn, config, papers, since_hours, top_n, base_dir)
    feedback = load_feedback(base_dir)
    pool = [paper for paper in pool if feedback.get(paper.arxiv_id) != "hidden"]

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    default_path = state_dir(base_dir) / "candidates" / f"{stamp}_{config_path.stem}.json"
    output_path = Path(args.output).expanduser().resolve() if args.output else default_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "generated_at": utc_now().isoformat(),
        "config": config_path.name,
        "since_hours": since_hours,
        "candidates_count": candidates_count,
        "pool_count": len(pool),
        "papers": [paper_as_dict(paper) for paper in pool],
    }
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote candidate set: {output_path}")
    print(f"Candidates: {candidates_count}; review pool: {len(pool)}")


def render_review_packet(paper: Paper, full_text: str, extractor: str, max_chars: int) -> str:
    if len(full_text) > max_chars:
        full_text = full_text[:max_chars] + "\n\n[TRUNCATED AT CONFIGURED CHARACTER LIMIT]"
    return "\n".join(
        [
            f"# Review packet: {paper.title}",
            "",
            f"- arXiv ID: `{paper.arxiv_id}`",
            f"- URL: {paper.abs_url}",
            f"- PDF: {paper.pdf_url}",
            f"- Authors: {', '.join(paper.authors)}",
            f"- Categories: {', '.join(paper.categories)}",
            f"- Published: {paper.published.isoformat()}",
            f"- Text source: `{extractor}`",
            f"- Metadata candidate score: {paper.metadata_priority_score:.1f}",
            f"- Author prior score: {paper.author_prior_score:.1f}",
            "",
            "## Abstract",
            "",
            paper.abstract,
            "",
            "## Full text",
            "",
            full_text if full_text.strip() else "[Full text extraction failed. Review as abstract_only and lower confidence.]",
            "",
        ]
    )


def has_usable_packet_text(content: str) -> bool:
    marker = "## Full text\n\n"
    if marker not in content:
        return False
    full_text = content.split(marker, 1)[1].strip()
    return len(full_text) > 2000 and not full_text.startswith("[Full text extraction failed.")


def extract_paper_text(paper: Paper, pdf_dir: Path) -> tuple[str, str]:
    full_text = ""
    extractor = "none"
    try:
        pdf_path = download_pdf(paper, pdf_dir)
        full_text, extractor = extract_pdf_text(pdf_path)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        pass
    if full_text.strip():
        return full_text, extractor
    try:
        return fetch_arxiv_html_text(paper)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return "", "none"


def packet_command(args: argparse.Namespace) -> None:
    config_path = Path(args.config).expanduser().resolve()
    base_dir = config_path.parent
    config = load_config(config_path)
    data_dir, _ = ensure_dirs(config, base_dir)
    conn = connect_db(data_dir)
    paper = load_paper_from_db(conn, args.arxiv_id)
    annotate_topic_matches(paper, parse_topics(config))
    enrich_author_citations(conn, config, [paper])
    since_hours = int(args.since_hours or config.get("run", {}).get("since_hours", 24))
    score_metadata_candidate(paper, since_hours)
    full_text, extractor = extract_paper_text(paper, data_dir / "pdfs")
    max_chars = int(args.max_chars or config.get("summary", {}).get("max_pdf_chars", 70000))
    default_path = state_dir(base_dir) / "packets" / f"{safe_arxiv_filename(paper.arxiv_id)}.md"
    output_path = Path(args.output).expanduser().resolve() if args.output else default_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not full_text.strip() and output_path.exists():
        existing = output_path.read_text(encoding="utf-8")
        if has_usable_packet_text(existing):
            print(f"Kept existing review packet: {output_path}")
            print("New extraction failed; the previous full text remains available.")
            return
    output_path.write_text(render_review_packet(paper, full_text, extractor, max_chars), encoding="utf-8")
    print(f"Wrote review packet: {output_path}")
    print(f"Text source: {extractor}; characters: {len(full_text):,}")


def record_review_command(args: argparse.Namespace) -> None:
    config_path = Path(args.config).expanduser().resolve()
    base_dir = config_path.parent
    input_path = Path(args.input).expanduser().resolve()
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    path = save_review(base_dir, payload, args.arxiv_id)
    review = json.loads(path.read_text(encoding="utf-8"))
    print(f"Saved review: {path}")
    print(f"Overall: {review['scores']['overall']:.1f}; verdict: {review['verdict']}; confidence: {review['confidence']}")


def render_agent_report(
    papers: list[dict[str, Any]],
    config_name: str,
    since_hours: int,
    candidates_count: int,
    reviewed_count: int,
) -> str:
    lines = [
        "# arXiv Watcher Agent Review",
        "",
        f"- Generated: {dt.datetime.now().isoformat(timespec='seconds')}",
        f"- Field config: `{config_name}`",
        f"- Window: last {since_hours} hours",
        f"- Candidates after topic filtering: {candidates_count}",
        f"- Full/abstract reviews available: {reviewed_count}",
        "- Ranking: content-based reading priority; author history contributes only 5%",
        "",
        "> Scores predict reading priority, not objective scientific importance. Confidence and concerns should be read with the score.",
        "",
    ]
    for index, paper in enumerate(papers, start=1):
        review = paper["review"]
        scores = review["scores"]
        lines.extend(
            [
                f"## {index}. {paper['title']}",
                "",
                f"- arXiv ID: `{paper['arxiv_id']}`",
                f"- Link: {paper['abs_url']}",
                f"- PDF: {paper['pdf_url']}",
                f"- Published: {str(paper['published'])[:10]}",
                f"- Authors: {', '.join(paper.get('authors', []))}",
                f"- Topics: {', '.join(paper.get('topics', []))}",
                f"- Reading priority: **{float(scores['overall']):.1f}**",
                f"- Verdict / confidence: `{review['verdict']}` / `{review['confidence']}`",
                f"- Review basis: `{review['review_mode']}`",
                f"- Scores: relevance {scores['relevance']}, evidence {scores['evidence']}, novelty {scores['novelty']}, impact {scores['impact']}, reproducibility {scores['reproducibility']}",
                f"- Contribution: {review['contribution']}",
                f"- Why read: {'; '.join(review['recommendation_reasons'])}",
                f"- Concerns: {'; '.join(review['concerns'])}",
                "",
            ]
        )
    if not papers:
        lines.extend(["No validated Agent reviews were found for this candidate set.", ""])
    return "\n".join(lines)


def finalize_command(args: argparse.Namespace) -> None:
    candidate_path = Path(args.candidates).expanduser().resolve()
    candidate_set = json.loads(candidate_path.read_text(encoding="utf-8"))
    if not isinstance(candidate_set, dict) or not isinstance(candidate_set.get("papers"), list):
        raise ValueError("Candidate file has an invalid schema")
    config_path = (candidate_path.parents[2] / str(candidate_set.get("config", ""))).resolve()
    if not config_path.exists():
        config_path = Path(args.config).expanduser().resolve() if args.config else config_path
    base_dir = config_path.parent
    config = load_config(config_path)
    _, report_dir = ensure_dirs(config, base_dir)
    feedback = load_feedback(base_dir)
    reviewed: list[dict[str, Any]] = []
    for raw in candidate_set["papers"]:
        if not isinstance(raw, dict):
            continue
        arxiv_id = str(raw.get("arxiv_id") or "")
        if feedback.get(arxiv_id) == "hidden":
            continue
        review = load_review(base_dir, arxiv_id)
        if review:
            item = dict(raw)
            item["review"] = review
            reviewed.append(item)
    reviewed.sort(
        key=lambda paper: (
            float(paper["review"]["scores"]["overall"]),
            float(paper.get("metadata_priority_score") or 0),
        ),
        reverse=True,
    )
    top_n = max(1, min(int(args.top_n or 10), 20))
    top = reviewed[:top_n]
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    output_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else report_dir / f"{stamp}_agent-review-top{top_n}.md"
    )
    content = render_agent_report(
        top,
        config_path.name,
        int(candidate_set.get("since_hours") or 24),
        int(candidate_set.get("candidates_count") or len(candidate_set["papers"])),
        len(reviewed),
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    print(f"Wrote Agent report: {output_path}")
    print(f"Reviewed: {len(reviewed)}; reported: {len(top)}")


def load_paper_from_db(conn: sqlite3.Connection, arxiv_id: str) -> Paper:
    row = conn.execute("SELECT * FROM papers WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
    if row is None:
        raise SystemExit(f"Paper {arxiv_id} not found in local database. Run `run` first.")
    return Paper(
        arxiv_id=row["arxiv_id"],
        versioned_id=row["versioned_id"],
        title=row["title"],
        abstract=row["abstract"],
        authors=json.loads(row["authors_json"]),
        categories=json.loads(row["categories_json"]),
        primary_category=row["primary_category"],
        published=parse_arxiv_datetime(row["published"]),
        updated=parse_arxiv_datetime(row["updated"]),
        abs_url=row["abs_url"],
        pdf_url=row["pdf_url"],
    )


def download_pdf(paper: Paper, pdf_dir: Path) -> Path:
    pdf_dir.mkdir(parents=True, exist_ok=True)
    path = pdf_dir / f"{paper.arxiv_id}.pdf"
    if path.exists() and path.stat().st_size > 0:
        return path
    req = urllib.request.Request(paper.pdf_url, headers={"User-Agent": APP_USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        path.write_bytes(resp.read())
    return path


def extract_pdf_text(pdf_path: Path) -> tuple[str, str]:
    if shutil.which("pdftotext"):
        result = subprocess.run(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout, "pdftotext"

    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(pdf_path))
        text = "\n\n".join(page.extract_text() or "" for page in reader.pages)
        if text.strip():
            return text, "pypdf"
    except Exception:
        pass

    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(pdf_path)) as pdf:
            text = "\n\n".join(page.extract_text() or "" for page in pdf.pages)
        if text.strip():
            return text, "pdfplumber"
    except Exception:
        pass

    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        text = "\n\n".join(page.get_text() for page in doc)
        if text.strip():
            return text, "pymupdf"
    except Exception:
        pass

    return "", "none"


def fetch_arxiv_html_text(paper: Paper) -> tuple[str, str]:
    for identifier in [paper.versioned_id, paper.arxiv_id]:
        if not identifier:
            continue
        url = f"https://arxiv.org/html/{identifier}"
        try:
            html_text = request_text(url, timeout=90)
        except urllib.error.HTTPError as exc:
            if exc.code in {404, 403}:
                continue
            raise
        parser = VisibleTextParser()
        parser.feed(html_text)
        text = parser.text()
        title_matches = [match.start() for match in re.finditer(re.escape(paper.title[:80]), text, flags=re.IGNORECASE)]
        if len(title_matches) >= 2:
            text = text[title_matches[1] :]
        elif title_matches:
            text = text[title_matches[0] :]
        for marker in [
            "Experimental support, please view the build logs for errors",
            "Instructions for reporting errors",
            "About · Help · Contact",
        ]:
            marker_index = text.find(marker)
            if marker_index > 0:
                text = text[:marker_index]
        if len(text) > 2000:
            return text, "arxiv-html"
    return "", "none"


def build_summary_prompt(paper: Paper, pdf_text: str, extractor: str, max_chars: int, prompt_template: str) -> str:
    text = normalize_space(pdf_text)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[TRUNCATED]"
    metadata = "\n".join(
        [
            f"Title: {paper.title}",
            f"arXiv ID: {paper.arxiv_id}",
            f"URL: {paper.abs_url}",
            f"PDF: {paper.pdf_url}",
            f"Authors: {', '.join(paper.authors)}",
            f"Categories: {', '.join(paper.categories)}",
            f"Published: {paper.published.date().isoformat()}",
            f"Extractor: {extractor}",
            "",
            "Abstract:",
            paper.abstract,
            "",
            "Full-text excerpt:",
            text if text else "[PDF text extraction failed; summarize cautiously from metadata and abstract only.]",
        ]
    )
    return prompt_template.rstrip() + "\n\n" + metadata


def call_openai(prompt: str, model: str) -> str:
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    url = base_url + "/responses"
    payload = json.dumps({"model": model, "input": prompt}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": APP_USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    chunks: list[str] = []
    for item in data.get("output", []):
        for content in item.get("content", []):
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                chunks.append(content["text"])
    if chunks:
        return "\n".join(chunks)
    return json.dumps(data, ensure_ascii=False, indent=2)


def summarize_command(args: argparse.Namespace) -> None:
    config_path = Path(args.config).expanduser().resolve()
    base_dir = config_path.parent
    config = load_config(config_path)
    data_dir, report_dir = ensure_dirs(config, base_dir)
    conn = connect_db(data_dir)
    paper = load_paper_from_db(conn, args.arxiv_id)
    pdf_text, extractor = extract_paper_text(paper, data_dir / "pdfs")
    summary_cfg = config.get("summary", {})
    max_chars = int(summary_cfg.get("max_pdf_chars", 70000))
    model = str(args.model or os.environ.get("OPENAI_MODEL") or summary_cfg.get("model", "gpt-4.1-mini"))
    prompt_template_path = base_dir / "prompts" / "summary_prompt.md"
    prompt_template = prompt_template_path.read_text(encoding="utf-8")
    prompt = build_summary_prompt(paper, pdf_text, extractor, max_chars, prompt_template)

    summary_dir = report_dir / "summaries"
    summary_dir.mkdir(parents=True, exist_ok=True)
    if args.no_llm or not os.environ.get("OPENAI_API_KEY"):
        out_path = summary_dir / f"{paper.arxiv_id}.prompt.md"
        out_path.write_text(prompt, encoding="utf-8")
        print(f"Wrote summary prompt: {out_path}")
        if not os.environ.get("OPENAI_API_KEY"):
            print("OPENAI_API_KEY is not set; generated prompt instead of model summary.")
        return

    summary = call_openai(prompt, model)
    out_path = summary_dir / f"{paper.arxiv_id}.summary.md"
    out_path.write_text(summary, encoding="utf-8")
    print(f"Wrote summary: {out_path}")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Collect recent arXiv papers for content-based Agent review.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="Fetch recent papers and write a top-N basic-info report.")
    run.add_argument("--config", default="config.toml")
    run.add_argument("--since-hours", type=int)
    run.add_argument("--top-n", type=int)
    run.add_argument("--max-results-per-category", type=int)
    run.add_argument("--include-seen", action="store_true", help="Allow papers already reported in previous runs.")
    run.set_defaults(func=run_command)

    collect = subparsers.add_parser("collect", help="Write a machine-readable candidate set for Codex review.")
    collect.add_argument("--config", default="config.toml")
    collect.add_argument("--since-hours", type=int)
    collect.add_argument("--top-n", type=int, default=20, help="Maximum candidate pool size for Agent triage.")
    collect.add_argument("--max-results-per-category", type=int)
    collect.add_argument("--output")
    collect.set_defaults(func=collect_command)

    packet = subparsers.add_parser("packet", help="Download and extract one paper into a full-text review packet.")
    packet.add_argument("arxiv_id")
    packet.add_argument("--config", default="config.toml")
    packet.add_argument("--since-hours", type=int, help="Use the same window as the candidate collection.")
    packet.add_argument("--max-chars", type=int)
    packet.add_argument("--output")
    packet.set_defaults(func=packet_command)

    record_review = subparsers.add_parser("record-review", help="Validate and store one structured Agent review.")
    record_review.add_argument("arxiv_id")
    record_review.add_argument("--config", default="config.toml")
    record_review.add_argument("--input", required=True)
    record_review.set_defaults(func=record_review_command)

    finalize = subparsers.add_parser("finalize", help="Rank validated Agent reviews and write the final report.")
    finalize.add_argument("--candidates", required=True)
    finalize.add_argument("--config")
    finalize.add_argument("--top-n", type=int, default=10)
    finalize.add_argument("--output")
    finalize.set_defaults(func=finalize_command)

    summarize = subparsers.add_parser("summarize", help="Download/read one paper and generate a summary or summary prompt.")
    summarize.add_argument("arxiv_id")
    summarize.add_argument("--config", default="config.toml")
    summarize.add_argument("--model")
    summarize.add_argument("--no-llm", action="store_true", help="Always write a prompt file instead of calling an LLM.")
    summarize.set_defaults(func=summarize_command)

    return parser


def main() -> None:
    parser = make_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
