# Murmel

**Hold a key, speak, and the text appears where you type.** Offline voice dictation for Linux (X11).

Murmel is a modified version of [Brepper](https://github.com/winidi/brepper-dictate).
Based on Brepper by Dirk Winiecki (https://brepper.com). It is not Brepper and does not come from
its author. Like Brepper, it is free software under the GNU AGPL 3.0 with the additional terms in
[LICENSE-ADDITIONAL-TERMS](LICENSE-ADDITIONAL-TERMS).

Murmel keeps Brepper's dictation and drops the rest (the circle, the bot, written text, updates,
Windows and macOS). What it adds:

- The text of a long dictation is decoded while you speak: when you let go, only the last few
  seconds are left, so a minute of speech appears as fast as one sentence
- The microphone stays open and the last 0.5 s before the key press is kept, so the first words
  are not cut off
- Up to five hotkeys; Caps Lock toggles and its light follows the recording
- Runs as a Krake app (`--krake`): no tray icon of its own, commands through a local socket

## How it works

1. **Hold** the hotkey (or tap it to start and again to stop).
2. **Speak.**
3. **Let go.** The text is pasted where your cursor is.

Speech is recognised on this computer by NVIDIA's Parakeet (German: primeline; 25 European
languages: TDT 0.6B v3) through sherpa-onnx. Groq and OpenAI can be used instead.

## Run from source

```bash
./install.sh            # system packages, then .venv with requirements.txt
python3 gui.py          # or: systemctl --user start murmel (under Krake)
```

Settings live in `~/.config/dictate/config.json`, the log in `~/.local/state/dictate/dictate.log`.
Tests: `python3 -m pytest tests`.

## Thanks

[NVIDIA Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) and
[primeline](https://huggingface.co/flozen1981/parakeet-primeline-onnx) (speech models, CC-BY-4.0) ·
[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) ·
[Qt / PyQt](https://riverbankcomputing.com/software/pyqt/). Full list: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## License

[GNU AGPLv3](LICENSE) with [additional terms](LICENSE-ADDITIONAL-TERMS). Brepper's history up to
December 2026 was released under the MIT license and stays available under it; everything since is
AGPLv3.
