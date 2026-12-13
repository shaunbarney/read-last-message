#!/usr/bin/env python3
"""Speak the latest assistant reply with the built-in voice.

Prints nothing on success. The reply is sent to `say` on standard input
and is not written to this process's standard output.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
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


def last_speakable(messages: list[tuple[str, str]]) -> str:
    for role, text in reversed(messages):
        if role != "assistant":
            continue
        words = speakable(text)
        if words:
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
    return "grok"


def transcript_for(host: str, cwd: Path) -> Path | None:
    if host == "claude":
        return claude_transcript(cwd)
    if host == "codex":
        return codex_transcript(cwd)
    return grok_transcript(None)


def speak(text: str, audio_out: Path | None) -> None:
    say = shutil.which("say")
    if say is None:
        raise SystemExit(1)
    command = [say, "-f", "-"]
    if audio_out is not None:
        command = [say, "-o", str(audio_out), "-f", "-"]
    subprocess.run(
        command,
        input=text,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--conversation", type=Path)
    parser.add_argument("--audio-out", type=Path)
    parser.add_argument("--host", choices=("auto", "grok", "claude", "codex"), default="auto")
    parser.add_argument("--cwd", type=Path, default=Path.cwd())
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.conversation is not None:
        path = args.conversation
    else:
        host = detect_host() if args.host == "auto" else args.host
        path = transcript_for(host, args.cwd)
    if path is None or not path.is_file():
        sys.stderr.write("speech-failed\n")
        return 1
    words = last_speakable(load_messages(path))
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
