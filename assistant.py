"""The assistant key: talk to the assistant in Krake's conversation window
instead of typing into the focused program.

Krake (github.com/Datenkrake, apps/krake) offers on the session bus

  de.datenkrake.Krake  /de/datenkrake/Krake
    ToggleConversation() -> b   a tap of Super: open the conversation window,
                                or close it if it is in front
    SetListening(b on)          the assistant key is held: show that it listens
                                (opens the window if it is closed)
    InsertText(s text, b send)  the dictated text into the assistant's message
                                field, sent at once if send
    SetSpeaking(b on)           while the key is held: speech started, or silence
                                began (speaking.py), for Krake's nudges
    Preview(s text)             while the key is held, at a pause: all heard so far

and its Agent takes {"op": "send", "session": "assistant", "text": ...} on
its socket. Krake calls go one after another on a thread of their own
(Krake.post), so the hotkey never waits for D-Bus; what came of a call is
handed to a callback on that thread.
"""
import json
import os
import queue
import socket
import subprocess
import threading
from pathlib import Path

from core import log

BUS_NAME = "de.datenkrake.Krake"
OBJECT_PATH = "/de/datenkrake/Krake"
INTERFACE = "de.datenkrake.Krake"
AGENT_SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "krake-agent.sock"
ASSISTANT_SESSION = "assistant"
CALL_TIMEOUT_S = 3
NUDGE_TIMEOUT_S = 1     # SetSpeaking and Preview: fire and forget


class KrakeError(Exception):
    """A call to Krake failed."""


class NotRunning(KrakeError):
    """Krake is not on the session bus."""


class Missing(KrakeError):
    """This Krake does not have the method (an older Krake)."""


def variant(value) -> str:
    """value in GVariant text format, as gdbus reads its arguments."""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{text}'"


def call(method, *args, run=subprocess.run, timeout=CALL_TIMEOUT_S) -> str:
    """Call a method of Krake's; its answer as gdbus prints it, e.g. "(true,)".
    Raises NotRunning, Missing or KrakeError."""
    cmd = ["gdbus", "call", "--session", "--dest", BUS_NAME, "--object-path", OBJECT_PATH,
           "--method", f"{INTERFACE}.{method}", *(variant(a) for a in args)]
    try:
        done = run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise KrakeError("gdbus is not installed") from e
    except subprocess.TimeoutExpired as e:
        raise KrakeError(f"Krake did not answer {method}") from e
    if done.returncode == 0:
        return done.stdout.strip()
    err = (done.stderr or "").strip()
    if "ServiceUnknown" in err or "NameHasNoOwner" in err:
        raise NotRunning(err)
    if "UnknownMethod" in err:
        raise Missing(err)
    raise KrakeError(err or f"{method} failed")


def send_to_agent(text, path=None) -> bool:
    """Hand text to the assistant on the Agent's socket; whether it took it."""
    request = json.dumps({"op": "send", "session": ASSISTANT_SESSION, "text": text}).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect(str(path or AGENT_SOCKET))
            sock.sendall(request)
        return True
    except OSError:
        return False


class Krake:
    """Krake's conversation window, as the assistant key uses it."""

    def __init__(self, call=call, send=send_to_agent):
        self._call = call
        self._send = send
        self._jobs = queue.Queue()
        self._thread = None

    def post(self, job, done=None):
        """Run job(self) on the Krake thread, in order; then done(result,
        error) there, error being None or the KrakeError."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        self._jobs.put((job, done))

    def _run(self):
        while True:
            job, done = self._jobs.get()
            try:
                result, error = job(self), None
            except KrakeError as e:
                result, error = None, e
            except Exception as e:   # noqa: BLE001 - the thread must go on
                log.exception("assistant key: Krake call failed")
                result, error = None, KrakeError(str(e))
            if done is not None:
                try:
                    done(result, error)
                except Exception:    # noqa: BLE001
                    log.exception("assistant key: callback failed")

    # --- the calls (on the Krake thread) ---------------------------------------
    def listening(self, on):
        self._call("SetListening", bool(on))

    def toggle(self) -> bool:
        """Open the conversation window, or close it if it is in front;
        whether it is open now."""
        return "true" in self._call("ToggleConversation")

    def nudge(self, method, *args):
        """SetSpeaking or Preview: fire and forget. A Krake that is not there,
        does not know the method or does not answer at once is left alone."""
        try:
            self._call(method, *args, timeout=NUDGE_TIMEOUT_S)
        except KrakeError:
            pass

    def deliver(self, text, send) -> str:
        """The dictated text to the assistant: "sent" (sent at once), "field"
        (in the message field to check) or "clipboard" (this Krake cannot
        take it: copy it). Raises NotRunning when Krake is gone."""
        try:
            self._call("InsertText", text, bool(send))
            return "sent" if send else "field"
        except Missing:
            pass
        if send and self._send(text):
            return "sent"
        return "clipboard"
