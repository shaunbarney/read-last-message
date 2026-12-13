# read-last-message

`/read-last-message` speaks the latest assistant reply with a small local neural voice. It does not type that reply back into the chat.

The voice is [nano-edge-tts-standalone](https://huggingface.co/drmhse/nano-edge-tts-standalone) v2.4 (Apache-2.0), an ONNX model distilled from Kokoro-82M. Its published English naturalness is UTMOS 4.487. The weights stay under 100 MB, download once into `~/.cache/read-last-message/`, and then run offline. There is no account, API key, or network speech service. The Mac `say` voice is not used. Markup that is not words is left out. The words are not summarized.

```bash
git clone https://github.com/shaunbarney/read-last-message.git
cd read-last-message
mkdir -p ~/.agents/skills ~/.claude/skills ~/.codex/skills ~/.grok/skills
ln -sfn "$PWD" ~/.agents/skills/read-last-message
ln -sfn "$PWD" ~/.claude/skills/read-last-message
ln -sfn "$PWD" ~/.codex/skills/read-last-message
ln -sfn "$PWD" ~/.grok/skills/read-last-message
python3 tests/test_read_last_message.py
```

Then start a new chat and run `/read-last-message`.
