"""Music Assistant's API, as much as Murmel needs (duck.py, room.py)."""
import requests

TIMEOUT_S = 3
_server = None          # (url, token), or None: not set up


def configure(cfg):
    """Music Assistant from the settings: its address and an API token."""
    global _server
    url = (cfg.get("music_assistant_url") or "").strip().rstrip("/")
    token = (cfg.get("music_assistant_token") or "").strip()
    _server = (url, token) if url and token else None


def configured() -> bool:
    return _server is not None


def call(command, **args):
    url, token = _server
    r = requests.post(f"{url}/api", json={"command": command, "args": args, "message_id": command},
                      headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT_S)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and "error_code" in data:
        raise RuntimeError(f"Music Assistant: {data.get('details') or data['error_code']}")
    return data.get("result", data) if isinstance(data, dict) else data


def playing(p) -> bool:
    return bool(p.get("available")) and (p.get("playback_state") or p.get("state")) == "playing"
