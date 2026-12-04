"""Draws docs/hero.svg: an animated picture of Murmel at work (no screenshot).

A key goes down, the milk-glass pill comes up with its waves, the key goes
up, a pulse runs across, the text lands in a generic notes window. SMIL
animation, which GitHub shows in an <img>. Pure drawing, system fonts only.

    python3 docs/make_hero.py docs/hero.svg     (freeze_seconds as a third
    argument stops the animation there, to look at one moment)
"""
import math
import sys

W, H = 1200, 560
T = 9.0                       # one loop
FONT = "Inter, 'Segoe UI', Ubuntu, Cantarell, 'Helvetica Neue', Arial, sans-serif"
INK = "#10131C"
TEXT = "#F3F4EE"
MUTED = "#B4B9C6"
FAINT = "#8A91A3"
SIGNAL = "#B8F25A"

# The pill, twice the size of the real one (overlay.py), same drawing.
PW, PH = 248, 68
PX, PY = 870 - PW // 2, 438
R = PH / 2
LEFT, RIGHT = R * 0.8, PW - R * 0.8
MID, ROOM = PH / 2, PH / 2 - 9
WAVES = ((1.5, 1, 0.0, 0.92, 3.2), (2.2, -1, 1.3, 0.6, 2.3), (3.0, 2, 2.4, 0.38, 1.9))
POINTS = 48

KEY_DOWN, KEY_UP, TEXT_IN, TEXT_OUT = 0.8, 4.6, 5.0, 8.4


def timeline(points, attr="opacity"):
    """SMIL animate over the loop from (time, value) points."""
    pts = sorted(points)
    if pts[0][0] > 0:
        pts.insert(0, (0.0, pts[0][1]))
    if pts[-1][0] < T:
        pts.append((T, pts[-1][1]))
    times = ";".join(f"{t / T:.4f}" for t, _ in pts)
    values = ";".join(str(v) for _, v in pts)
    return (f'<animate attributeName="{attr}" dur="{T}s" repeatCount="indefinite" '
            f'keyTimes="{times}" values="{values}"/>')


def wave_path(cycles, k, phase, amp, frame, frames, envelope):
    t = frame / frames
    pts = []
    for j in range(POINTS + 1):
        u = j / POINTS
        env = envelope(u)
        y = MID + ROOM * amp * env * math.sin(2 * math.pi * cycles * u + 2 * math.pi * k * t + phase)
        x = LEFT + (RIGHT - LEFT) * u
        pts.append(f"{x:.1f},{y:.1f}")
    return "M" + " L".join(pts)


def speaking():
    amps = [0.42, 0.85, 0.6, 1.0, 0.48, 0.78, 0.95, 0.55, 0.8, 0.36, 0.9, 0.62]
    n = len(amps)
    out = []
    for cycles, k, phase, alpha, width in WAVES:
        frames = [wave_path(cycles, k, phase, amps[f], f, n, lambda u: math.sin(math.pi * u) ** 2)
                  for f in range(n)]
        frames.append(frames[0])
        out.append(f'<path d="{frames[0]}" fill="none" stroke="url(#fade)" stroke-opacity="{alpha}" '
                   f'stroke-width="{width}" stroke-linecap="round">'
                   f'<animate attributeName="d" dur="1.4s" repeatCount="indefinite" values="{";".join(frames)}"/></path>')
    return "".join(out)


def pulse():
    n = 10
    out = []
    for cycles, k, phase, alpha, width in WAVES:
        frames = []
        for f in range(n + 1):
            run = -0.2 + 1.4 * f / n
            frames.append(wave_path(cycles, k, phase, 0.4, f, n, lambda u, r=run: math.exp(-((u - r) / 0.13) ** 2)))
        out.append(f'<path d="{frames[0]}" fill="none" stroke="url(#fade)" stroke-opacity="{alpha}" '
                   f'stroke-width="{width}" stroke-linecap="round">'
                   f'<animate attributeName="d" dur="0.45s" repeatCount="indefinite" values="{";".join(frames)}"/></path>')
    return "".join(out)


def chip(x, y, label):
    w = 14 + len(label) * 8.1
    return (f'<g transform="translate({x},{y})"><rect width="{w:.0f}" height="34" rx="17" fill="#ffffff" '
            f'fill-opacity="0.06" stroke="#ffffff" stroke-opacity="0.12"/>'
            f'<text x="{w / 2:.0f}" y="22.5" text-anchor="middle" font-size="14.5" fill="{MUTED}">{label}</text></g>'), w


def build(freeze=None):
    s = []
    s.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
             f'font-family="{FONT}" role="img" aria-label="Murmel: hold a key, speak, and the text appears where you type">')
    s.append(f'''<defs>
<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0D1017"/><stop offset="1" stop-color="#171C29"/></linearGradient>
<radialGradient id="glowA" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="{SIGNAL}" stop-opacity="0.16"/><stop offset="1" stop-color="{SIGNAL}" stop-opacity="0"/></radialGradient>
<radialGradient id="glowB" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="#7AA2FF" stop-opacity="0.14"/><stop offset="1" stop-color="#7AA2FF" stop-opacity="0"/></radialGradient>
<linearGradient id="fade" gradientUnits="userSpaceOnUse" x1="{LEFT}" y1="0" x2="{RIGHT}" y2="0">
<stop offset="0" stop-color="#1A1C22" stop-opacity="0"/><stop offset="0.22" stop-color="#1A1C22"/><stop offset="0.78" stop-color="#1A1C22"/><stop offset="1" stop-color="#1A1C22" stop-opacity="0"/></linearGradient>
<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FBFCFE" stop-opacity="0.80"/><stop offset="1" stop-color="#E9ECF2" stop-opacity="0.66"/></linearGradient>
<linearGradient id="card" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1D2231"/><stop offset="1" stop-color="#181C28"/></linearGradient>
<linearGradient id="cap" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2E3446"/><stop offset="1" stop-color="#232838"/></linearGradient>
<filter id="blur" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="16"/></filter>
</defs>''')
    s.append(f'<rect width="{W}" height="{H}" rx="24" fill="url(#bg)"/>')
    s.append('<circle cx="250" cy="150" r="300" fill="url(#glowA)"/><circle cx="930" cy="380" r="340" fill="url(#glowB)"/>')

    # Left: name, promise, what it is, the key.
    s.append(f'<text x="72" y="150" font-size="84" font-weight="700" letter-spacing="-2" fill="{TEXT}">Murmel</text>')
    s.append(f'<circle cx="384" cy="92" r="9" fill="{SIGNAL}"/>')
    s.append(f'<text x="74" y="204" font-size="25" fill="{MUTED}">Hold a key, speak, and the text</text>')
    s.append(f'<text x="74" y="238" font-size="25" fill="{MUTED}">appears where you type.</text>')
    x = 72
    for label in ("Offline", "Decodes while you speak", "Linux"):
        g, w = chip(x, 278, label)
        s.append(g)
        x += w + 10

    # The key: pressed while speaking.
    s.append('<g transform="translate(72,380)">')
    s.append('<rect x="0" y="10" width="96" height="74" rx="14" fill="#07090D" opacity="0.7"/>')
    s.append('<g>')
    s.append('<animateTransform attributeName="transform" type="translate" dur="%ss" repeatCount="indefinite" '
             'keyTimes="0;%.4f;%.4f;%.4f;%.4f;1" values="0 0;0 0;0 7;0 7;0 0;0 0"/>'
             % (T, KEY_DOWN / T, (KEY_DOWN + 0.08) / T, KEY_UP / T, (KEY_UP + 0.08) / T))
    s.append('<rect x="0" y="0" width="96" height="76" rx="14" fill="url(#cap)" stroke="#ffffff" stroke-opacity="0.10"/>')
    s.append(f'<text x="48" y="47" text-anchor="middle" font-size="22" font-weight="600" fill="{TEXT}">Alt</text>')
    s.append('</g></g>')
    s.append(f'<text x="186" y="415" font-size="16" fill="{FAINT}">hold to talk,</text>')
    s.append(f'<text x="186" y="439" font-size="16" fill="{FAINT}">let go to insert</text>')

    # Right: a notes window that receives the text.
    s.append('<rect x="612" y="92" width="516" height="318" rx="18" fill="#000" opacity="0.55" filter="url(#blur)"/>')
    s.append('<rect x="600" y="70" width="540" height="330" rx="18" fill="url(#card)" stroke="#ffffff" stroke-opacity="0.08"/>')
    for i, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        s.append(f'<circle cx="{628 + i * 20}" cy="97" r="6" fill="{c}" opacity="0.85"/>')
    s.append(f'<text x="870" y="102" text-anchor="middle" font-size="14" fill="{FAINT}">Notes</text>')
    s.append('<line x1="600" y1="122" x2="1140" y2="122" stroke="#ffffff" stroke-opacity="0.06"/>')
    for i, w in enumerate((420, 360, 450, 250)):
        s.append(f'<rect x="632" y="{150 + i * 26}" width="{w}" height="10" rx="5" fill="#ffffff" fill-opacity="0.07"/>')
    blink = '<animate attributeName="opacity" dur="1s" repeatCount="indefinite" values="1;1;0;0" keyTimes="0;0.5;0.55;1"/>'
    line1, line2 = "Let's move the review to Thursday at ten,", "and I'll send the draft tonight."
    s.append('<g opacity="0">' + timeline([(TEXT_IN, 0), (TEXT_IN + 0.15, 1), (TEXT_OUT, 1), (TEXT_OUT + 0.4, 0)]))
    s.append(f'<text x="632" y="282" font-size="20" fill="{TEXT}">{line1.replace("&", "&amp;")}</text>')
    s.append(f'<text x="632" y="312" font-size="20" fill="{TEXT}">{line2}'
             f'<tspan dx="3" fill="{SIGNAL}" font-weight="300">|{blink}</tspan></text>')
    s.append('</g>')
    # The caret: at the start of the line, then right after the text (a
    # glyph in the text itself, so it follows whatever font the reader has).
    blink = '<animate attributeName="opacity" dur="1s" repeatCount="indefinite" values="1;1;0;0" keyTimes="0;0.5;0.55;1"/>'
    s.append('<g opacity="0">' + timeline([(0, 1), (TEXT_IN, 1), (TEXT_IN + 0.01, 0), (TEXT_OUT + 0.4, 0), (TEXT_OUT + 0.41, 1)])
             + f'<rect x="632" y="266" width="2" height="22" rx="1" fill="{SIGNAL}">{blink}</rect></g>')
    # The pill.
    s.append(f'<g transform="translate({PX},{PY})" opacity="0">')
    s.append(timeline([(KEY_DOWN, 0), (KEY_DOWN + 0.18, 1), (TEXT_IN + 0.05, 1), (TEXT_IN + 0.3, 0)]))
    s.append(f'<rect x="1" y="1" width="{PW - 2}" height="{PH - 2}" rx="{R - 1}" fill="url(#glass)" stroke="#000" stroke-opacity="0.18" stroke-width="1.5"/>')
    s.append(f'<rect x="3" y="3" width="{PW - 6}" height="{PH - 6}" rx="{R - 3}" fill="none" stroke="#fff" stroke-opacity="0.75" stroke-width="1.5"/>')
    s.append('<g opacity="0">' + timeline([(KEY_DOWN, 0), (KEY_DOWN + 0.1, 1), (KEY_UP, 1), (KEY_UP + 0.05, 0)]) + speaking() + '</g>')
    s.append('<g opacity="0">' + timeline([(KEY_UP, 0), (KEY_UP + 0.05, 1), (TEXT_IN, 1), (TEXT_IN + 0.05, 0)]) + pulse() + '</g>')
    s.append('</g>')

    if freeze is not None:
        s.append(f'<script>document.documentElement.pauseAnimations();document.documentElement.setCurrentTime({freeze});</script>')
    s.append('</svg>')
    return "\n".join(s)


if __name__ == "__main__":
    freeze = float(sys.argv[2]) if len(sys.argv) > 2 else None
    open(sys.argv[1], "w").write(build(freeze))
