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
- **Learn from mistakes.** When a word comes out wrong, press a *Learn a word* key (up to three,
  for keyboards with different keys): a window shows your last dictation. Double-click the wrong
  word and pick a suggestion (your taught words, words you dictate often, the selection joined into
  one word, and the spelling dictionary of the sentence's language) or type the right one, then
  press Enter; only the words you changed count ("Daten Krake" -> "Datenkrake"). Then, if you like, test it with the same key in any
  sentence with the word, mumbled too: each test shows whether the word came out right, or how it
  was heard instead and whether preferring the word would have fixed it. Enter learns it: every
  misheard spelling becomes a "heard -> right" rule, and the word is preferred in recognition only
  if that got more tests right. Learning in sentences is on purpose: the model hears a word better
  among others than alone, so the rules fit how you actually dictate.
- **Private by default.** Recordings of your dictations are never stored; *Settings → Privacy*
  shows what is kept (the text history, recordings of learned words if you want them), where, and
  for how long, with Off and Delete now for each.
- **Other sound out of the way.** While you dictate, music, videos and calls on this computer are
  turned down (to 20 % of their volume by default) or muted and get their volume back afterwards;
  one you change meanwhile keeps your change. Everything about sound is on its own page,
  *Settings → Sound*, in three parts: *While you dictate* (the wait and the fades, for all of it),
  *This computer* and *Rooms (Music Assistant)*. Optionally the computer's own sound is also taken out of the microphone (PipeWire's
  WebRTC echo canceller, run by Murmel; your sound is not rerouted).
- **Quiet in a meeting.** While Murmel records, dictation or the assistant key, the microphones of
  all other programs are muted (a web meeting in Brave, Zoom, Teams, Discord …), so the people in
  the meeting don't hear you dictate. They are muted the moment the key goes down, before the duck
  delay, and a program that starts recording during the take is muted too. When the take ends,
  after the last trailing syllable (or at once for a take thrown away), exactly the streams Murmel
  muted get their sound back; one you had muted yourself stays muted. Murmel's own recording, its
  echo canceller and recordings of a speaker's sound (a screen share) are left alone.
  *Settings → Sound → This computer → Mute other apps' microphones while recording*: dictation and
  assistant (default), only one of them, or never; `"mute_mics": "both" | "dictation" |
  "assistant" | "off"` in `config.json`, which applies at the next press after a hand edit.
  WirePlumber remembers a program's mute for its next stream, so a meeting left while muted, or a
  Murmel killed mid-take, would start the next meeting muted: Murmel keeps those streams in
  `~/.local/state/dictate/muted-mics.json` and unmutes them at its next start, or the program's
  next stream when it starts.
- **Rooms.** Speakers that play through [Music Assistant](https://music-assistant.io) are heard by
  the microphone too. Each gets its own mode, and Murmel acts only on the room you are in (picked in
  Settings or in Krake's menu), only while it plays. A Music Assistant player that plays on this
  computer, such as a web player in the browser, is no room: it is listed under *This computer*
  and turned down with this computer's sound. Murmel finds it by its MAC or IP address or by this
  computer's name in its name; a web player shows none of these and is moved there with *On this
  computer*.
  - *Turn down*: to a volume of its own while you dictate, if it plays louder.
  - *Cancel out*: Murmel joins a silent Sendspin player of its own into the room's group, so it
    gets the same sound at the same moment as the speaker, and the echo canceller subtracts it
    from the microphone. Joining takes about two seconds, on the first take while the room plays;
    Murmel leaves the group after ten minutes without dictating.
  - *Turn down + cancel* (recommended): both. In tests the canceller removed a talking podcast
    completely while the speaker was quiet, even at a high volume, but over a loud room it clipped
    the voice; turned down first, it never has to.
- **A pill while you dictate.** A small milk-glass pill above the panel in the middle of the
  screen: thin dark waves rise with your voice, after you let go one pulse runs across until the
  text is in, then it fades. It never takes the focus. *Settings → Indicator*: bottom, top or off.
- **The first words are kept.** The microphone stays open and the last 0.5 s before the key press
  is part of the recording, so a sleeping USB microphone no longer cuts off the start.
- **Light.** One process with two speech models, about 1.8 GB of memory.
- **A Krake app.** Started with `--krake` (as `murmel.service`), it shows no tray icon of its own;
  Krake's menu sends *show*, *paste-last*, *copy-last*, *history* and *room* through a local socket,
  and Krake's Keys window sets Murmel's keys ([Keys in Krake's Keys window](#keys-in-krakes-keys-window)).
- **An assistant key.** Up to three keys (*Settings → General → Assistant (Krake)*, none by
  default) talk to the assistant in Krake's conversation window instead of typing. See
  [The assistant key](#the-assistant-key).

## How it works

1. **Press** a hotkey: hold it, or tap it if it is set to *Toggle*.
2. **Speak.**
3. **Let go**, or tap again. The text is pasted where your cursor is, with a space after it.

Recording starts the moment the hotkey goes down (with 0.5 s from just before). Other sound is
turned down only once a held hotkey has been down alone for a moment (`duck_delay_ms`, 200 ms by
default, 0 = at once; *Settings → Sound → Wait before ducking*), so a shortcut with it, such as
Alt+Tab or Alt+Shift, never touches the sound; its take is thrown away. Keys set to *Toggle* turn
the sound down at once. The sound then glides down rather than jumping (`duck_fade_ms`, 300 ms)
and back up after the take (`duck_fade_up_ms`, 500 ms; *Settings → Sound → Ducking fade*,
0 = at once); a take that ends while it is still going down brings it back up from there. Both
apply to this computer's streams and to the room you are in alike; muting is not faded. These
values can also be changed by hand in `config.json` (an older `hold_delay_ms` is taken over);
they apply at the next press, no restart needed.

Esc throws a recording away; so does any other key or click while a held hotkey is down (a
shortcut such as Ctrl+C), and a hold shorter than the minimum under *Settings → Advanced* is
discarded. Optional single keys paste or copy the last dictation again
(*Settings → Advanced*), and the history window keeps past dictations with search and statistics.

Speech is recognised on this computer by NVIDIA's Parakeet through sherpa-onnx: *primeline* for
German, or *TDT 0.6B v3* for 25 European languages, which finds the language itself. Nothing
leaves the computer. "Wrong -> Right" lines under *Names and terms* fix words in every
transcript.

The timing of each dictation is in the log: `transcribed … (N pieces during the take)` and
`text out … after the take ended`.

## The assistant key

An assistant key works like a held hotkey, but its text goes to the assistant in
[Krake](https://github.com/Datenkrake)'s conversation window, never into the program you are in.
There is none by default; pick up to three in *Settings → General → Assistant (Krake)*, for
keyboards with different keys.

- **Hold** it and speak. As the key goes down, Krake opens its window (if it is closed) and shows
  that it listens, and recording starts, with the same duck delay, fades and *Sound* settings as
  a hotkey. A shortcut with it, another key or Esc throws the take away, and so does a hold
  shorter than the minimum under *Settings → Advanced*.
- **Let go**: the text goes into the assistant's message field, for you to check and send with
  Enter. With *Send right away* (`assistant_send`) it is sent at once.
- **A modifier** (SUPER, CTRL, ALT, SHIFT) as the assistant key opens Krake only once it has
  been held alone for the duck delay. Another key first (Super+E, Super+L, Super+arrows) makes it
  a shortcut: the take is thrown away and Krake hears nothing of it. The Keychron Mic key
  (Super+C) still goes to Krake with `"assistant_keys": ["super", "mic_key"]`.
- **A tap** of a modifier, let go alone within *A tap is shorter than* (`assistant_tap_ms`,
  300 ms, at most 500), opens Krake's search bar, as Alt+Space does, or closes it if it is in
  front. Until
  the tap is over nothing starts: no take, no ducking, no muting, nothing sent; held longer, the
  take starts and still has the first words (Murmel keeps the last half second before every
  take). With SUPER, Murmel keeps the desktop's own Super menu shut on X11 (an unused key, F24,
  while Super is down). Better still, take Super off the menu: on Cinnamon, the menu applet's
  *Keyboard shortcut to open and close the menu* left empty. `0`: no tap; the take starts at
  the press, and a press shorter than the duck delay is nothing (or the desktop's menu).
- **Skill keys, peek and who hears.** 1–9, the key left of 1 (^ on a German layout, ` on a US
  one) and Tab while the assistant key is held are Krake's (Super+1–9 kept for skills, Super+^
  peek, Super+Tab and Super+Shift+Tab step round Krake's addressee ring; Cinnamon hands them to
  Krake as custom shortcuts): the take goes on, and within the tap it starts at once and Krake
  hears it listens. Between `peek-start` and
  `peek-end` on the show socket (answered `ok`; at most 30 s), Esc, clicks and drags on Krake's
  overlay cancel nothing; letting go of the key still ends the take.
- **Who hears, in the pill.** Krake tells Murmel who will hear the take (its D-Bus signal
  `Addressee` on `/de/datenkrake/Krake`, `addressee.py`): the assistant, a workshop, the keeper
  or the Engineer tints the glass in its colour and shows its figure, round on the night and a
  little larger than the pill, at its left end. The assistant is a concierge with a raven on his
  shoulder, in plum; answering a bubble keeps the pill's usual look. Each Super+Tab slides
  the figure out and the next one in; while you step, the targets either side in the ring show
  faintly beside the pill, and they go a moment after you stop. A Krake that does not send it
  leaves the pill as it was.
- An assistant key always holds, even where hotkeys toggle. A key that dictates or learns stays
  with that and is left out here (also one that shares a key with it: ALT R next to ALT).
- Without Krake there is a notice and the take is thrown away. Text that Krake cannot take is put
  on the clipboard, with a notice.
- **Nudges.** While the key is held, Krake hears when you start and stop speaking, so it can show
  short prompts while you say nothing. With the local model, at every pause of 1.5 s Murmel also
  hands it all it has heard so far, decoded in the background (the final text and the recording
  are not changed by it). Ordinary dictation never tells Krake anything.

In `config.json`: `"assistant_keys": ["mic_key"]` (up to three), `"assistant_send": false` and
`"assistant_tap_ms": 300` (both apply at the next press after a hand edit). MIC KEY is the microphone key of Keychron
keyboards (K8 Pro), which the keyboard sends as Super+C.

Krake's side, on D-Bus (`de.datenkrake.Krake` at `/de/datenkrake/Krake`): `ToggleLauncher()`
for a tap (then, if the bar shows, `Raise("krake-launcher", true)` on Krake's panel applet,
`de.datenkrake.KrakeApplet`, which brings it to the front as for Alt+Space), `SetListening(b)` while the key is down, `SetSpeaking(b)` when speech starts or a silence begins (changes only),
`Preview(s text)` at a pause, and `InsertText(s text, b send)` for the text. `SetSpeaking` and
`Preview` are fire and forget (1 s), and nothing is said if Krake lacks them. A Krake without
`InsertText` gets sent text through the Agent's socket (`$XDG_RUNTIME_DIR/krake-agent.sock`,
session `assistant`) and the text to check on the clipboard.

**A key for the conversation window** is not Murmel's: a desktop shortcut calls Krake's
`ToggleConversation()` (the window opens, or closes if it is in front). On the Keychron K8 Pro the
light-bulb key at the top right (right of the Mic key) sends Ctrl+Q out of the box, which would
quit the program in front. Remap it to F18 in the [Keychron Launcher](https://launcher.keychron.com)
(WebHID: Chrome or Brave; *Keymap*, the light-bulb key, *F18*, on the layer you type on). X calls
F18 `XF86Launch9`, which nothing else binds. Cinnamon takes the key for itself (the program in
front never gets it) through a custom shortcut, `krake-conversation`, which Krake owns: Krake's
install sets it, and Krake's Keys window changes it. No `gsettings` by hand.

The Mic key's Super+C must not reach Cinnamon either (Super+C would do whatever the desktop binds
to it). That too is a custom shortcut Krake owns, `krake-mic-key`, set while the Mic key is one of
Murmel's keys. An older shortcut made by hand, *Murmel mic key (swallow Super+C)*, is removed by
Krake's install.

## Keys in Krake's Keys window

Under Krake, every global key is in one place: Krake's popup › *Keys…*, Murmel's pane › *Keys…*,
or *Settings → General → All keys, with Krake's and Cinnamon's: Krake › Keys…* (Krake's
`ShowKeys()` on D-Bus). It writes Murmel's key fields in `config.json` (`key`, `extra_keys`,
`assistant_keys`, `learn_keys`, `paste_last_key`, `copy_last_key`), checks Murmel's rules
(an assistant key never shares a key with a dictation key; learn keys are not dictation keys;
at most 5 / 3 / 3) and Cinnamon's clashes. Murmel keeps its own key fields in Settings and works
without Krake.

- **No restart.** After a change Krake sends `reload-keys`: Murmel reads the key fields again and
  rebuilds its listener (once a running take is over).
- **Nothing is put back.** When Murmel saves for anything else (a room, a setting), the key fields
  stay as `config.json` has them; Settings shows them so when it opens, and only a key changed
  in Settings is written from there.
- **Pressed, not picked.** `record-key`: Murmel acts on no key, waits for the next key or button
  it sees (the Mic key, the Copilot key, the mouse's thumb buttons and single modifiers, which X
  cannot tell apart, included) and answers its name, `cancel` for Esc, `unknown` for a key it
  cannot use, or `timeout` after 10 s. A modifier counts when let go alone; of two names for a key
  the narrower one (`ctrl_l` for the left Ctrl, not `ctrl`).
- **Still while Krake records.** `pause-keys` and `resume-keys` (resumed by itself after 15 s):
  Super or Alt pressed for one of Krake's shortcuts starts no take and no assistant key.
- **The names.** `key-names` answers the names this platform has, each with its label, as JSON
  (`[{"name": "mic_key", "label": "Mic key (Keychron)"}, …]`).

The commands go to Murmel's show socket (a Qt local socket: `/tmp/brepper-dictate-show-<user>`
on Linux), one per connection as `<command>\n`. These five answer one line on the same
connection and then Murmel closes it (`ok` for reload, pause and resume); Krake reads it on a
thread. *show*, *settings*, *history*, *paste-last*, *copy-last* and *room* answer nothing.

## Run from source

```bash
./install.sh            # system packages, then .venv with requirements.txt
python3 gui.py          # or: systemctl --user start murmel (under Krake)
```

Settings live in `~/.config/dictate/config.json`, the log in `~/.local/state/dictate/dictate.log`.
Rooms need a Music Assistant address and token (*Settings → Sound*) and, to cancel a room out,
the [Sendspin CLI](https://github.com/Sendspin-Protocol/sendspin) (`sendspin`) on the PATH.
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
