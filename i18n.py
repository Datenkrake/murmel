"""UI language: English (the source strings) or German.

tr(text, **values) looks the English source string up in DE and fills in
{placeholders} afterwards, so numbers and paths never end up inside the
dictionary keys. A string without a translation is returned as it is, so a
missing entry shows English rather than breaking anything.

"auto" follows the system: the Windows UI language, or LANG on Linux.
"""
import locale
import os
import sys

LANGUAGES = [("auto", "System"), ("en", "English"), ("de", "Deutsch")]

_lang = "en"


def system_language():
    try:
        if sys.platform == "win32":
            import ctypes
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "de" if (lid & 0xFF) == 0x07 else "en"
        for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            v = os.environ.get(var)
            if v:
                return "de" if v.lower().startswith("de") else "en"
        loc = locale.getlocale()[0] or ""
        return "de" if loc.lower().startswith("de") else "en"
    except Exception:
        return "en"


def set_language(code):
    global _lang
    _lang = system_language() if code in (None, "", "auto") else code


def language():
    return _lang


def tr(text, **values):
    t = DE.get(text, text) if _lang == "de" else text
    return t.format(**values) if values else t


DE = {
    # --- Settings: transcription tab ---------------------------------------
    "Murmel — Settings": "Murmel — Einstellungen",
    "Language:": "Sprache:",
    "Provider:": "Anbieter:",
    "show": "zeigen",
    "Push-to-talk (hold key)": "Push-to-talk (Taste halten)",
    "Toggle (tap to start, tap to stop)": "Umschalten (tippen für Start, tippen für Stopp)",
    "Mode:": "Modus:",
    "Hotkey:": "Hotkey:",
    "Also with:": "Auch mit:",
    "Krake › Keys…": "Krake › Tasten…",
    "All keys, with Krake's and Cinnamon's:": "Alle Tasten, mit denen von Krake und Cinnamon:",
    "Opens Krake's Keys window: Murmel's keys with Krake's and\n"
    "Cinnamon's, clashes shown, a key set by pressing it.":
        "Öffnet Krakes Fenster Tasten: Murmels Tasten mit denen von Krake\n"
        "und Cinnamon, Überschneidungen sichtbar, eine Taste durch Drücken gesetzt.",
    "Another hotkey that works just like the first, for example the\nmicrophone key of a Keychron keyboard (MIC KEY).":
        "Eine weitere Taste, die genauso funktioniert wie die erste, zum Beispiel die\nMikrofontaste einer Keychron-Tastatur (MIC KEY).",
    "Model:": "Modell:",
    "Local model:": "Lokales Modell:",
    "sherpa-onnx CPU thread count. 4 = best latency/resource balance on\n"
    "this system; more brings little. Changing this rebuilds the recognizer.":
        "Anzahl der CPU-Threads für sherpa-onnx. 4 ist der beste Kompromiss aus\n"
        "Latenz und Auslastung; mehr bringt wenig. Eine Änderung baut den Erkenner neu auf.",
    "CPU threads:": "CPU-Threads:",
    "Recording starts immediately on press; release sends for transcription.\n"
    "If you release before this duration, the recording is discarded. 0 =\n"
    "always send. Recommended ~2.0s when bound to Ctrl/Alt/Shift so brief\n"
    "taps and shortcuts don't transcribe.":
        "Die Aufnahme startet beim Drücken; Loslassen schickt sie zur Erkennung.\n"
        "Lässt du vor dieser Dauer los, wird die Aufnahme verworfen. 0 = immer\n"
        "senden. Empfohlen ~2,0 s bei Strg/Alt/Umschalt als Hotkey, damit kurze\n"
        "Tastendrücke und Tastenkombinationen nichts auslösen.",
    "Min hold to send:": "Mindestens halten:",
    "A held hotkey records at once, but lowers other sound only after it has\n"
    "been down this long on its own. A shortcut with it (Alt+Tab) leaves the\n"
    "sound as it is and is thrown away. 0 = at once. Keys that toggle always\n"
    "lower the sound at once.":
        "Eine gehaltene Taste nimmt sofort auf, senkt anderen Ton aber erst, wenn sie\n"
        "so lange allein gedrückt ist. Eine Tastenkombination damit (Alt+Tab) lässt\n"
        "den Ton, wie er ist, und wird verworfen. 0 = sofort. Tasten auf „Umschalten“\n"
        "senken den Ton immer sofort.",
    "Wait before ducking:": "Warten vor dem Leiserstellen:",
    "Ducked sound glides down over the first time and back up after the\n"
    "take over the second, instead of jumping. 0 = at once. A take that\n"
    "ends while the sound is going down brings it back up from there.\n"
    "Muting is never faded.":
        "Leiser gestellter Ton gleitet in der ersten Zeit hinunter und nach der\n"
        "Aufnahme in der zweiten wieder hinauf, statt zu springen. 0 = sofort. Endet\n"
        "die Aufnahme, während er noch leiser wird, geht er von dort wieder hinauf.\n"
        "Stummschalten wird nie überblendet.",
    "Ducking fade:": "Überblenden beim Leiserstellen:",
    "down": "leiser",
    "up": "lauter",
    "Test API key": "API-Key testen",
    "Written text": "Schrifttext",
    "{label} API key:": "{label} API-Key:",
    "Runs entirely offline on your CPU. Models: parakeet-primeline (German) or NVIDIA "
    "Parakeet TDT 0.6B v3 (25 languages, it finds the language itself), each ~650 MB, "
    "CC-BY-4.0. Attribution: primeline · NVIDIA · "
    "<a href='https://github.com/k2-fsa/sherpa-onnx'>k2-fsa/sherpa-onnx</a>.":
        "Läuft komplett offline auf der CPU. Modelle: parakeet-primeline (Deutsch) oder NVIDIA "
        "Parakeet TDT 0.6B v3 (25 Sprachen, erkennt die Sprache selbst), je ~650 MB, "
        "CC-BY-4.0. Nennung: primeline · NVIDIA · "
        "<a href='https://github.com/k2-fsa/sherpa-onnx'>k2-fsa/sherpa-onnx</a>.",
    "OpenAI key: <a href='https://platform.openai.com/api-keys'>platform.openai.com/api-keys</a>.":
        "OpenAI-Key: <a href='https://platform.openai.com/api-keys'>platform.openai.com/api-keys</a>.",
    "Get a free Groq API key at <a href='https://console.groq.com'>console.groq.com</a>.":
        "Einen kostenlosen Groq-API-Key gibt es auf <a href='https://console.groq.com'>console.groq.com</a>.",
    "sherpa-onnx not installed — run: pip install sherpa-onnx huggingface_hub":
        "sherpa-onnx ist nicht installiert — ausführen: pip install sherpa-onnx huggingface_hub",
    "Download model (~640 MB)": "Modell herunterladen (~640 MB)",
    "Installed and ready.": "Installiert und bereit.",
    "Re-download model": "Modell erneut herunterladen",
    "Not installed.": "Nicht installiert.",
    "Downloading...": "Lade herunter...",
    "Starting download...": "Download startet...",
    "Installed.": "Installiert.",
    "Download failed: {err}": "Download fehlgeschlagen: {err}",
    "Retry download": "Download wiederholen",
    "Enter an API key first.": "Bitte zuerst einen API-Key eingeben.",
    "Testing...": "Teste...",
    "normal": "normal",
    # The first start (welcome.py)
    "Welcome to Murmel": "Willkommen bei Murmel",
    "Everything on this PC (offline, free)": "Alles auf diesem PC (offline, kostenlos)",
    "Downloads the speech recognition once (~640 MB). Nothing leaves this PC.": "Lädt einmal die Spracherkennung herunter (~640 MB). Nichts verlässt diesen PC.",
    "Set it up myself (cloud service)": "Selbst einrichten (Cloud-Dienst)",
    "All settings, step by step.": "Alle Einstellungen, Schritt für Schritt.",
    "This key starts a dictation, in any program.": "Diese Taste startet ein Diktat, in jedem Programm.",
    "Hold the key while speaking, let go: the text appears": "Taste beim Sprechen halten, loslassen: der Text erscheint",
    "Tap to start, tap again to stop": "Einmal tippen zum Starten, nochmal zum Beenden",
    "Your words appear here.": "Hier erscheinen deine Worte.",
    "Everything else, any time: Settings in the Murmel window or the tray menu.": "Alles Weitere jederzeit: Einstellungen im Murmel-Fenster oder im Tray-Menü.",
    "How should Murmel work?": "Wie soll Murmel arbeiten?",
    "Which key?": "Welche Taste?",
    "Try it": "Ausprobieren",
    "Click into the field, hold {key}, say a sentence and let go.": "Klick in das Feld, halte {key}, sag einen Satz und lass los.",
    "Click into the field, tap {key}, say a sentence and tap it again.": "Klick in das Feld, tippe {key}, sag einen Satz und tippe nochmal.",
    "The speech recognition is still loading; you can try it once it is there.": "Die Spracherkennung lädt noch; ausprobieren geht, sobald sie da ist.",
    "Ready.": "Bereit.",
    "Loading the speech recognition: {status}": "Spracherkennung wird geladen: {status}",
    "API key works.": "API-Key funktioniert.",
    "API key rejected.": "API-Key abgelehnt.",
    # provider / model labels from core.PROVIDERS
    "Local (Parakeet, CPU offline)": "Lokal (Parakeet, CPU offline)",
    "Parakeet v3 (25 languages: English, Polish, French … int8)": "Parakeet v3 (25 Sprachen: Englisch, Polnisch, Französisch … int8)",
    "whisper-large-v3-turbo (fastest)": "whisper-large-v3-turbo (am schnellsten)",
    "whisper-large-v3 (most accurate)": "whisper-large-v3 (am genauesten)",
    "gpt-4o-mini-transcribe (fast · cheap)": "gpt-4o-mini-transcribe (schnell · günstig)",
    "gpt-4o-transcribe (best quality)": "gpt-4o-transcribe (beste Qualität)",
    "whisper-1 (classic)": "whisper-1 (klassisch)",
    "parakeet-primeline (German, int8)": "parakeet-primeline (Deutsch, int8)",


    # --- Main window ----------------------------------------------------------
    "Settings": "Einstellungen",
    "Ready": "Bereit",
    "Last transcription:": "Letzte Erkennung:",
    "Show window": "Fenster anzeigen",
    "Quit": "Beenden",
    "Optional: {label}": "Optional: {label}",
    "Push-to-talk": "Push-to-talk",
    "Toggle": "Umschalten",
    "Min hold: {thr}s": "Mindestens halten: {thr}s",
    "Hold to talk, let go to insert.": "Halten und sprechen, loslassen fügt ein.",
    "Tap to start, tap again to insert.": "Tippen startet, nochmal tippen fügt ein.",
    "Offline": "Offline",
    "Hold": "Halten",
    "Privacy": "Privatsphäre",
    "Everything Murmel keeps stays on this computer. With the local model,\nyour voice and your words never leave it.":
        "Alles, was Murmel aufbewahrt, bleibt auf diesem Computer. Mit dem lokalen Modell\nverlassen ihn weder deine Stimme noch deine Worte.",
    "Dictation history": "Diktat-Verlauf",
    "The text of each dictation with its time, program and window title, for\nthe history window and its statistics. Off deletes it at once.":
        "Der Text jedes Diktats mit Zeit, Programm und Fenstertitel, für das\nVerlaufsfenster und seine Statistik. Aus löscht ihn sofort.",
    "Delete now": "Jetzt löschen",
    "Recordings of learned words": "Aufnahmen gelernter Wörter",
    "The take of each word you teach Murmel, to check it again later.\nLearning works without them.":
        "Die Aufnahme jedes Worts, das du Murmel beibringst, um es später erneut zu prüfen.\nLernen funktioniert auch ohne sie.",
    "Keep recordings:": "Aufnahmen behalten:",
    "Don't keep them": "Nicht behalten",
    "Never kept": "Nie aufbewahrt",
    "Your dictations as sound: a recording lives in memory only until its text\nis out. The log notes times and lengths, never what you said.":
        "Deine Diktate als Ton: eine Aufnahme lebt nur im Arbeitsspeicher, bis ihr Text\ndraußen ist. Das Log notiert Zeiten und Längen, nie, was du gesagt hast.",
    "Where": "Wo",
    "History: {history}\nRecordings of learned words: {words}\nSettings and Names and terms: {config}\nLog: {log}":
        "Verlauf: {history}\nAufnahmen gelernter Wörter: {words}\nEinstellungen und Namen und Begriffe: {config}\nLog: {log}",
    "Learn a word:": "Wort lernen:",
    "Dictate a word or a short phrase with this key: Murmel shows what it\nheard, you correct it if needed, and Enter teaches it to Murmel.":
        "Diktiere mit dieser Taste ein Wort oder eine kurze Wendung: Murmel zeigt, was es\ngehört hat, du korrigierst es bei Bedarf, und Enter bringt es Murmel bei.",
    "Murmel — Learn a word": "Murmel — Wort lernen",
    "Learn a word": "Wort lernen",
    "Fix the wrong word: double-click it, then pick a suggestion or type the right one.":
        "Korrigiere das falsche Wort: Doppelklick darauf, dann einen Vorschlag wählen oder das richtige tippen.",
    "Nothing dictated yet: type the word.": "Noch nichts diktiert: tippe das Wort ein.",
    "Enter confirms, Esc cancels": "Enter bestätigt, Esc bricht ab",
    "Change the wrong word first, or select a word to learn it as it is.":
        "Ändere zuerst das falsche Wort, oder markiere ein Wort, um es so zu lernen.",
    "Learning “{right}” instead of “{heard}”.": "Lerne „{right}“ statt „{heard}“.",
    "Learning “{right}”.": "Lerne „{right}“.",
    "Put “{word}” in place of “{heard}” (Ctrl+{k})": "„{word}“ statt „{heard}“ einsetzen (Strg+{k})",
    "To test it, say a sentence with it using {key}, as often as you like. Enter learns it, Esc cancels.":
        "Zum Testen sag mit {key} einen Satz damit, so oft du willst. Enter lernt es, Esc bricht ab.",
    "the learn key": "der Lerntaste",
    "{right} of {n} heard right": "{right} von {n} richtig gehört",
    "{k} of {n} when preferred": "{k} von {n} mit Vorzug",
    "1 spelling fixed by a rule": "1 Schreibweise per Regel korrigiert",
    "{k} spellings fixed by rules": "{k} Schreibweisen per Regel korrigiert",
    "(nothing)": "(nichts)",
    "Ticked: “{heard}” is turned into “{right}” in every dictation.": "Angehakt: „{heard}“ wird in jedem Diktat zu „{right}“.",
    "checking …": "prüfe …",
    "Words and names Murmel should spell right. A misheard spelling is turned into the word in every dictation.":
        "Wörter und Namen, die Murmel richtig schreiben soll. Eine falsch gehörte Schreibweise wird in jedem Diktat zum Wort.",
    "Add a word or phrase, then Enter": "Wort oder Wendung hinzufügen, dann Enter",
    "Edit as text": "Als Text bearbeiten",
    "Show as list": "Als Liste zeigen",
    "No words yet. Teach one with the Learn a word key (Advanced), or add it below.":
        "Noch keine Wörter. Bring eines mit der Taste Wort lernen bei (Erweitert) oder füge es unten hinzu.",
    "preferred": "bevorzugt",
    "Recognition prefers this word a little: its takes came out right more often that way.":
        "Die Erkennung bevorzugt dieses Wort etwas: seine Aufnahmen kamen so öfter richtig heraus.",
    "+ spelling": "+ Schreibweise",
    "Add a way Murmel mishears it; that spelling then becomes “{word}”.":
        "Eine Schreibweise, wie Murmel es falsch hört; sie wird dann zu „{word}“.",
    "Forget “{word}” and its spellings": "„{word}“ und seine Schreibweisen vergessen",
    "heard as:": "gehört als:",
    "Remove this spelling: “{s}” is no longer turned into “{word}”.":
        "Diese Schreibweise entfernen: „{s}“ wird nicht mehr zu „{word}“.",
    "Add a spelling": "Schreibweise hinzufügen",
    "How Murmel mishears “{word}”:": "Wie Murmel „{word}“ falsch hört:",
    "right when preferred": "richtig mit Vorzug",
    "only the rule fixes it": "nur die Regel hilft",
    "At the bottom": "Unten",
    "At the top": "Oben",
    "Off": "Aus",
    "Indicator:": "Anzeige:",
    "Other sound:": "Anderer Ton:",
    "Turn it down": "Leiser stellen",
    "Mute it": "Stummschalten",
    "Leave it": "Nicht ändern",
    "Sound": "Ton",
    "While you dictate": "Während du diktierst",
    "For everything that is turned down: this computer and the room you are in.":
        "Für alles, was leiser gestellt wird: diesen Computer und den Raum, in dem du bist.",
    "This computer": "Dieser Computer",
    "Music, videos and calls that play here, Music Assistant players on this computer included.":
        "Musik, Videos und Anrufe, die hier spielen, auch Music-Assistant-Player auf diesem Computer.",
    "Turn down to:": "Leiser stellen auf:",
    "The share of its own volume each program keeps while you dictate.":
        "Der Anteil seiner eigenen Lautstärke, den jedes Programm behält, während du diktierst.",
    "Music Assistant players on this computer:": "Music-Assistant-Player auf diesem Computer:",
    "Rooms (Music Assistant)": "Räume (Music Assistant)",
    "Speakers elsewhere in the room are heard by the microphone too. Murmel acts only on\n"
    "the room you are in, and only while it plays. Pick it here or in Krake's Murmel menu.":
        "Lautsprecher anderswo im Raum hört das Mikrofon auch. Murmel kümmert sich nur um den Raum,\n"
        "in dem du bist, und nur, solange er spielt. Wähle ihn hier oder in Krakes Murmel-Menü.",
    "The Music Assistant server whose speakers are your rooms.":
        "Der Music-Assistant-Server, dessen Lautsprecher deine Räume sind.",
    "On this computer": "Auf diesem Computer",
    "It plays on this computer (a web player in the browser, for one):\n"
    "its sound is turned down with this computer's, not as a room.":
        "Er spielt auf diesem Computer (etwa ein Web-Player im Browser):\n"
        "sein Ton wird mit dem dieses Computers leiser gestellt, nicht als Raum.",
    "A room": "Ein Raum",
    "It plays elsewhere: list it under Rooms.": "Er spielt anderswo: unter Räume aufführen.",
    "Close the window. Murmel keeps listening for its key.": "Fenster schließen. Murmel hört weiter auf seine Taste.",
    "You are in:": "Du bist in:",
    "Asking Music Assistant for its speakers…": "Frage Music Assistant nach seinen Lautsprechern …",
    "Set up Music Assistant above and save; its speakers show here.":
        "Richte Music Assistant oben ein und speichere; seine Lautsprecher erscheinen dann hier.",
    "Music Assistant can't be reached: {err}": "Music Assistant ist nicht erreichbar: {err}",
    "Music Assistant has no speakers.": "Music Assistant hat keine Lautsprecher.",
    "Nothing": "Nichts",
    "Turn down": "Leiser stellen",
    "Cancel out": "Herausrechnen",
    "Turn down + cancel": "Leiser + herausrechnen",
    "to": "auf",
    "Turn down: while you dictate, to the volume beside it, if it plays louder.\n"
    "Cancel out: its sound is taken out of the microphone; the volume stays.\n"
    "Turn down + cancel: both. Recommended: the canceller removes a quiet room\n"
    "well, but over a loud one it can clip your voice. Turned down first, it never has to.":
        "Leiser stellen: während du diktierst auf die Lautstärke daneben, wenn er lauter spielt.\n"
        "Herausrechnen: sein Ton wird aus dem Mikrofon herausgerechnet; die Lautstärke bleibt.\n"
        "Leiser + herausrechnen: beides. Empfohlen: Ein leiser Raum wird gut herausgerechnet,\n"
        "über einem lauten kann die Stimme beschnitten werden. Erst leiser gestellt, passiert das nicht.",
    "Music Assistant volume (0–100). A room that plays quieter is left as it is.":
        "Lautstärke in Music Assistant (0–100). Ein Raum, der leiser spielt, bleibt, wie er ist.",
    "Address:": "Adresse:",
    "Token:": "Token:",
    "A long-lived token: in Music Assistant, Settings → your profile.":
        "Ein langlebiges Token: in Music Assistant unter Einstellungen → dein Profil.",
    "Mute other apps' microphones while recording:": "Mikrofone anderer Programme stummschalten, während Murmel aufnimmt:",
    "While dictating and for the assistant": "Beim Diktieren und für den Assistenten",
    "Only while dictating": "Nur beim Diktieren",
    "Only for the assistant": "Nur für den Assistenten",
    "While Murmel records, other programs' microphones are muted, so the\n"
    "people in a web meeting (Brave, Zoom, Teams, Discord ...) don't hear\n"
    "you dictate or talk to the assistant. Each gets its sound back when\n"
    "you let go; one you had muted yourself stays muted.":
        "Während Murmel aufnimmt, sind die Mikrofone anderer Programme stumm, damit\n"
        "die Leute in einer Videokonferenz (Brave, Zoom, Teams, Discord …) nicht hören,\n"
        "wie du diktierst oder mit dem Assistenten sprichst. Jedes bekommt seinen Ton\n"
        "zurück, wenn du loslässt; eines, das du selbst stummgeschaltet hast, bleibt stumm.",
    "Never": "Nie",
    "Take the computer's own sound out of the microphone": "Den eigenen Ton des Computers aus dem Mikrofon herausrechnen",
    "Echo cancellation, for laptop speakers and the built-in microphone.\n"
    "Speakerphones and headsets do this themselves. While loud sound plays\n"
    "it can cut into your voice too: if words go missing, turn it off.":
        "Echounterdrückung, für Laptop-Lautsprecher und das eingebaute Mikrofon.\n"
        "Freisprecher und Headsets machen das selbst. Bei lautem Ton kann sie\n"
        "auch deine Stimme beschneiden: Fehlen Wörter, schalte sie aus.",
    "Music, videos and calls while you dictate. Each gets its\n"
    "volume back when you let go; one you change meanwhile keeps yours.":
        "Musik, Videos und Anrufe, während du diktierst. Beim Loslassen\n"
        "bekommt jeder seine Lautstärke zurück; was du inzwischen änderst, bleibt.",
    "A small pill in the middle of the screen while you dictate:\nits bars follow your voice, then a light runs until the text is in.":
        "Eine kleine Pille in der Bildschirmmitte, während du diktierst:\nihre Balken folgen deiner Stimme, danach läuft ein Licht, bis der Text drin ist.",
    "Hold: speak while the key is down, let go to insert.\nToggle: tap to start, tap again to insert.":
        "Halten: sprechen, solange die Taste gedrückt ist, loslassen fügt ein.\nUmschalten: tippen startet, nochmal tippen fügt ein.",
    "Another hotkey, for example the microphone key of a\nKeychron keyboard (MIC KEY).":
        "Ein weiterer Hotkey, zum Beispiel die Mikrofontaste einer\nKeychron-Tastatur (MIC KEY).",
    "Cancelled (combo)": "Abgebrochen (Tastenkombination)",
    "Discarded (held {dur}s)": "Verworfen ({dur}s gehalten)",
    "Free software under the GNU AGPL 3.0, without any warranty.": "Freie Software unter der GNU AGPL 3.0, ohne jede Gewährleistung.",
    "Source code": "Quellcode",
    "License": "Lizenz",
    "Additional terms": "Zusatzbedingungen",
    "Third-party licenses": "Lizenzen anderer",
    "Recording...": "Aufnahme...",
    "No API key — open Settings": "Kein API-Key — Einstellungen öffnen",
    "Microphone: {err}": "Mikrofon: {err}",
    "Transcribing...": "Erkenne...",
    "No audio captured — check the microphone": "Kein Audio aufgenommen — Mikrofon prüfen",
    "Error: {msg}": "Fehler: {msg}",
    "Murmel keeps running in the background and still reacts to its key. "
    "Its icon in the notification area brings the window back; Quit is in the "
    "icon's menu.":
        "Murmel läuft im Hintergrund weiter und reagiert weiter auf die Taste. "
        "Über das Symbol im Infobereich holst du das Fenster zurück; Beenden steht im Menü "
        "des Symbols.",
    "Murmel is already running": "Murmel läuft bereits",
    "Murmel is already running.": "Murmel läuft bereits.",
    "Murmel is switched off. Turn it on in Krake's Murmel menu.": "Murmel ist ausgeschaltet. Einschalten im Murmel-Menü von Krake.",

    # --- core / local_stt messages ------------------------------------------
    "Typing failed ({tool} exit {code})": "Tippen fehlgeschlagen ({tool} Exit {code})",
    "Downloading model (~640 MB, one-time) ...": "Lade Modell herunter (~640 MB, einmalig) ...",
    "Model downloaded.": "Modell heruntergeladen.",

    # --- Insert text by paste or key presses (#14) --------------------------
    "Insert text by:": "Text einfügen per:",
    "Paste": "Einfügen",
    "Space after": "Leerzeichen danach",
    "Adds a space after each dictation, so the next one does not\nstart right after the full stop.":
        "Fügt nach jedem Diktat ein Leerzeichen ein, damit das nächste\nnicht direkt am Punkt klebt.",
    "Type keys": "Tasten tippen",
    "Paste: one key press for the whole text, your clipboard comes back after.\n"
    "Type keys: one key press per character; leaves the clipboard alone.":
        "Einfügen: ein Tastendruck für den ganzen Text, deine Zwischenablage kommt danach zurück.\n"
        "Tasten tippen: ein Tastendruck pro Zeichen; lässt die Zwischenablage in Ruhe.",
    "Puts the text on the clipboard, presses the paste shortcut of the focused\n"
    "window (Ctrl+Shift+V in terminals) and restores your clipboard afterwards.\n"
    "One key press for the whole text, so long dictations arrive at once.\n"
    "Works on Windows and X11; on Wayland the text is typed instead.":
        "Legt den Text in die Zwischenablage, drückt im Zielfenster die Einfügen-\n"
        "Tastenkombination (Strg+Umschalt+V in Terminals) und stellt die Zwischenablage\n"
        "danach wieder her. Ein Tastendruck für den ganzen Text, lange Diktate kommen\n"
        "auf einmal an. Geht unter Windows und X11; unter Wayland wird getippt.",
    "Sends the text as key presses, one per character. Leaves the clipboard\n"
    "alone, but long text can take seconds to arrive in some terminals.":
        "Schickt den Text als Tastendrücke, einen je Zeichen. Lässt die Zwischenablage\n"
        "in Ruhe, aber langer Text braucht in manchen Terminals Sekunden.",
    "Pasting failed ({err})": "Einfügen fehlgeschlagen ({err})",
    "Pasting is not possible here ({err}); typing the text instead":
        "Einfügen geht hier nicht ({err}); der Text wird stattdessen getippt",
    "Typing failed: neither xdotool nor ydotool is installed":
        "Tippen fehlgeschlagen: weder xdotool noch ydotool ist installiert",

    # --- Vocabulary ----------------------------------------------------------
    "A term is sent to Groq and OpenAI as the Whisper prompt (the local model\n"
    "has none) and given to the written-text model as its word list.\n"
    "\"Wrong -> Right\" is replaced in every transcript, whole words, any case,\n"
    "also offline. \"#\" starts a comment.":
        "Ein Begriff geht an Groq und OpenAI als Whisper-Prompt (das lokale Modell\n"
        "hat keinen) und an das Schrifttext-Modell als Wortliste.\n"
        "\"Falsch -> Richtig\" wird in jeder Erkennung ersetzt, ganze Wörter, Groß-/\n"
        "Kleinschreibung egal, auch offline. \"#\" beginnt einen Kommentar.",

    # --- Failed recordings, download progress --------------------------------
    " — recording kept in {dir}": " — Aufnahme behalten in {dir}",
    "Model": "Modell",
    "{n} s": "{n} s",
    "{m} min {s} s": "{m} min {s} s",
    "{h} h {m} min": "{h} h {m} min",
    "{done} MB downloaded": "{done} MB heruntergeladen",
    "calculating time left ...": "Restzeit wird berechnet ...",
    "about {t} left": "noch etwa {t}",

    # --- Esc, last dictation, history, statistics ------------------------------
    "Cancelled (Esc)": "Abgebrochen (Esc)",
    "None": "Keine",
    "Paste last dictation:": "Letztes Diktat einfügen:",
    "Copy last dictation:": "Letztes Diktat kopieren:",
    "Paste last dictation": "Letztes Diktat einfügen",
    "Copy last dictation": "Letztes Diktat kopieren",
    "Inserts the last dictation again where the cursor is.\n"
    "The program you type into receives this key as well.":
        "Fügt das letzte Diktat noch einmal an der Schreibmarke ein.\n"
        "Das Programm, in das du schreibst, bekommt die Taste ebenfalls.",
    "Copies the last dictation to the clipboard.\n"
    "The program you type into receives this key as well.":
        "Kopiert das letzte Diktat in die Zwischenablage.\n"
        "Das Programm, in das du schreibst, bekommt die Taste ebenfalls.",
    "Keep history:": "Verlauf behalten:",
    "Off — store nothing (deletes the history)": "Aus — nichts speichern (löscht den Verlauf)",
    "Keep everything": "Alles behalten",
    "{n} days": "{n} Tage",
    "1 day": "1 Tag",
    "Every dictation is kept on this computer: time, program, the text as spoken\n"
    "and as written, for search, copying and statistics. Nothing leaves the machine.":
        "Jedes Diktat bleibt auf diesem Computer: Zeit, Programm, der Text wie gesprochen\n"
        "und wie geschrieben, zum Suchen, Kopieren und für die Statistik. Nichts verlässt den Rechner.",
    "History": "Verlauf",
    "History and statistics": "Verlauf und Statistik",
    "Nothing dictated yet": "Noch nichts diktiert",
    "Murmel — History": "Murmel — Verlauf",
    "The history is switched off in Settings; nothing is stored.":
        "Der Verlauf ist in den Einstellungen ausgeschaltet; es wird nichts gespeichert.",
    "Search in text, as spoken, program ...": "Suche in Text, Gesprochenem, Programm ...",
    "Time": "Zeit",
    "Program": "Programm",
    "Words": "Wörter",
    "Text": "Text",
    "As spoken": "Wie gesprochen",
    "Copy written text": "Geschriebenen Text kopieren",
    "Copy as spoken": "Gesprochenes kopieren",
    "The transcript before the written-text model changed it.":
        "Die Abschrift, bevor das Schriftsprache-Modell sie geändert hat.",
    "Insert again": "Erneut einfügen",
    "Hides this window and inserts the written text where the cursor was.":
        "Blendet dieses Fenster aus und fügt den geschriebenen Text dort ein, wo die Schreibmarke war.",
    "Delete history": "Verlauf löschen",
    "Delete the whole history on this computer?": "Den ganzen Verlauf auf diesem Computer löschen?",
    "Statistics": "Statistik",
    "Words in total:": "Wörter insgesamt:",
    "Words today:": "Wörter heute:",
    "Words this week:": "Wörter diese Woche:",
    "Words per minute:": "Wörter pro Minute:",
    "Days in a row:": "Tage in Folge:",
    "Longest run of days:": "Längste Serie:",
    "Dictations:": "Diktate:",
    "Top programs:": "Meistgenutzte Programme:",
    "Could not read the history: {err}": "Verlauf nicht lesbar: {err}",
    "No dictations yet.": "Noch keine Diktate.",
    "{secs} s audio": "{secs} s Audio",
    "{n} words": "{n} Wörter",
    "mode {name}": "Modus {name}",
    "(unknown)": "(unbekannt)",
    "Counted from the history on this computer, so from the last {n} days.":
        "Gezählt aus dem Verlauf auf diesem Computer, also aus den letzten {n} Tagen.",
    "Counted from the history on this computer.": "Gezählt aus dem Verlauf auf diesem Computer.",
    "The history is switched off, so there is nothing to count.":
        "Der Verlauf ist ausgeschaltet, daher gibt es nichts zu zählen.",
    # --- History: where a dictation came from (C2) ---------------------------
    "Minutes spoken:": "Minuten gesprochen:",
    "Active days:": "Aktive Tage:",
    "Time saved:": "Gesparte Zeit:",
    "about {n} min (typing at {wpm} words a minute)": "etwa {n} min (gegen Tippen mit {wpm} Wörtern pro Minute)",
    # --- What this PC sees of other devices (C2, C3) --------------------------
    "Copy": "Kopieren",
    "Copied": "Kopiert",

    # --- Settings: five pages ------------------------------------------------
    "Save": "Speichern",
    "Cancel": "Abbrechen",
    "General": "Allgemein",
    "Advanced": "Erweitert",
    "Dictation": "Diktieren",
    "Speech recognition": "Spracherkennung",
    "Jane Doe\nParakeet\nPost Gres -> PostgreSQL": "Erika Mustermann\nParakeet\nPost Gres -> PostgreSQL",
    "Names and terms": "Namen und Begriffe",
    "One per line (optional). Fixes words the recognizer spells by sound. "
    "\"Wrong -> Right\" replaces a word in every transcript.":
        "Einer pro Zeile (optional). Korrigiert Wörter, die die Erkennung nach Gehör schreibt. "
        "\"Falsch -> Richtig\" ersetzt ein Wort in jeder Erkennung.",
    "Nothing to set for this provider.": "Für diesen Anbieter gibt es hier nichts einzustellen.",
    "Settings most people never need to change.": "Einstellungen, die die meisten nie ändern müssen.",


    # --- Guided set-up on first start ----------------------------------------
    "Later": "Später",
    "Back": "Zurück",
    "Next": "Weiter",
    "Finish": "Fertig",
    "Step {n} of {total}": "Schritt {n} von {total}",


    # The assistant key (assistant.py)
    "Assistant": "Assistent",
    "Assistant (Krake)": "Assistent (Krake)",
    "Assistant key:": "Assistent-Taste:",
    "Hold an assistant key and speak: the text goes into the message field of Krake's "
    "conversation window instead of the program you are in.":
        "Assistent-Taste halten und sprechen: Der Text kommt in das Nachrichtenfeld von Krakes "
        "Gesprächsfenster statt in das Programm, in dem du bist.",
    "For example the microphone key of a Keychron keyboard (MIC KEY),\n"
    "and another key for keyboards without one. A key that already\n"
    "dictates or learns stays with that.":
        "Zum Beispiel die Mikrofontaste einer Keychron-Tastatur (MIC KEY)\n"
        "und eine andere Taste für Tastaturen ohne sie. Eine Taste, die schon\n"
        "diktiert oder lernt, bleibt dabei.",
    "Send right away": "Gleich senden",
    "A tap is shorter than:": "Ein Tippen ist kürzer als:",
    "SUPER (or CTRL, ALT, SHIFT) as the assistant key, let go alone sooner:\n"
    "Krake's search bar opens, or closes. Nothing is recorded.\n"
    "0 = no tap.":
        "SUPER (oder STRG, ALT, SHIFT) als Assistent-Taste, allein früher losgelassen:\n"
        "Krakes Suchleiste geht auf oder zu. Nichts wird aufgenommen.\n"
        "0 = kein Tippen.",
    "Off: the text waits in the message field, so you can check it\n"
    "and send it with Enter. On: it goes to the assistant at once.":
        "Aus: Der Text wartet im Nachrichtenfeld, damit du ihn prüfen\n"
        "und mit Enter senden kannst. An: Er geht sofort an den Assistenten.",
    "Krake is not running: the assistant key needs it.":
        "Krake läuft nicht: Die Assistent-Taste braucht es.",
    "This Krake does not know the assistant key yet: update Krake.":
        "Dieses Krake kennt die Assistent-Taste noch nicht: Krake aktualisieren.",
    "Krake did not answer: {err}": "Krake hat nicht geantwortet: {err}",
    "This Krake cannot take dictated text yet.": "Dieses Krake kann noch keinen diktierten Text annehmen.",
    "The text is on the clipboard.": "Der Text ist in der Zwischenablage.",
}
