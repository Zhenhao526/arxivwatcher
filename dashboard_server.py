#!/usr/bin/env python3
from __future__ import annotations

import datetime as dt
import html
import json
import mimetypes
import re
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import arxiv_watcher as watcher


BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
ASSET_DIR = BASE_DIR / "assets"


def config_files() -> list[Path]:
    hidden = {"config.example.toml", "config.toml"}
    return sorted(path for path in BASE_DIR.glob("config*.toml") if path.name not in hidden)


def safe_config_path(name: str) -> Path:
    root = BASE_DIR.resolve()
    path = (root / name).resolve()
    if path.parent != root or path.name not in {cfg.name for cfg in config_files()}:
        raise ValueError(f"Unknown config: {name}")
    return path


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9._-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-._")
    return value or "custom"


def parse_list_value(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in re.split(r"[,;\n]", str(value or "")) if part.strip()]


def toml_string_list(values: list[str]) -> str:
    if not values:
        return "[]"
    inner = ",\n  ".join(json.dumps(value, ensure_ascii=False) for value in values)
    return "[\n  " + inner + "\n]"


def write_custom_config(topic: dict[str, Any]) -> Path:
    name = str(topic.get("name") or "custom").strip()
    slug = slugify(name)
    categories = parse_list_value(topic.get("categories"))
    include_keywords = parse_list_value(topic.get("include_keywords"))
    exclude_keywords = parse_list_value(topic.get("exclude_keywords"))
    min_matches = int(topic.get("min_keyword_matches") or 1)
    if not categories:
        raise ValueError("Custom field needs at least one arXiv category.")
    if not include_keywords and min_matches > 0:
        raise ValueError("Custom field needs keywords, or set min_keyword_matches to 0.")
    path = BASE_DIR / f"config.custom-{slug}.toml"
    content = f"""[run]
since_hours = 24
top_n = 10
max_results_per_category = 250
exclude_previously_reported = true
data_dir = "data_custom_{slug}"
report_dir = "reports_custom_{slug}"
timezone = "Asia/Shanghai"

[openalex]
mailto = ""
cache_ttl_days = 30
request_delay_seconds = 0.12

[semantic_scholar]
enabled = true
api_key_env = "S2_API_KEY"
request_delay_seconds = 1.0

[summary]
model = "gpt-4.1-mini"
max_pdf_chars = 70000

[[topics]]
name = "{slug}"
enabled = true
categories = {toml_string_list(categories)}
include_keywords = {toml_string_list(include_keywords)}
exclude_keywords = {toml_string_list(exclude_keywords)}
min_keyword_matches = {min_matches}
"""
    path.write_text(content, encoding="utf-8")
    return path


def display_config(config_path: Path) -> dict[str, Any]:
    config = watcher.load_config(config_path)
    topics = watcher.parse_topics(config)
    run = config.get("run", {})
    return {
        "name": config_path.name,
        "label": config_path.stem.replace("config.", "").replace("config", "default") or config_path.stem,
        "topics": [
            {
                "name": topic.name,
                "categories": topic.categories,
                "include_keywords": topic.include_keywords,
                "exclude_keywords": topic.exclude_keywords,
            }
            for topic in topics
        ],
        "since_hours": int(run.get("since_hours", 24)),
        "top_n": int(run.get("top_n", 10)),
        "report_dir": str(run.get("report_dir", "reports")),
        "data_dir": str(run.get("data_dir", "data")),
    }


def paper_to_json(paper: watcher.Paper, feedback: dict[str, str]) -> dict[str, Any]:
    payload = watcher.paper_as_dict(paper)
    payload["feedback"] = feedback.get(paper.arxiv_id, "unread")
    return payload


def split_keywords(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;\n]", value) if part.strip()]


def extra_keyword_matches(paper: watcher.Paper, extra_keywords: list[str]) -> bool:
    if not extra_keywords:
        return True
    haystack = f"{paper.title}\n{paper.abstract}".lower()
    hits = [keyword for keyword in extra_keywords if keyword.lower() in haystack]
    paper.keyword_matches.extend(hit for hit in hits if hit not in paper.keyword_matches)
    return bool(hits)


def run_visual_search(payload: dict[str, Any]) -> dict[str, Any]:
    custom_topic = payload.get("custom_topic") or {}
    if isinstance(custom_topic, dict) and custom_topic.get("enabled"):
        config_path = write_custom_config(custom_topic)
    else:
        config_path = safe_config_path(str(payload.get("config", "config.toml")))
    config = watcher.load_config(config_path)
    data_dir, report_dir = watcher.ensure_dirs(config, BASE_DIR)
    conn = watcher.connect_db(data_dir)
    topics = watcher.parse_topics(config)
    run_cfg = config.get("run", {})

    since_hours = int(payload.get("since_hours") or run_cfg.get("since_hours", 24))
    top_n = int(payload.get("top_n") or run_cfg.get("top_n", 10))
    top_n = max(1, min(top_n, 40))
    max_results = int(payload.get("max_results_per_category") or run_cfg.get("max_results_per_category", 200))
    extra_keywords = split_keywords(str(payload.get("query", "")))

    started = dt.datetime.now().isoformat(timespec="seconds")
    papers = watcher.fetch_candidates(topics, since_hours, max_results)
    if extra_keywords:
        papers = [paper for paper in papers if extra_keyword_matches(paper, extra_keywords)]

    for paper in papers:
        watcher.upsert_paper(conn, paper)
    conn.commit()

    candidates_count = len(papers)
    pool_limit = min(60, max(top_n * 3, 20))
    pool = watcher.ranked_candidate_pool(
        conn,
        config,
        papers,
        since_hours,
        pool_limit,
        BASE_DIR,
        cached_author_metrics_only=True,
    )
    feedback = watcher.load_feedback(BASE_DIR)
    pool = [paper for paper in pool if feedback.get(paper.arxiv_id) != "hidden"]
    sort_by = str(payload.get("sort_by") or "agent_score")
    if sort_by == "newest":
        pool.sort(key=lambda paper: paper.published, reverse=True)
    elif sort_by == "author_prior":
        pool.sort(key=lambda paper: (paper.author_prior_score, paper.published), reverse=True)
    elif sort_by == "metadata":
        pool.sort(key=lambda paper: (paper.metadata_priority_score, paper.published), reverse=True)
    else:
        pool.sort(
            key=lambda paper: (
                paper.review is not None,
                float((paper.review or {}).get("scores", {}).get("overall", 0)),
                paper.metadata_priority_score,
            ),
            reverse=True,
        )
    top = pool[:top_n]

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    report_path = report_dir / f"{stamp}_visual-search-top{top_n}.md"
    content = watcher.render_report(
        top,
        candidates_count,
        report_path,
        since_hours,
        False,
        config_path.name,
    )
    report_path.write_text(content, encoding="utf-8")
    conn.commit()

    return {
        "started": started,
        "finished": dt.datetime.now().isoformat(timespec="seconds"),
        "config": config_path.name,
        "since_hours": since_hours,
        "top_n": top_n,
        "query": extra_keywords,
        "sort_by": sort_by,
        "candidates_count": candidates_count,
        "reported_count": len(top),
        "reviewed_count": sum(1 for paper in top if paper.review),
        "report_path": str(report_path),
        "papers": [paper_to_json(paper, feedback) for paper in top],
    }


def latest_reports(limit: int = 12) -> list[dict[str, Any]]:
    paths = []
    for report_dir in BASE_DIR.glob("reports*"):
        if report_dir.is_dir():
            paths.extend(report_dir.glob("*.md"))
    paths.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    rows = []
    for path in paths[:limit]:
        rows.append(
            {
                "name": path.name,
                "path": str(path),
                "relative_path": str(path.relative_to(BASE_DIR)),
                "modified": dt.datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
                "size": path.stat().st_size,
            }
        )
    return rows


def report_path_from_request(requested_path: str) -> Path:
    path = Path(requested_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    resolved = path.resolve()
    if BASE_DIR not in resolved.parents or resolved.suffix != ".md":
        raise PermissionError("Report path is outside the dashboard workspace.")
    if not resolved.exists() or not resolved.is_file():
        raise FileNotFoundError(str(resolved))
    return resolved


def format_inline_markdown(value: str) -> str:
    escaped = html.escape(value)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(
        r"(https?://[^\s<]+)",
        r'<a href="\1" target="_blank" rel="noreferrer">\1</a>',
        escaped,
    )
    return escaped


def markdown_report_to_html(markdown: str) -> str:
    html_lines: list[str] = []
    in_list = False
    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            continue
        if stripped.startswith("# "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h1>{format_inline_markdown(stripped[2:])}</h1>")
            continue
        if stripped.startswith("## "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h2>{format_inline_markdown(stripped[3:])}</h2>")
            continue
        if stripped.startswith("### "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h3>{format_inline_markdown(stripped[4:])}</h3>")
            continue
        if stripped.startswith("- "):
            if not in_list:
                html_lines.append("<ul>")
                in_list = True
            html_lines.append(f"<li>{format_inline_markdown(stripped[2:])}</li>")
            continue
        if stripped.startswith("> "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<blockquote>{format_inline_markdown(stripped[2:])}</blockquote>")
            continue
        if in_list:
            html_lines.append("</ul>")
            in_list = False
        html_lines.append(f"<p>{format_inline_markdown(stripped)}</p>")
    if in_list:
        html_lines.append("</ul>")
    return "\n".join(html_lines)


def render_report_viewer(report_path: Path) -> str:
    markdown = report_path.read_text(encoding="utf-8")
    body = markdown_report_to_html(markdown)
    relative = report_path.relative_to(BASE_DIR)
    return f"""<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{html.escape(report_path.name)}</title>
    <style>
      :root {{
        color-scheme: light;
        --paper: #faf9f6;
        --surface: #ffffff;
        --ink: #1f2523;
        --muted: #68726e;
        --line: #d8ded8;
        --teal: #1f7a6b;
        --blue: #2f68a8;
        --amber: #a5671e;
        font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      }}
      body {{
        margin: 0;
        background: var(--paper);
        color: var(--ink);
      }}
      header {{
        position: sticky;
        top: 0;
        z-index: 2;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        padding: 14px 24px;
        border-bottom: 1px solid var(--line);
        background: rgba(250, 249, 246, 0.94);
        backdrop-filter: blur(10px);
      }}
      header a {{
        color: var(--blue);
        font-weight: 700;
        text-decoration: none;
      }}
      main {{
        max-width: 980px;
        margin: 0 auto;
        padding: 24px;
      }}
      article {{
        padding: 24px;
        border: 1px solid var(--line);
        border-radius: 8px;
        background: var(--surface);
      }}
      h1 {{
        margin: 0 0 18px;
        font-size: 28px;
        line-height: 1.2;
      }}
      h2 {{
        margin: 30px 0 12px;
        padding-top: 18px;
        border-top: 1px solid var(--line);
        font-size: 20px;
        line-height: 1.35;
      }}
      h3 {{
        margin: 22px 0 10px;
        font-size: 17px;
      }}
      p, li, blockquote {{
        font-size: 15px;
        line-height: 1.65;
      }}
      ul {{
        margin: 0 0 14px;
        padding-left: 22px;
      }}
      li {{
        margin: 5px 0;
      }}
      blockquote {{
        margin: 10px 0 18px;
        padding: 12px 14px;
        border-left: 4px solid var(--teal);
        border-radius: 8px;
        background: #edf7f4;
        color: #34413d;
      }}
      code {{
        padding: 2px 5px;
        border-radius: 6px;
        background: #f3f5f3;
        color: var(--amber);
      }}
      a {{
        color: var(--blue);
      }}
      .meta {{
        color: var(--muted);
        font-size: 13px;
      }}
      @media (max-width: 700px) {{
        header {{
          align-items: flex-start;
          flex-direction: column;
          padding: 12px 16px;
        }}
        main {{
          padding: 14px;
        }}
        article {{
          padding: 16px;
        }}
      }}
    </style>
  </head>
  <body>
    <header>
      <div>
        <strong>{html.escape(report_path.name)}</strong>
        <div class="meta">{html.escape(str(relative))}</div>
      </div>
      <nav>
        <a href="/" target="_blank" rel="noreferrer">打开 Dashboard</a>
      </nav>
    </header>
    <main>
      <article>
        {body}
      </article>
    </main>
  </body>
</html>"""


def plist_escape(value: str) -> str:
    return html.escape(value, quote=True)


def generate_launchd_plist(payload: dict[str, Any]) -> dict[str, Any]:
    config_path = safe_config_path(str(payload.get("config", "config.toml")))
    hour = int(payload.get("hour", 10))
    minute = int(payload.get("minute", 0))
    since_hours = int(payload.get("since_hours", 24))
    top_n = int(payload.get("top_n", 10))
    label_suffix = config_path.stem.replace(".", "-")
    label = f"com.local.arxiv-watcher.{label_suffix}"
    out_dir = BASE_DIR / "examples" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    plist_path = out_dir / f"{label}.plist"
    script_path = BASE_DIR / "arxiv_watcher.py"
    out_log = BASE_DIR / "logs" / f"{label}.out.log"
    err_log = BASE_DIR / "logs" / f"{label}.err.log"
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{plist_escape(label)}</string>

  <key>WorkingDirectory</key>
  <string>{plist_escape(str(BASE_DIR))}</string>

  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>{plist_escape(str(script_path))}</string>
    <string>run</string>
    <string>--config</string>
    <string>{plist_escape(str(config_path))}</string>
    <string>--since-hours</string>
    <string>{since_hours}</string>
    <string>--top-n</string>
    <string>{top_n}</string>
  </array>

  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>{hour}</integer>
    <key>Minute</key>
    <integer>{minute}</integer>
  </dict>

  <key>StandardOutPath</key>
  <string>{plist_escape(str(out_log))}</string>

  <key>StandardErrorPath</key>
  <string>{plist_escape(str(err_log))}</string>
</dict>
</plist>
"""
    plist_path.write_text(plist, encoding="utf-8")
    install_path = Path.home() / "Library" / "LaunchAgents" / plist_path.name
    return {
        "label": label,
        "plist_path": str(plist_path),
        "install_path": str(install_path),
        "time": f"{hour:02d}:{minute:02d}",
        "command": f"cp {quote_shell(str(plist_path))} {quote_shell(str(install_path))} && launchctl load {quote_shell(str(install_path))}",
        "note": "The launchd template performs metadata collection only. Use the Codex scheduled prompt for full-text Agent review.",
        "codex_prompt": (
            f"Use $arxiv-paper-radar every day at {hour:02d}:{minute:02d} Asia/Shanghai. "
            f"Review papers from {config_path.name} published in the last {since_hours} hours. "
            f"Build a candidate pool, read the strongest papers, save validated reviews, and return the top {top_n} "
            "with basic information, reasons, concerns, and confidence. Keep detailed summaries available on demand."
        ),
    }


def quote_shell(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def update_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    arxiv_id = str(payload.get("arxiv_id") or "").strip()
    value = str(payload.get("feedback") or "").strip()
    if not arxiv_id:
        raise ValueError("arxiv_id is required")
    feedback = watcher.save_feedback(BASE_DIR, arxiv_id, value)
    return {"arxiv_id": arxiv_id, "feedback": feedback.get(arxiv_id, "unread")}


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "ArxivWatcherDashboard/0.1"

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            path = WEB_DIR / "index.html"
            root = WEB_DIR
        elif parsed.path.startswith("/assets/"):
            path = ASSET_DIR / parsed.path.removeprefix("/assets/")
            root = ASSET_DIR
        else:
            path = WEB_DIR / parsed.path.lstrip("/")
            root = WEB_DIR
        resolved = path.resolve()
        if root not in resolved.parents and resolved != root:
            self.send_error(403)
            return
        if not resolved.exists() or not resolved.is_file():
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(resolved.stat().st_size))
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/configs":
                self.write_json({"configs": [display_config(path) for path in config_files()]})
                return
            if path == "/api/reports":
                self.write_json({"reports": latest_reports()})
                return
            if path == "/api/report":
                params = urllib.parse.parse_qs(parsed.query)
                self.write_report(params.get("path", [""])[0])
                return
            if path == "/report-viewer":
                params = urllib.parse.parse_qs(parsed.query)
                self.write_report_viewer(params.get("path", [""])[0])
                return
            if path == "/":
                self.write_file(WEB_DIR / "index.html")
                return
            if path.startswith("/assets/"):
                self.write_file(ASSET_DIR / path.removeprefix("/assets/"), root=ASSET_DIR)
                return
            static_path = WEB_DIR / path.lstrip("/")
            self.write_file(static_path)
        except Exception as exc:
            self.write_error(exc)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        try:
            payload = self.read_json()
            if parsed.path == "/api/search":
                self.write_json(run_visual_search(payload))
                return
            if parsed.path == "/api/schedule":
                self.write_json(generate_launchd_plist(payload))
                return
            if parsed.path == "/api/feedback":
                self.write_json(update_feedback(payload))
                return
            self.send_error(404)
        except Exception as exc:
            self.write_error(exc)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        return json.loads(raw or "{}")

    def write_json(self, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_report(self, requested_path: str) -> None:
        try:
            resolved = report_path_from_request(requested_path)
        except (PermissionError, FileNotFoundError):
            self.send_error(403)
            return
        self.write_text(resolved.read_text(encoding="utf-8"), "text/markdown; charset=utf-8")

    def write_report_viewer(self, requested_path: str) -> None:
        try:
            resolved = report_path_from_request(requested_path)
        except (PermissionError, FileNotFoundError):
            self.send_error(403)
            return
        self.write_text(render_report_viewer(resolved), "text/html; charset=utf-8")

    def write_text(self, text: str, content_type: str) -> None:
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_file(self, path: Path, *, root: Path = WEB_DIR) -> None:
        resolved = path.resolve()
        if root not in resolved.parents and resolved != root:
            self.send_error(403)
            return
        if not resolved.exists() or not resolved.is_file():
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        body = resolved.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_error(self, exc: Exception) -> None:
        body = json.dumps(
            {
                "error": str(exc),
                "traceback": traceback.format_exc(),
            },
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        self.send_response(500)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[dashboard] {self.address_string()} - {format % args}")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run the arXiv Watcher dashboard.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Dashboard: http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
