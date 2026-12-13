#!/usr/bin/env python3
"""Drive the shipped speech entry against a multi-turn fixture."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
