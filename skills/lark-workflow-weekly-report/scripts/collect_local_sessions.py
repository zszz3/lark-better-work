#!/usr/bin/env python3
"""Collect concise, redacted weekly evidence from local coding-agent sessions."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


MAX_LINE_BYTES = 2 * 1024 * 1024
MAX_SNIPPET_CHARS = 600

DEFAULT_ROOTS = (
    ("codex", Path.home() / ".codex" / "sessions"),
    ("claude-code", Path.home() / ".claude" / "projects"),
    ("pi", Path.home() / ".pi" / "agent" / "sessions"),
    ("trae", Path.home() / ".trae" / "memory" / "projects"),
    ("trae", Path.home() / ".trae-cn" / "memory" / "projects"),
)

SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)\b([a-z0-9_-]*(?:api[_-]?key|token|password|secret)[a-z0-9_-]*)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"(?i)\b(cookie|session[_-]?id)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"\b([A-Z][A-Z0-9_]{2,})\s*=\s*[^\s,;]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
)
URL_QUERY = re.compile(r"(https?://[^\s?#]+)\?[^\s#]+")
URL_CREDENTIALS = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^@\s/]+@")
POSIX_HOME = re.compile(r"/(?:Users|home)/[^/\s]+")
WINDOWS_HOME = re.compile(r"(?i)[A-Z]:\\Users\\[^\\\s]+")


def parse_timestamp(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def row_timestamp(row: dict[str, Any]) -> datetime | None:
    message = row.get("message")
    payload = row.get("payload")
    candidates = [row.get("message_summary_time"), row.get("timestamp"), row.get("time")]
    if isinstance(message, dict):
        candidates.insert(0, message.get("timestamp"))
    if isinstance(payload, dict):
        candidates.extend([payload.get("timestamp"), payload.get("created_at")])
    for value in candidates:
        parsed = parse_timestamp(value)
        if parsed:
            return parsed
    return None


def text_parts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            parts.extend(text_parts(item))
        return parts
    if not isinstance(value, dict):
        return []
    direct = value.get("text")
    if isinstance(direct, str) and direct.strip():
        return [direct]
    content = value.get("content")
    return text_parts(content) if content is not value else []


def redact(text: str) -> str:
    cleaned = URL_QUERY.sub(r"\1?[REDACTED]", text)
    cleaned = URL_CREDENTIALS.sub(r"\1[REDACTED]@", cleaned)
    for pattern in SECRET_PATTERNS:
        if pattern.groups:
            cleaned = pattern.sub(lambda match: f"{match.group(1)}[REDACTED]" if match.lastindex == 1 else "[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    cleaned = POSIX_HOME.sub("[HOME]", cleaned)
    cleaned = WINDOWS_HOME.sub("[HOME]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if len(cleaned) <= MAX_SNIPPET_CHARS else cleaned[: MAX_SNIPPET_CHARS - 1].rstrip() + "…"


def read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    malformed = 0
    try:
        with path.open("rb") as stream:
            for raw_line in stream:
                if len(raw_line) > MAX_LINE_BYTES:
                    malformed += 1
                    continue
                try:
                    value = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    malformed += 1
                    continue
                if isinstance(value, dict):
                    rows.append(value)
    except OSError:
        return [], 1
    return rows, malformed


def codex_message(row: dict[str, Any]) -> tuple[str, str] | None:
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return None
    if row.get("type") == "event_msg" and payload.get("type") == "user_message":
        return "user", " ".join(text_parts(payload.get("message")))
    if row.get("type") == "response_item" and payload.get("type") == "message":
        role = payload.get("role")
        if role in ("user", "assistant"):
            return str(role), " ".join(text_parts(payload.get("content")))
    if row.get("type") == "event_msg" and payload.get("type") == "agent_message":
        return "assistant", " ".join(text_parts(payload.get("message")))
    return None


def standard_message(row: dict[str, Any]) -> tuple[str, str] | None:
    message = row.get("message")
    if not isinstance(message, dict):
        return None
    role = message.get("role")
    if role not in ("user", "assistant"):
        return None
    return str(role), " ".join(text_parts(message.get("content")))


def trae_messages(row: dict[str, Any]) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    intent = row.get("intent")
    if isinstance(intent, str) and intent.strip():
        messages.append(("user", intent))
    assistant: list[str] = []
    outcome = row.get("outcome")
    if isinstance(outcome, str) and outcome.strip():
        assistant.append(outcome)
    for key in ("actions", "learned"):
        value = row.get(key)
        if isinstance(value, list):
            assistant.extend(str(item) for item in value if str(item).strip())
    if assistant:
        messages.append(("assistant", "；".join(assistant)))
    return messages


def metadata(source: str, path: Path, rows: list[dict[str, Any]]) -> tuple[str, str]:
    session_id = ""
    cwd = ""
    for row in rows:
        payload = row.get("payload")
        if source == "codex" and row.get("type") == "session_meta" and isinstance(payload, dict):
            session_id = str(payload.get("id") or session_id)
            cwd = str(payload.get("cwd") or cwd)
        if source == "claude-code":
            session_id = str(row.get("sessionId") or row.get("agentId") or session_id)
            cwd = str(row.get("cwd") or cwd)
        if source == "pi" and row.get("type") == "session":
            session_id = str(row.get("id") or session_id)
            cwd = str(row.get("cwd") or cwd)
        if source == "trae":
            cwd = str(row.get("projectPath") or row.get("project_path") or row.get("cwd") or cwd)
    if not session_id:
        session_id = hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:16]
    project = Path(cwd).name if cwd else path.parent.name
    return session_id, project


def messages_for(source: str, row: dict[str, Any]) -> Iterable[tuple[str, str]]:
    if source == "codex":
        message = codex_message(row)
        return [message] if message else []
    if source in ("claude-code", "pi"):
        message = standard_message(row)
        return [message] if message else []
    if source == "trae":
        return trae_messages(row)
    return []


def evidence_signal(source: str, row: dict[str, Any]) -> dict[str, str] | None:
    if source == "codex" and row.get("type") == "item.completed":
        payload = row.get("payload")
        item = payload.get("item") if isinstance(payload, dict) else None
        if not isinstance(item, dict):
            return None
        item_type = str(item.get("type") or "").replace("_", "").lower()
        status = str(item.get("status") or "").lower()
        exit_code = item.get("exit_code")
        if item_type == "commandexecution" and status in {"completed", "success", "succeeded"}:
            command = item.get("command")
            label = " ".join(str(part) for part in command) if isinstance(command, list) else str(command or "command")
            return {"kind": "command", "label": redact(label), "status": "completed" if exit_code == 0 else "candidate"}
        if item_type == "filechange" and status in {"completed", "success", "succeeded"}:
            return {"kind": "file-change", "label": "verified file change", "status": "completed"}
    message = row.get("message")
    if source in {"claude-code", "pi"} and isinstance(message, dict):
        role = message.get("role")
        if role == "toolResult" and message.get("isError") is not True:
            return {"kind": "tool-result", "label": redact(str(message.get("toolName") or "tool")), "status": "candidate"}
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") in {"tool_result", "toolResult"} and block.get("is_error") is not True:
                    return {"kind": "tool-result", "label": redact(str(block.get("name") or "tool")), "status": "candidate"}
    return None


def collect_file(
    source: str,
    path: Path,
    start: datetime,
    end: datetime,
    end_exclusive: bool,
) -> tuple[dict[str, Any] | None, int]:
    rows, malformed = read_jsonl(path)
    if not rows:
        return None, malformed
    session_id, project = metadata(source, path, rows)
    activity: list[datetime] = []
    user_messages: list[str] = []
    assistant_messages: list[str] = []
    evidence_signals: list[dict[str, str]] = []
    for row in rows:
        timestamp = row_timestamp(row)
        if timestamp is None:
            continue
        after_end = timestamp >= end if end_exclusive else timestamp > end
        if timestamp < start or after_end:
            continue
        activity.append(timestamp)
        signal = evidence_signal(source, row)
        if signal and signal not in evidence_signals:
            evidence_signals.append(signal)
        for role, text in messages_for(source, row):
            safe_text = redact(text)
            if not safe_text:
                continue
            if role == "user":
                user_messages.append(safe_text)
            elif role == "assistant":
                assistant_messages.append(safe_text)
    if not activity:
        return None, malformed
    return {
        "source": source,
        "session_id": session_id,
        "project": project,
        "activity_start": min(activity).isoformat(),
        "activity_end": max(activity).isoformat(),
        "first_user": user_messages[0] if user_messages else "",
        "last_assistant": assistant_messages[-1] if assistant_messages else "",
        "message_count": len(user_messages) + len(assistant_messages),
        "evidence_signals": evidence_signals,
    }, malformed


def parse_root(value: str) -> tuple[str, Path]:
    source, separator, raw_path = value.partition("=")
    if not separator or source not in {"codex", "claude-code", "pi", "trae"} or not raw_path:
        raise argparse.ArgumentTypeError("--root must be SOURCE=PATH; SOURCE is codex, claude-code, pi, or trae")
    return source, Path(raw_path).expanduser()


def cli() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True, help="Inclusive ISO 8601 start timestamp")
    end_group = parser.add_mutually_exclusive_group(required=True)
    end_group.add_argument("--end", help="Inclusive ISO 8601 end timestamp")
    end_group.add_argument("--end-exclusive", help="Exclusive ISO 8601 end timestamp; preferred for whole weeks")
    parser.add_argument("--root", action="append", type=parse_root, default=[], help="Override roots with SOURCE=PATH")
    return parser.parse_args()


def main() -> int:
    args = cli()
    start = parse_timestamp(args.start)
    end_exclusive = args.end_exclusive is not None
    end = parse_timestamp(args.end_exclusive or args.end)
    if start is None or end is None or start > end:
        print("invalid --start/--end range", file=sys.stderr)
        return 2
    roots = args.root or list(DEFAULT_ROOTS)
    sessions: list[dict[str, Any]] = []
    missing_roots: list[str] = []
    malformed_records = 0
    for source, root in roots:
        if not root.is_dir():
            missing_roots.append(source)
            continue
        for path in root.rglob("*.jsonl"):
            if source == "trae" and not path.name.startswith("session_memory_"):
                continue
            session, malformed = collect_file(source, path, start, end, end_exclusive)
            malformed_records += malformed
            if session:
                sessions.append(session)
    sessions.sort(key=lambda item: (item["activity_start"], item["source"], item["session_id"]))
    found = dict(sorted(Counter(item["source"] for item in sessions).items()))
    result = {
        "range": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "semantics": "[start,end)" if end_exclusive else "[start,end]",
        },
        "coverage": {
            "mode": "local-fallback",
            "found_by_source": found,
            "configured_sources": sorted(set(source for source, _ in roots)),
            "unconfigured_sources": sorted({"codex", "claude-code", "pi", "trae"} - {source for source, _ in roots}),
            "missing_roots": sorted(set(missing_roots)),
            "malformed_records": malformed_records,
        },
        "sessions": sessions,
    }
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
