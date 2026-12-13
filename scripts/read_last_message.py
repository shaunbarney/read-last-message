#!/usr/bin/env python3
"""Speak the latest assistant reply with a local neural voice.

Prints nothing on success. The reply is not written to standard output.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Any


def speakable(text: str) -> str:
    """Drop markup that is not words. Do not change the words themselves."""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>\n]+>", " ", text)
    text = re.sub(r"(?m)^[ \t]*```.*$", " ", text)
    text = text.replace("`", " ")
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*", "", text)
    text = re.sub(r"(?m)^[ \t]*>[ \t]?", "", text)
    text = re.sub(r"(?m)^[ \t]*[-*+][ \t]+", "", text)
    text = re.sub(r"\*\*|__|~~", "", text)
    text = re.sub(r"[*~]+", "", text)
    text = re.sub(r"(?<!\w)_|_(?!\w)", "", text)
    return re.sub(r"\s+", " ", text).strip()


# A turn is a status line when every clause only says the reply will be, or was, read aloud.
_STATUS_CLAUSES = (
    re.compile(
        r"(?:(?:sure|okay|ok|alright),?\s+)?"
        r"(?:i(?:'ll| will)|let me|i(?:'m| am) going to)\s+"
        r"read\s+(?:it|(?:the\s+|this\s+)?(?:last\s+|latest\s+)?(?:reply|message|response))"
        r"(?:\s+(?:aloud|alowed|allowed))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:the\s+)?(?:last|latest)\s+(?:reply|message|response)\s+was\s+read"
        r"(?:\s+(?:aloud|alowed|allowed))?",
        re.IGNORECASE,
    ),
    re.compile(r"leave\s+it\s+out\s+of\s+the\s+chat", re.IGNORECASE),
    re.compile(r"(?:write|type)\s+no\s+chat\s+text", re.IGNORECASE),
)


def _is_read_announcement(words: str) -> bool:
    normalized = words.lower().replace("\u2019", "'").replace("\u2018", "'")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if normalized == "":
        return False
    previous = None
    while previous != normalized:
        previous = normalized
        for pattern in _STATUS_CLAUSES:
            normalized = pattern.sub(" ", normalized)
        normalized = re.sub(r"[.!?,'\"`]+", " ", normalized)
        normalized = re.sub(r"\b(?:and|then)\b", " ", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized == ""


def last_speakable(messages: list[tuple[str, str]]) -> str:
    for role, text in reversed(messages):
        if role != "assistant":
            continue
        words = speakable(text)
        if not words or _is_read_announcement(words):
            continue
        return words
    return ""


def _join(previous: str, text: str, joiner: str) -> str:
    if previous == "":
        return text
    # Streamed Grok chunks use an empty joiner. A chunk boundary is not a
    # word boundary, so add a space only when neither side already has one.
    if joiner == "":
        if previous[-1].isspace() or text[:1].isspace():
            return previous + text
        return previous + " " + text
    return previous + joiner + text


def _add(messages: list[tuple[str, str]], role: str, text: str, joiner: str) -> None:
    if role == "assistant" and text == "":
        return
    if messages and messages[-1][0] == role:
        messages[-1] = (role, _join(messages[-1][1], text, joiner))
        return
    messages.append((role, text))


def _block_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
            continue
        if not isinstance(block, dict):
            continue
        if block.get("type") in ("text", "output_text", "input_text"):
            parts.append(str(block.get("text") or ""))
    return "".join(parts)


def from_turns(turns: list[Any]) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role")
        if role not in ("user", "assistant"):
            continue
        _add(messages, str(role), _block_text(turn.get("content")), "\n")
    return messages


def from_grok(records: list[dict[str, Any]]) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    for record in records:
        update = (record.get("params") or {}).get("update")
        if not isinstance(update, dict):
            continue
        kind = update.get("sessionUpdate")
        if kind == "turn_completed" and messages and messages[-1][0] == "assistant":
            messages.append(("user", ""))
            continue
        if kind not in ("user_message_chunk", "agent_message_chunk"):
            continue
        content = update.get("content")
        text = ""
        if isinstance(content, dict):
            text = str(content.get("text") or "")
        elif isinstance(content, str):
            text = content
        role = "user" if kind == "user_message_chunk" else "assistant"
        _add(messages, role, text, "")
    return messages


def from_claude(records: list[dict[str, Any]]) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    for record in records:
        if record.get("isSidechain") is True:
            continue
        kind = record.get("type")
        if kind not in ("user", "assistant"):
            continue
        message = record.get("message") if isinstance(record.get("message"), dict) else {}
        role = message.get("role") or kind
        if role not in ("user", "assistant"):
            continue
        _add(messages, str(role), _block_text(message.get("content")), "\n")
    return messages


def from_codex(records: list[dict[str, Any]]) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    for record in records:
        if record.get("type") != "response_item":
            continue
        payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
        role = payload.get("role")
        if role not in ("user", "assistant"):
            continue
        _add(messages, str(role), _block_text(payload.get("content")), "\n")
    return messages


def load_messages(path: Path) -> list[tuple[str, str]]:
    raw = path.read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("turns"), list):
        return from_turns(data["turns"])
    records: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if isinstance(record, dict):
            records.append(record)
    if any(record.get("method") for record in records[:30]):
        return from_grok(records)
    if any(record.get("type") == "response_item" for record in records[:80]):
        return from_codex(records)
    return from_claude(records)


def claude_project_slug(cwd: Path) -> str:
    # Claude Code names a project folder by turning every non-letter in the
    # absolute path into a hyphen, so "/repo/.claude" becomes "--claude".
    return "".join(char if char.isalnum() else "-" for char in str(cwd.resolve()))


def _newest(paths: list[Path]) -> list[Path]:
    existing = [path for path in paths if path.is_file()]
    return sorted(existing, key=lambda path: path.stat().st_mtime, reverse=True)


def grok_transcript(explicit: str | None) -> Path | None:
    root = Path(os.environ.get("GROK_HOME", Path.home() / ".grok"))
    session_id = explicit or os.environ.get("GROK_SESSION_ID")
    if session_id:
        matches = list(root.glob(f"sessions/**/{session_id}/updates.jsonl"))
        if matches:
            return matches[0]
    newest = _newest(list(root.glob("sessions/**/updates.jsonl")))
    return newest[0] if newest else None


def claude_transcript(cwd: Path) -> Path | None:
    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
    folder = projects / claude_project_slug(cwd)
    files = _newest([path for path in folder.glob("*.jsonl")] if folder.is_dir() else [])
    if files:
        return files[0]
    files = _newest(
        [path for path in projects.glob("*/*.jsonl") if "subagent" not in path.parts]
    )
    return files[0] if files else None


def _codex_cwd(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as handle:
            for _ in range(5):
                line = handle.readline()
                if not line:
                    break
                record = json.loads(line)
                payload = record.get("payload") if isinstance(record, dict) else None
                if isinstance(payload, dict) and isinstance(payload.get("cwd"), str):
                    return payload["cwd"]
    except (OSError, json.JSONDecodeError):
        return ""
    return ""


def codex_transcript(cwd: Path) -> Path | None:
    root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions"
    files = _newest(list(root.glob("**/*.jsonl")))[:40]
    wanted = str(cwd.resolve())
    for path in files:
        if _codex_cwd(path) == wanted:
            return path
    return files[0] if files else None


def detect_host() -> str:
    if os.environ.get("GROK_SESSION_ID"):
        return "grok"
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        return "claude"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex"
    if os.environ.get("OPENCODE_SESSION_ID") or os.environ.get("OPENCODE_CLIENT"):
        return "opencode"
    return "grok"


def transcript_for(host: str, cwd: Path) -> Path | None:
    if host == "claude":
        return claude_transcript(cwd)
    if host == "codex":
        return codex_transcript(cwd)
    if host == "opencode":
        return None
    return grok_transcript(None)


def _ident(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
        raise ValueError(name)
    return name


def opencode_database_path() -> Path:
    configured = os.environ.get("OPENCODE_DB")
    if configured:
        return Path(configured).expanduser()
    data_dir = os.environ.get("OPENCODE_DATA_DIR")
    if data_dir:
        return Path(data_dir).expanduser() / "opencode.db"
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home.expanduser() / "opencode" / "opencode.db"


def _directory_matches(stored: str, cwd: Path) -> bool:
    if stored == "":
        return False
    wanted = {str(cwd), str(cwd.resolve())}
    if stored in wanted:
        return True
    try:
        return str(Path(stored).expanduser().resolve()) in wanted
    except OSError:
        return False


def _columns(database: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in database.execute(f"PRAGMA table_info({_ident(table)})")}


def _json_object(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _message_body(data: dict[str, Any]) -> str:
    text = data.get("text")
    if isinstance(text, str) and text:
        return text
    return _block_text(data.get("content"))


def _part_words(raw: str) -> str:
    data = _json_object(raw)
    kind = data.get("type")
    if kind not in (None, "text"):
        return ""
    if data.get("ignored") or data.get("synthetic"):
        return ""
    text = data.get("text")
    return text if isinstance(text, str) else ""


def _opencode_schema(database: sqlite3.Connection) -> tuple[str, str, str] | None:
    names = {str(row[0]) for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if {"session_v2", "session_message", "session_part"} <= names:
        return ("session_v2", "session_message", "session_part")
    if {"session", "message", "part"} <= names:
        return ("session", "message", "part")
    return None


def _opencode_session_id(database: sqlite3.Connection, table: str, cwd: Path) -> str | None:
    table = _ident(table)
    columns = _columns(database, table)
    if "id" not in columns:
        return None
    session_id = os.environ.get("OPENCODE_SESSION_ID")
    if session_id:
        row = database.execute(f"SELECT id FROM {table} WHERE id = ?", (session_id,)).fetchone()
        if row is not None:
            return str(row["id"])
    where: list[str] = []
    if "parent_id" in columns:
        where.append("parent_id IS NULL")
    if "time_archived" in columns:
        where.append("time_archived IS NULL")
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    order = "time_updated DESC, id DESC" if "time_updated" in columns else "id DESC"
    directory = "directory" if "directory" in columns else "NULL AS directory"
    rows = database.execute(f"SELECT id, {directory} FROM {table} {clause} ORDER BY {order}")
    for row in rows:
        stored = row["directory"] if isinstance(row["directory"], str) else ""
        if _directory_matches(stored, cwd):
            return str(row["id"])
    return None


def _opencode_parts(database: sqlite3.Connection, table: str, session_id: str) -> dict[str, list[str]]:
    table = _ident(table)
    columns = _columns(database, table)
    if "message_id" not in columns:
        return {}
    order = ["message_id"]
    if "ordinal" in columns:
        order.append("ordinal")
    elif "time_created" in columns:
        order.append("time_created")
    if "id" in columns:
        order.append("id")
    type_filter = "AND type = 'text'" if "type" in columns else ""
    rows = database.execute(
        f"SELECT message_id, data FROM {table} WHERE session_id = ? {type_filter} ORDER BY {', '.join(order)}",
        (session_id,),
    )
    grouped: dict[str, list[str]] = {}
    for row in rows:
        text = _part_words(str(row["data"] or ""))
        if text:
            grouped.setdefault(str(row["message_id"]), []).append(text)
    return grouped


def _opencode_turns(
    database: sqlite3.Connection,
    message_table: str,
    part_table: str,
    session_id: str,
) -> list[tuple[str, str]]:
    message_table = _ident(message_table)
    columns = _columns(database, message_table)
    parts = _opencode_parts(database, part_table, session_id)
    if "seq" in columns:
        order = "seq, id"
    elif "time_created" in columns:
        order = "time_created, id"
    else:
        order = "id"
    type_sql = ", type" if "type" in columns else ""
    rows = database.execute(
        f"SELECT id, data{type_sql} FROM {message_table} WHERE session_id = ? ORDER BY {order}",
        (session_id,),
    )
    messages: list[tuple[str, str]] = []
    for row in rows:
        data = _json_object(str(row["data"] or ""))
        kind = row["type"] if "type" in columns else data.get("role")
        if kind not in ("user", "assistant"):
            continue
        if data.get("summary"):
            continue
        part_text = "\n".join(parts.get(str(row["id"]), []))
        body = part_text if part_text else _message_body(data)
        _add(messages, str(kind), body, "\n")
    return messages


def opencode_messages(cwd: Path) -> list[tuple[str, str]] | None:
    path = opencode_database_path()
    if not path.is_file():
        return None
    database: sqlite3.Connection | None = None
    try:
        database = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA query_only = ON")
        schema = _opencode_schema(database)
        if schema is None:
            return None
        session_id = _opencode_session_id(database, schema[0], cwd)
        if session_id is None:
            return None
        return _opencode_turns(database, schema[1], schema[2], session_id)
    except sqlite3.Error:
        return None
    finally:
        if database is not None:
            database.close()


def messages_for(host: str, cwd: Path) -> list[tuple[str, str]] | None:
    if host == "opencode":
        return opencode_messages(cwd)
    path = transcript_for(host, cwd)
    if path is None or not path.is_file():
        return None
    return load_messages(path)


def speak(text: str, audio_out: Path | None) -> None:
    capture = os.environ.get("READ_LAST_MESSAGE_CAPTURE")
    if capture:
        Path(capture).write_text(text, encoding="utf-8")
        return
    from voice import ensure_runtime, play_wav, synthesize_wav

    ensure_runtime()
    audio = synthesize_wav(text)
    if audio_out is not None:
        audio_out.write_bytes(audio)
        return
    play_wav(audio)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--conversation", type=Path)
    parser.add_argument("--audio-out", type=Path)
    parser.add_argument(
        "--host",
        choices=("auto", "grok", "claude", "codex", "opencode"),
        default="auto",
    )
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.conversation is not None:
        if not args.conversation.is_file():
            sys.stderr.write("speech-failed\n")
            return 1
        messages = load_messages(args.conversation)
    else:
        host = detect_host() if args.host == "auto" else args.host
        messages = messages_for(host, args.cwd)
        if messages is None:
            sys.stderr.write("speech-failed\n")
            return 1
    words = last_speakable(messages)
    if not words:
        sys.stderr.write("no-reply\n")
        return 2
    try:
        speak(words, args.audio_out)
    except (OSError, subprocess.CalledProcessError):
        sys.stderr.write("speech-failed\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
