---
name: read-last-message
description: Speaks the latest assistant reply aloud with a small local neural voice and does not type that reply in the chat. Use when the user runs /read-last-message or asks to hear the last reply read out.
license: MIT
compatibility: macOS, Python 3.9 or newer, and a local ONNX voice. No network speech service and no API key.
---

# Read the last message

Speak the latest assistant reply. Do not write that reply, a quote, or a summary in the chat. End the turn without chat text when the host allows it.

Run only this, with the reply nowhere in the command:

```bash
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py
```

The script reads this conversation, keeps the latest assistant reply's words, drops markup that is not words, and speaks those words with the local neural voice nano-edge-tts. It does not print the reply. It does not call the Mac `say` command or a network voice.

If that path is missing, run `scripts/read_last_message.py` next to this file. Pass `--host grok`, `--host claude`, `--host codex`, or `--host opencode` only when the automatic host is wrong. Never pass the reply itself.

If the script fails, the chat may say `Speech failed.` and nothing else.
