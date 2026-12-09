"""Who hears the assistant key, as Krake says (Krake's ADR 0058).

While the assistant key is held, Super+Tab and Super+Shift+Tab step round
Krake's addressee ring: the assistant, the workshop windows open, the
keeper, the Engineer. Krake tells Murmel each change with the signal

  de.datenkrake.Krake.Addressee(s json)   on /de/datenkrake/Krake

beside SetListening: {"name", "figure", "colour", "assistant", "bubble",
"step" (0 as the key goes down, +1 / -1 on a step), "index", "ring":
[{"name", "figure", "colour", "assistant"}], "figures": {figure: svg}}.
The pill (overlay.py) wears the target's colour and figure, animates each
step and shows the ring while Tab is in use, with the target's name (Krake
build 42: names come whole, the pill shortens them); the assistant too, in plum
(Krake build 23), unless an older Krake gives him no colour. A Krake that never sends it leaves the pill as it was.

Listener subscribes on the session bus (QtDBus) and hands each payload,
parsed and checked, to its callback on Qt's thread.
"""
import json
import re

from PyQt6.QtCore import QObject, pyqtSlot

from core import log

KRAKE = ("de.datenkrake.Krake", "/de/datenkrake/Krake", "de.datenkrake.Krake")
SIGNAL = "Addressee"
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_SVG = 200_000        # a piece's SVG is a few kB; more is not one of Krake's


def _look(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    colour = raw.get("colour") if isinstance(raw.get("colour"), str) and HEX.match(raw.get("colour")) else ""
    return {"name": str(raw.get("name") or "")[:80], "figure": str(raw.get("figure") or "")[:60],
            "colour": colour, "assistant": raw.get("assistant") is True}


def parse(text):
    """Krake's payload as the pill takes it, or None when it is not one."""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    ring = [_look(r) for r in raw.get("ring") or [] if isinstance(r, dict)][:32]
    figures = raw.get("figures") if isinstance(raw.get("figures"), dict) else {}
    step = raw.get("step") if raw.get("step") in (-1, 0, 1) else 0
    index = raw.get("index") if isinstance(raw.get("index"), int) and 0 <= raw.get("index") < max(len(ring), 1) else 0
    return {**_look(raw), "bubble": raw.get("bubble") is True, "step": step, "index": index, "ring": ring,
            "figures": {str(k)[:60]: v for k, v in figures.items() if isinstance(v, str) and len(v) <= MAX_SVG}}


class Listener(QObject):
    """Krake's Addressee signal, to on_target(payload) on Qt's thread."""

    def __init__(self, on_target, bus=None):
        super().__init__()
        self.on_target = on_target
        self.connected = False
        try:
            if bus is None:
                from PyQt6.QtDBus import QDBusConnection
                bus = QDBusConnection.sessionBus()
            # Any sender: Krake owns its name only once it runs, and may restart.
            self.connected = bool(bus.isConnected()) and bool(bus.connect("", KRAKE[1], KRAKE[2], SIGNAL, self.heard))
        except Exception as e:  # noqa: BLE001 - no bus, no QtDBus: the pill keeps its usual look
            log.info("addressee: not listening for Krake (%s)", e)
        if not self.connected:
            log.info("addressee: Krake's Addressee signal is not heard here")

    @pyqtSlot(str)
    def heard(self, text):
        payload = parse(text)
        if payload is not None:
            self.on_target(payload)
