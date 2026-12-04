<p align="center">
  <img src="docs/hero.svg" width="100%" alt="Murmel: a key is held, a milk-glass pill with waves listens, and the text appears in a notes window">
</p>

# Murmel

**Hold a key, speak, and the text appears where you type.** Offline voice dictation for Linux (X11).

Murmel is a modified version of [Brepper](https://github.com/winidi/brepper-dictate).
Based on Brepper by Dirk Winiecki (https://brepper.com). It is not Brepper and does not come from
its author. Like Brepper, it is free software under the GNU AGPL 3.0 with the additional terms in
[LICENSE-ADDITIONAL-TERMS](LICENSE-ADDITIONAL-TERMS).

Murmel keeps Brepper's dictation and drops the rest (the circle, the bot, written text, updates,
Windows and macOS). What it changes:

- **Decoding while you speak.** At each pause after 10 s of speech, the part before it is decoded
  on a second copy of the model while you keep talking. When you let go only the rest is left, so
  a minute of speech appears about as fast as one sentence (an 84 s take: 0.6 s instead of 9.7 s).
- **No false full stops at those cuts.** Each piece is decoded with 4 s of the audio before and
  after it, and only its own words are kept, so the model knows the sentence goes on.
- **Hold or toggle per hotkey.** Up to five hotkeys, each set to *Hold* (speak while the key is
  down) or *Toggle* (tap to start, tap again to insert). Caps Lock toggles unless set otherwise,
  and its light follows the recording.
- **Teach it words.** Dictate a name or a short phrase with the *Learn a word* key: a window shows
  what Murmel heard, all selected. Type the right spelling over it and press Enter. Then say it
  again with the same key, as often as you like, mumbled too: each try shows how it was heard and
  whether preferring the word would have fixed it. Enter learns it: every misheard spelling becomes
  a "heard -> right" rule, and the word is preferred in recognition only if that got more tries
  right, so everything else stays fast.
- **Private by default.** Recordings of your dictations are never stored; *Settings → Privacy*
  shows what is kept (the text history, recordings of learned words if you want them), where, and
  for how long, with Off and Delete now for each.
- **A pill while you dictate.** A small milk-glass pill above the panel in the middle of the
  screen: thin dark waves rise with your voice, after you let go one pulse runs across until the
  text is in, then it fades. It never takes the focus. *Settings → Indicator*: bottom, top or off.
- **The first words are kept.** The microphone stays open and the last 0.5 s before the key press
  is part of the recording, so a sleeping USB microphone no longer cuts off the start.
- **Light.** One process with two speech models, about 1.8 GB of memory.
- **A Krake app.** Started with `--krake` (as `murmel.service`), it shows no tray icon of its own;
  Krake's menu sends *show*, *paste-last*, *copy-last* and *history* through a local socket.

## How it works

1. **Press** a hotkey: hold it, or tap it if it is set to *Toggle*.
2. **Speak.**
3. **Let go**, or tap again. The text is pasted where your cursor is, with a space after it.

Esc throws a recording away; so does any other key or click while a held hotkey is down (a
shortcut such as Ctrl+C), and a hold shorter than the minimum under *Settings → Advanced* is
discarded. Optional single keys paste or copy the last dictation again
(*Settings → Advanced*), and the history window keeps past dictations with search and statistics.

Speech is recognised on this computer by NVIDIA's Parakeet through sherpa-onnx: *primeline* for
German, or *TDT 0.6B v3* for 25 European languages, which finds the language itself. Groq and
OpenAI can be used instead. "Wrong -> Right" lines under *Names and terms* fix words in every
transcript.

The timing of each dictation is in the log: `transcribed … (N pieces during the take)` and
`text out … after the take ended`.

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
