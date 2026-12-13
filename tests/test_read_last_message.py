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
import unittest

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
    import sys
    from pathlib import Path

    args = sys.argv[1:]
    text = ""
    if "-f" in args:
        source = args[args.index("-f") + 1]
        text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()
    Path(os.environ["SAY_CAPTURE"]).write_text(text, encoding="utf-8")
    if "-o" in args:
        Path(args[args.index("-o") + 1]).write_bytes(b"not-the-synthesizer")
    raise SystemExit(0)
    """
)


class ReadLastMessageTest(unittest.TestCase):
    def _run(self, conversation: Path) -> tuple[subprocess.CompletedProcess[str], str]:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            capture = Path(tmp) / "spoken.txt"
            fake = bin_dir / "say"
            fake.write_text(FAKE_SAY, encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
            env["SAY_CAPTURE"] = str(capture)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--conversation", str(conversation)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            return proc, capture.read_text(encoding="utf-8")

    def test_speaks_last_assistant_reply(self) -> None:
        proc, spoken = self._run(FIXTURE)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(spoken, EXPECTED)
        self.assertNotIn(EARLIER, spoken)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn(EXPECTED, proc.stdout)
        self.assertNotIn(EARLIER, proc.stdout)
        print(
            f"spoken={spoken!r} stdout_empty={proc.stdout == ''} "
            f"earlier_absent={EARLIER not in spoken} exit={proc.returncode}"
        )

    def test_host_transcripts_speak_the_last_reply_only(self) -> None:
        for name, path in HOST_FIXTURES.items():
            with self.subTest(host=name):
                proc, spoken = self._run(path)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(spoken, HOST_EXPECTED)
                self.assertNotIn(EARLIER, spoken)
                self.assertNotIn("Do not speak this thought", spoken)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn(HOST_EXPECTED, proc.stdout)

    def test_grok_chunks_without_a_boundary_space_stay_separate_sentences(self) -> None:
        proc, spoken = self._run(CHUNK_GAP)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(spoken, CHUNK_GAP_EXPECTED)
        self.assertNotIn("three.The", spoken)
        self.assertNotIn(EARLIER, spoken)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn(CHUNK_GAP_EXPECTED, proc.stdout)
        print(
            f"chunk_gap_spoken={spoken!r} glued={'three.The' in spoken} "
            f"stdout_empty={proc.stdout == ''} earlier_absent={EARLIER not in spoken} "
            f"exit={proc.returncode}"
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
