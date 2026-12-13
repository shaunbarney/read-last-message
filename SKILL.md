---
name: read-last-message
description: Speak the latest assistant reply aloud and type no chat text. Use when the user runs $read-last-message, /read-last-message, or @read-last-message, or asks to hear the last reply.
license: MIT
compatibility: macOS, Python 3.9 or newer, and a local ONNX voice. No network speech service and no API key.
---

# Read the last message

Run only this command. Write no chat text.

```bash
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py
```

Do not write a status sentence about reading the reply. The only chat text is `Speech failed.` when that command fails.

| App | Type this |
| --- | --- |
| Claude Code | `/read-last-message` |
| Grok | `/read-last-message` |
| Codex | `$read-last-message` |
| OpenCode | `/skills` or `@read-last-message` |

If that path is missing, run `scripts/read_last_message.py` next to this file. Pass `--host grok`, `--host claude`, `--host codex`, or `--host opencode` only when the automatic host is wrong. Never pass the reply itself.
