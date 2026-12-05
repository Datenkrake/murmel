"""Echo cancellation: other sound taken out of the microphone.

Murmel runs PipeWire's echo canceller (WebRTC) as its own child process. The
canceller is given a copy of the sound to take out, REFERENCE, subtracts its
echo from the microphone, and offers the result as one more source, SOURCE,
which Murmel records from. The copy can hold:

- this computer's own sound (pc=True): a loopback from the default output's
  monitor. Your sound is not rerouted; nothing about it changes.
- a speaker elsewhere in the room: room.py plays the same Music Assistant
  stream into REFERENCE, in sync through Sendspin.

The canceller's own output goes to a silent sink: the copy is never heard.
Off, or when Murmel ends (even by a crash: the child dies with it), all of it
is gone and nothing else is touched.

While loud sound plays, the canceller can also cut into your own voice: then
turn it off and let duck.py lower the sound instead.
"""
import os
import subprocess
from pathlib import Path

import core

SOURCE = "murmel_clean_mic"
REFERENCE = "murmel_reference"
CONF = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-echo-cancel.conf"
# Noise suppression and gain control are for calls; for recognition they cost
# more than they bring. The extended filter and the delay estimate let it find
# a speaker across the room, about 100 ms behind its copy.
_BASE = """context.spa-libs = {
  audio.convert.* = audioconvert/libspa-audioconvert
  support.*       = support/libspa-support
}
context.objects = [
  { factory = adapter
    args = { factory.name = support.null-audio-sink node.name = murmel.silent
             node.description = "Murmel (internal, silent)" media.class = Audio/Sink
             audio.position = [ FL FR ] priority.session = 0 priority.driver = 0 } }
]
context.modules = [
  { name = libpipewire-module-rt flags = [ ifexists nofail ] }
  { name = libpipewire-module-protocol-native }
  { name = libpipewire-module-client-node }
  { name = libpipewire-module-adapter }
  { name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      aec.args = { webrtc.gain_control = false webrtc.noise_suppression = false
                   webrtc.extended_filter = true webrtc.delay_agnostic = true
                   webrtc.high_pass_filter = true }
      capture.props = { node.name = murmel.echo-cancel.capture }
      source.props = { node.name = @SOURCE@ priority.session = 0
                       node.description = "Murmel: microphone without other sound" }
      sink.props = { node.name = @REFERENCE@ priority.session = 0
                     node.description = "Murmel (internal): sound to take out of the microphone" }
      playback.props = { node.name = murmel.echo-cancel.playback target.object = murmel.silent
                         node.dont-reconnect = true }
    }
  }
@PC@]
"""
_PC = """  { name = libpipewire-module-loopback
    args = {
      capture.props = { node.name = murmel.pc-copy stream.capture.sink = true node.passive = true }
      playback.props = { node.name = murmel.pc-copy.out target.object = @REFERENCE@ node.dont-reconnect = true }
    }
  }
"""

_proc = None
_pc = None              # whether the running canceller takes this computer's sound


def config(pc: bool) -> str:
    return (_BASE.replace("@PC@", _PC if pc else "")
            .replace("@SOURCE@", SOURCE).replace("@REFERENCE@", REFERENCE))


def running() -> bool:
    return _proc is not None and _proc.poll() is None


def start(pc: bool = True) -> bool:
    """Start the canceller (from the main thread: the child ends with the
    thread that started it), or restart it when pc changes. True if it runs;
    ready() says when SOURCE is there."""
    global _proc, _pc
    if running():
        if _pc == pc:
            return True
        stop()
    CONF.write_text(config(pc))
    env = {k: v for k, v in os.environ.items() if k != "PIPEWIRE_NODE"}   # not our own source
    try:
        # setpriv: the canceller ends when Murmel ends, even by a crash.
        _proc = subprocess.Popen(["setpriv", "--pdeathsig", "KILL", "pipewire", "-c", str(CONF)], env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        core.log.exception("could not start the echo canceller")
        _proc = None
        return False
    _pc = pc
    core.log.info("echo canceller started (pid %d, this computer's sound: %s)", _proc.pid, pc)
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
    global _proc, _pc
    proc, _proc, _pc = _proc, None, None
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
    core.log.info("echo canceller stopped")
