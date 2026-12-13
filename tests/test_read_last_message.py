#!/usr/bin/env python3
"""Drive the shipped speech entry against a multi-turn fixture."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "read_last_message.py"
FIXTURE = ROOT / "tests" / "fixtures" / "conversation.json"
ANNOUNCEMENT = ROOT / "tests" / "fixtures" / "announcement.json"
ANNOUNCEMENT_MISSPELLED = ROOT / "tests" / "fixtures" / "announcement-alowed.json"
ANNOUNCEMENT_STATUS = ROOT / "tests" / "fixtures" / "announcement-status.jsonl"
HOST_FIXTURES = {
    "grok": ROOT / "tests" / "fixtures" / "grok.jsonl",
    "claude": ROOT / "tests" / "fixtures" / "claude.jsonl",
    "codex": ROOT / "tests" / "fixtures" / "codex.jsonl",
}
EXPECTED = "The latest reply says the window is open. See the notes."
HOST_EXPECTED = "The latest reply says the window is open."
CHUNK_GAP = ROOT / "tests" / "fixtures" / "grok-chunk-gap.jsonl"
CHUNK_GAP_EXPECTED = "The count is three. The skill is ready."
EARLIER = "alpha bravo"


def _keystroke_rows(text: str) -> dict[str, str]:
    """Rows from the published 'Type this' table. Cells keep their backticks."""
    rows: dict[str, str] = {}
    in_table = False
    for line in text.splitlines():
        if line.startswith("| App | Type this |"):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0].startswith("-"):
            continue
        rows[cells[0]] = cells[1]
    return rows

FAKE_SAY = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import os
    from pathlib import Path
    import sys

    Path(os.environ["SAY_MARKER"]).write_text("invoked", encoding="utf-8")
    sys.stdin.read()
    raise SystemExit(0)
    """
)


class ReadLastMessageTest(unittest.TestCase):
    def _run(self, conversation: Path) -> tuple[subprocess.CompletedProcess[str], str, bool]:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            capture = Path(tmp) / "spoken.txt"
            marker = Path(tmp) / "system-voice-invoked"
            fake = bin_dir / "say"
            fake.write_text(FAKE_SAY, encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir)
            env["SAY_MARKER"] = str(marker)
            env["READ_LAST_MESSAGE_CAPTURE"] = str(capture)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--conversation", str(conversation)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            return proc, capture.read_text(encoding="utf-8"), marker.exists()

    def test_speaks_last_assistant_reply(self) -> None:
        proc, spoken, system_voice = self._run(FIXTURE)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(spoken, EXPECTED)
        self.assertNotIn(EARLIER, spoken)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn(EXPECTED, proc.stdout)
        self.assertNotIn(EARLIER, proc.stdout)
        self.assertFalse(system_voice)
        print(
            f"spoken={spoken!r} stdout_empty={proc.stdout == ''} "
            f"earlier_absent={EARLIER not in spoken} system_voice={system_voice} "
            f"exit={proc.returncode}"
        )

    def test_read_announcement_is_skipped_for_the_previous_reply(self) -> None:
        first: str | None = None
        for path in (ANNOUNCEMENT, ANNOUNCEMENT_MISSPELLED, ANNOUNCEMENT_STATUS):
            spoken_once = ""
            for _launch in (1, 2):
                proc, spoken, system_voice = self._run(path)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(spoken, EXPECTED)
                self.assertNotIn("I'll read the last reply", spoken)
                self.assertNotIn("leave it out of the chat", spoken)
                self.assertNotIn("was read aloud", spoken)
                self.assertNotIn("aloud", spoken)
                self.assertNotIn("alowed", spoken)
                self.assertNotIn(EARLIER, spoken)
                self.assertEqual(proc.stdout, "")
                self.assertFalse(system_voice)
                if spoken_once:
                    self.assertEqual(spoken, spoken_once)
                spoken_once = spoken
            self.assertIsNotNone(spoken_once)
            if first is None:
                first = spoken_once
            else:
                self.assertEqual(spoken_once, first)
        print(f"announcement_skipped spoken={first!r} launches=2 stdout_empty=True")

    def test_shipped_skill_names_each_hosts_keystroke(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for label, text in (("SKILL.md", skill), ("README.md", readme)):
            rows = _keystroke_rows(text)
            with self.subTest(file=label):
                self.assertIn("$read-last-message", rows["Codex"])
                self.assertNotIn("/read-last-message", rows["Codex"])
                self.assertIn("/read-last-message", rows["Claude Code"])
                self.assertIn("/read-last-message", rows["Grok"])
                opencode = rows["OpenCode"]
                self.assertTrue(
                    "/skills" in opencode or "@read-last-message" in opencode,
                    opencode,
                )
        self.assertIn("$read-last-message", skill)
        self.assertIn("hear the last reply", skill)
        self.assertNotIn("type `/read-last-message`", readme.lower())
        for line in readme.splitlines():
            visible = re.sub(r"`[^`]*`", "", line)
            visible = re.sub(r"~/[^\s]+", "", visible)
            if "codex" in visible.lower() and "/read-last-message" in visible:
                self.fail(f"README tells Codex to use the slash command: {line}")
        print(
            "keystrokes "
            f"codex={_keystroke_rows(readme)['Codex']!r} "
            f"claude={_keystroke_rows(readme)['Claude Code']!r} "
            f"grok={_keystroke_rows(readme)['Grok']!r} "
            f"opencode={_keystroke_rows(readme)['OpenCode']!r}"
        )

    def test_host_transcripts_speak_the_last_reply_only(self) -> None:
        for name, path in HOST_FIXTURES.items():
            with self.subTest(host=name):
                proc, spoken, system_voice = self._run(path)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(spoken, HOST_EXPECTED)
                self.assertNotIn(EARLIER, spoken)
                self.assertNotIn("Do not speak this thought", spoken)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn(HOST_EXPECTED, proc.stdout)
                self.assertFalse(system_voice)

    def test_grok_chunks_without_a_boundary_space_stay_separate_sentences(self) -> None:
        proc, spoken, system_voice = self._run(CHUNK_GAP)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(spoken, CHUNK_GAP_EXPECTED)
        self.assertNotIn("three.The", spoken)
        self.assertNotIn(EARLIER, spoken)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn(CHUNK_GAP_EXPECTED, proc.stdout)
        self.assertFalse(system_voice)
        print(
            f"chunk_gap_spoken={spoken!r} glued={'three.The' in spoken} "
            f"stdout_empty={proc.stdout == ''} earlier_absent={EARLIER not in spoken} "
            f"system_voice={system_voice} exit={proc.returncode}"
        )

    def _neural(self, audio: Path, marker: Path, bin_dir: Path) -> tuple[subprocess.CompletedProcess[str], float]:
        env = os.environ.copy()
        env.pop("READ_LAST_MESSAGE_CAPTURE", None)
        env["PATH"] = str(bin_dir)
        env["SAY_MARKER"] = str(marker)
        started = time.perf_counter()
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--conversation",
                str(FIXTURE),
                "--audio-out",
                str(audio),
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        return proc, time.perf_counter() - started

    def test_neural_voice_writes_audio_without_the_system_voice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake = bin_dir / "say"
            fake.write_text(FAKE_SAY, encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            marker = root / "system-voice-invoked"
            warmup = root / "warmup.wav"
            proc, _wall = self._neural(warmup, marker, bin_dir)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, "")
            self.assertFalse(marker.exists())
            for index in (1, 2):
                audio = root / f"run-{index}.wav"
                proc, wall = self._neural(audio, marker, bin_dir)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn(EXPECTED, proc.stdout)
                self.assertFalse(marker.exists())
                self.assertGreater(audio.stat().st_size, 1000)
                with wave.open(str(audio)) as handle:
                    duration = handle.getnframes() / handle.getframerate()
                self.assertGreater(duration, wall)
                self.assertLess(wall, 1.0)
                print(
                    f"neural_run={index} wall={wall:.3f} audio={duration:.3f} "
                    f"bytes={audio.stat().st_size} stdout_empty={proc.stdout == ''} "
                    f"system_voice=False exit={proc.returncode}"
                )

    def test_claude_project_folder_matches_claude_code(self) -> None:
        spec = importlib.util.spec_from_file_location("read_last_message", SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(
            module.claude_project_slug(Path("/Users/shaunbarney/Developer/SovraHarnessRust")),
            "-Users-shaunbarney-Developer-SovraHarnessRust",
        )
        self.assertEqual(
            module.claude_project_slug(Path("/repo/.claude/worktrees/demo")),
            "-repo--claude-worktrees-demo",
        )

    def _module(self):
        spec = importlib.util.spec_from_file_location("read_last_message_hosts", SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _speak(self, args: list[str], **extra: str) -> tuple[subprocess.CompletedProcess[str], str, bool]:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            capture = Path(tmp) / "spoken.txt"
            marker = Path(tmp) / "system-voice-invoked"
            fake = bin_dir / "say"
            fake.write_text(FAKE_SAY, encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            env = os.environ.copy()
            for name in (
                "GROK_SESSION_ID",
                "CLAUDECODE",
                "CLAUDE_CODE_ENTRYPOINT",
                "CODEX_THREAD_ID",
                "CODEX_SANDBOX",
                "OPENCODE_SESSION_ID",
                "OPENCODE_CLIENT",
                "OPENCODE_DB",
                "OPENCODE_DATA_DIR",
            ):
                env.pop(name, None)
            env["PATH"] = str(bin_dir)
            env["SAY_MARKER"] = str(marker)
            env["READ_LAST_MESSAGE_CAPTURE"] = str(capture)
            env["GROK_HOME"] = str(Path(tmp) / "empty-grok")
            env.update(extra)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), *args],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            spoken = capture.read_text(encoding="utf-8") if capture.is_file() else ""
            return proc, spoken, marker.exists()

    def test_claude_codex_and_opencode_read_the_current_project(self) -> None:
        module = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            claude_home = root / "claude"
            slug = module.claude_project_slug(project)
            session = claude_home / "projects" / slug
            session.mkdir(parents=True)
            shutil.copy(HOST_FIXTURES["claude"], session / "current.jsonl")
            decoy = claude_home / "projects" / "other-project"
            decoy.mkdir()
            (decoy / "newer.jsonl").write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {"role": "assistant", "content": [{"type": "text", "text": EARLIER}]},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            proc, spoken, system_voice = self._speak(
                ["--host", "auto", "--cwd", str(project)],
                CLAUDECODE="1",
                CLAUDE_CONFIG_DIR=str(claude_home),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(spoken, HOST_EXPECTED)
            self.assertNotIn(EARLIER, spoken)
            self.assertEqual(proc.stdout, "")
            self.assertFalse(system_voice)

            codex_home = root / "codex" / "sessions"
            wrong = codex_home / "2026" / "12" / "13"
            wrong.mkdir(parents=True)
            matching = codex_home / "2026" / "12" / "12"
            matching.mkdir()
            (wrong / "newer.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"type": "session_meta", "payload": {"cwd": "/somewhere/else"}}),
                        json.dumps(
                            {
                                "type": "response_item",
                                "payload": {
                                    "role": "assistant",
                                    "content": [{"type": "output_text", "text": EARLIER}],
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            shutil.copy(HOST_FIXTURES["codex"], matching / "current.jsonl")
            current = (matching / "current.jsonl").read_text(encoding="utf-8")
            current = current.replace('"/tmp/example"', json.dumps(str(project.resolve())))
            (matching / "current.jsonl").write_text(current, encoding="utf-8")
            os.utime(wrong / "newer.jsonl", (2_000_000_000, 2_000_000_000))
            proc, spoken, system_voice = self._speak(
                ["--host", "auto", "--cwd", str(project)],
                CODEX_THREAD_ID="thread-1",
                CODEX_HOME=str(root / "codex"),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(spoken, HOST_EXPECTED)
            self.assertNotIn(EARLIER, spoken)
            self.assertEqual(proc.stdout, "")
            self.assertFalse(system_voice)

            database = root / "opencode.db"
            self._write_opencode_v2(database, project)
            proc, spoken, system_voice = self._speak(
                ["--host", "auto", "--cwd", str(project)],
                OPENCODE_SESSION_ID="",
                OPENCODE_CLIENT="cli",
                OPENCODE_DB=str(database),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(spoken, HOST_EXPECTED)
            self.assertNotIn(EARLIER, spoken)
            self.assertNotIn("Do not speak this thought", spoken)
            self.assertEqual(proc.stdout, "")
            self.assertFalse(system_voice)
            os.environ["OPENCODE_DB"] = str(database)
            os.environ["OPENCODE_SESSION_ID"] = "child"
            try:
                selected = module.opencode_messages(project)
            finally:
                os.environ.pop("OPENCODE_DB", None)
                os.environ.pop("OPENCODE_SESSION_ID", None)
            self.assertIsNotNone(selected)
            self.assertEqual(module.last_speakable(selected), EARLIER)

            legacy = root / "legacy.db"
            self._write_opencode_legacy(legacy, project)
            proc, spoken, system_voice = self._speak(
                ["--host", "opencode", "--cwd", str(project)],
                OPENCODE_DB=str(legacy),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(spoken, HOST_EXPECTED)
            self.assertNotIn(EARLIER, spoken)
            self.assertEqual(proc.stdout, "")
            self.assertFalse(system_voice)

    def _write_opencode_v2(self, database: Path, project: Path) -> None:
        with contextlib.closing(sqlite3.connect(database)) as connection:
            connection.executescript(
                """
                CREATE TABLE session_v2 (
                    id TEXT PRIMARY KEY,
                    directory TEXT,
                    parent_id TEXT,
                    time_updated INTEGER,
                    time_archived INTEGER
                );
                CREATE TABLE session_message (
                    id TEXT PRIMARY KEY,
                    session_id TEXT,
                    type TEXT,
                    seq INTEGER,
                    data TEXT
                );
                CREATE TABLE session_part (
                    message_id TEXT,
                    session_id TEXT,
                    ordinal INTEGER,
                    type TEXT,
                    data TEXT
                );
                """
            )
            connection.execute(
                "INSERT INTO session_v2 VALUES ('other', '/elsewhere', NULL, 50, NULL)"
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('other-assistant', 'other', 'assistant', 1, '{}')"
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'other', 1, 'text', ?)",
                ("other-assistant", json.dumps({"type": "text", "text": EARLIER})),
            )
            connection.execute(
                "INSERT INTO session_v2 VALUES ('child', ?, 'parent', 40, NULL)",
                (str(project.resolve()),),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('child-assistant', 'child', 'assistant', 1, '{}')"
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'child', 1, 'text', ?)",
                ("child-assistant", json.dumps({"type": "text", "text": EARLIER})),
            )
            connection.execute(
                "INSERT INTO session_v2 VALUES ('current', ?, NULL, 10, NULL)",
                (str(project.resolve()),),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('user-old', 'current', 'user', 1, ?)",
                (json.dumps({"text": "What changed?"}),),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('assistant-old', 'current', 'assistant', 2, '{}')"
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'current', 1, 'text', ?)",
                ("assistant-old", json.dumps({"type": "text", "text": EARLIER})),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('user-new', 'current', 'user', 3, ?)",
                (json.dumps({"text": "/read-last-message"}),),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('assistant-new', 'current', 'assistant', 4, '{}')"
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'current', 1, 'reasoning', ?)",
                (
                    "assistant-new",
                    json.dumps({"type": "reasoning", "text": "Do not speak this thought."}),
                ),
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'current', 2, 'text', ?)",
                (
                    "assistant-new",
                    json.dumps({"type": "text", "text": "The **latest** reply says the window is open."}),
                ),
            )
            connection.execute(
                "INSERT INTO session_message VALUES ('assistant-tool', 'current', 'assistant', 5, '{}')"
            )
            connection.execute(
                "INSERT INTO session_part VALUES (?, 'current', 1, 'tool', ?)",
                ("assistant-tool", json.dumps({"type": "tool", "text": EARLIER})),
            )
            connection.commit()

    def _write_opencode_legacy(self, database: Path, project: Path) -> None:
        with contextlib.closing(sqlite3.connect(database)) as connection:
            connection.executescript(
                """
                CREATE TABLE session (
                    id TEXT PRIMARY KEY,
                    directory TEXT NOT NULL,
                    parent_id TEXT,
                    time_updated INTEGER NOT NULL,
                    time_archived INTEGER
                );
                CREATE TABLE message (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    time_created INTEGER NOT NULL,
                    data TEXT NOT NULL
                );
                CREATE TABLE part (
                    id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    time_created INTEGER NOT NULL,
                    data TEXT NOT NULL
                );
                """
            )
            connection.execute(
                "INSERT INTO session VALUES ('current', ?, NULL, 3, NULL)",
                (str(project.resolve()),),
            )
            connection.execute(
                "INSERT INTO message VALUES ('user-1', 'current', 1, ?)",
                (json.dumps({"role": "user"}),),
            )
            connection.execute(
                "INSERT INTO part VALUES ('part-user', 'user-1', 'current', 1, ?)",
                (json.dumps({"type": "text", "text": "What changed?"}),),
            )
            connection.execute(
                "INSERT INTO message VALUES ('assistant-1', 'current', 2, ?)",
                (json.dumps({"role": "assistant", "finish": "stop"}),),
            )
            connection.execute(
                "INSERT INTO part VALUES ('part-old', 'assistant-1', 'current', 2, ?)",
                (json.dumps({"type": "text", "text": EARLIER}),),
            )
            connection.execute(
                "INSERT INTO message VALUES ('user-2', 'current', 3, ?)",
                (json.dumps({"role": "user"}),),
            )
            connection.execute(
                "INSERT INTO part VALUES ('part-user-2', 'user-2', 'current', 3, ?)",
                (json.dumps({"type": "text", "text": "/read-last-message"}),),
            )
            connection.execute(
                "INSERT INTO message VALUES ('assistant-2', 'current', 4, ?)",
                (json.dumps({"role": "assistant", "finish": "stop"}),),
            )
            connection.execute(
                "INSERT INTO part VALUES ('part-thought', 'assistant-2', 'current', 4, ?)",
                (json.dumps({"type": "reasoning", "text": "Do not speak this thought."}),),
            )
            connection.execute(
                "INSERT INTO part VALUES ('part-reply', 'assistant-2', 'current', 5, ?)",
                (json.dumps({"type": "text", "text": "The **latest** reply says the window is open."}),),
            )
            connection.commit()


if __name__ == "__main__":
    unittest.main()
