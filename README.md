<p align="center">
  <img src="assets/logo.png" alt="A folded page with sound waves" width="160">
</p>

<h1 align="center">read-last-message</h1>

<p align="center">
  Hear the latest reply. The words stay out of the chat.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/platform-macOS-lightgrey.svg" alt="macOS">
  <img src="https://img.shields.io/badge/python-3.9%2B-blue.svg" alt="Python 3.9 or newer">
</p>

`read-last-message` is a skill for Claude Code, Codex, OpenCode, and Grok. It speaks the latest assistant reply with a small voice that runs on your Mac. It does not type that reply, a quote, or a summary back into the chat.

The voice is downloaded once, then works offline. There is no account and no API key.

## Install

```bash
git clone https://github.com/shaunbarney/read-last-message.git
cd read-last-message
mkdir -p ~/.agents/skills ~/.claude/skills ~/.codex/skills ~/.grok/skills ~/.config/opencode/skills
ln -sfn "$PWD" ~/.agents/skills/read-last-message
ln -sfn "$PWD" ~/.claude/skills/read-last-message
ln -sfn "$PWD" ~/.codex/skills/read-last-message
ln -sfn "$PWD" ~/.grok/skills/read-last-message
ln -sfn "$PWD" ~/.config/opencode/skills/read-last-message
```

Start a new chat. If OpenCode was already open, quit it and open it again so it loads the skill.

| App | Skill folder |
| --- | --- |
| Claude Code | `~/.claude/skills/read-last-message` |
| Codex | `~/.agents/skills/read-last-message` |
| OpenCode | `~/.config/opencode/skills/read-last-message` |
| Grok | `~/.grok/skills/read-last-message` |

Codex reads `~/.agents/skills`. The install also links `~/.codex/skills/read-last-message` to the same folder. Link the skill folder. A link that replaces only `SKILL.md` is ignored, and a skill folder whose name starts with a dot is ignored. OpenCode also reads `~/.agents/skills` and `~/.claude/skills`. The OpenCode link above is the direct one.

## Use

| App | Type this |
| --- | --- |
| Claude Code | `/read-last-message` |
| Grok | `/read-last-message` |
| Codex | `$read-last-message` |
| OpenCode | `/skills` or `@read-last-message` |

Codex also lists this skill under `/skills`. You should hear the latest reply. The chat stays empty. If speech cannot start, the only chat text is `Speech failed.`

The script recognizes Claude Code, Codex, OpenCode, and Grok from the environment those apps set. Pass a host only when that choice is wrong:

```bash
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py --host claude
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py --host codex
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py --host opencode
python3 ~/.agents/skills/read-last-message/scripts/read_last_message.py --host grok
```

Do not pass the reply on the command line. The script reads the current chat itself.

## What you hear

The script keeps the latest assistant reply in the current project.

- Markup that is not words is left out. A heading, a link, or a code fence is not read as punctuation noise.
- The words are not summarized and an earlier turn is not substituted.
- Claude thoughts, OpenCode reasoning, and tool calls are left out.
- OpenCode reads the local database at `~/.local/share/opencode/opencode.db`. It uses the current session when OpenCode provides `OPENCODE_SESSION_ID`. Otherwise it uses the newest chat for the folder you are in.
- Claude Code and Codex read the newest transcript for that same folder.

## Voice

Speech uses [nano-edge-tts-standalone](https://huggingface.co/drmhse/nano-edge-tts-standalone) v2.4, an ONNX model distilled from Kokoro-82M. Its published English naturalness is UTMOS 4.487. The voice is `af_heart` at 24 kHz.

The weights stay under 100 MB. The first reply downloads them into `~/.cache/read-last-message/`. Later replies run offline. The Mac `say` voice is not used. Playback uses `afplay`.

The model is Apache-2.0. That license applies to the voice weights, not to this skill. This skill is MIT.

## Requirements

- macOS, because playback uses `/usr/bin/afplay`
- Python 3.9 or newer
- About 100 MB of free space in the cache the first time the voice downloads

No PyTorch install is required.

## Development

```bash
python3 tests/test_read_last_message.py
```

The tests check that the spoken words are the latest reply, that Claude Code, Codex, OpenCode, and Grok transcripts are read from the current project, and that the system `say` command is not called. A captured run writes the words to a file instead of playing them.

## License

The code in this repository is [MIT](LICENSE). Copyright (c) 2026 Shaun Barney.

The downloaded voice model remains under its own Apache-2.0 license.
