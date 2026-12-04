"""Echo cancellation: the computer's own sound taken out of the microphone.

When it is on, Murmel runs PipeWire's echo canceller (WebRTC) as its own child
process. The canceller listens to what the speakers play (the monitor of the
default output: nothing about your sound changes), subtracts its echo from
the microphone, and offers the result as one more source, SOURCE, which
Murmel records from. Off, or when Murmel ends (even by a crash: the child dies
with it), the source is gone and nothing else is touched.

It helps most with laptop speakers and the built-in microphone. Speakerphones
and headsets cancel echo themselves. While loud sound plays, the canceller
can also cut into your own voice: then turn it off and let duck.py lower the
sound instead.
"""
import os
import subprocess
from pathlib import Path

import core

SOURCE = "murmel_clean_mic"
CONF = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-echo-cancel.conf"
# Noise suppression and gain control are for calls; for recognition they cost
# more than they bring. The plain filter kept the most of a voice talking over
# the computer in a test with laptop speakers.
CONFIG = """context.modules = [
  { name = libpipewire-module-rt flags = [ ifexists nofail ] }
  { name = libpipewire-module-protocol-native }
  { name = libpipewire-module-client-node }
  { name = libpipewire-module-adapter }
  { name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      monitor.mode = true
      aec.args = { webrtc.gain_control = false webrtc.noise_suppression = false
                   webrtc.extended_filter = false webrtc.delay_agnostic = false
                   webrtc.high_pass_filter = true }
      capture.props = { node.name = murmel.echo-cancel.capture }
      sink.props = { node.name = murmel.echo-cancel.reference }
      source.props = { node.name = @SOURCE@ node.description = "Murmel: microphone without the computer's sound" }
    }
  }
]
""".replace("@SOURCE@", SOURCE)

_proc = None


def running() -> bool:
    return _proc is not None and _proc.poll() is None


def start() -> bool:
    """Start the canceller (from the main thread: the child ends with the
    thread that started it). True if it runs; ready() says when SOURCE is there."""
    global _proc
    if running():
        return True
    CONF.write_text(CONFIG)
    env = {k: v for k, v in os.environ.items() if k != "PIPEWIRE_NODE"}   # not our own source
    try:
        # setpriv: the canceller ends when Murmel ends, even by a crash.
        _proc = subprocess.Popen(["setpriv", "--pdeathsig", "TERM", "pipewire", "-c", str(CONF)], env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        core.log.exception("could not start the echo canceller")
        _proc = None
        return False
    core.log.info("echo canceller started (pid %d)", _proc.pid)
    return True


def ready() -> bool:
    """Whether the clean source is there to record from."""
    if not running():
        return False
    try:
        out = subprocess.run(["pactl", "list", "short", "sources"], check=False,
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line.split("\t")[1:2] == [SOURCE] for line in out.splitlines())


def stop():
    global _proc
    proc, _proc = _proc, None
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
    core.log.info("echo canceller stopped")
