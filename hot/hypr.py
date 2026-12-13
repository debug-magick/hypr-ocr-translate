"""Talking to Hyprland over its IPC socket (what `hyprctl` does)."""

import json
import os
import socket
from typing import TypedDict, cast

# The parts of Hyprland's JSON replies this app reads. The replies have more
# fields; these list only the ones used here.


class Workspace(TypedDict):
    id: int
    name: str


class Monitor(TypedDict):
    id: int
    x: int  # layout coordinates of the top-left corner
    y: int
    width: int  # in physical pixels
    height: int
    scale: float
    transform: int  # 1 and 3 (and 5, 7) are rotated by 90 degrees


# "class" is a Python keyword, so this one needs the call syntax.
Client = TypedDict("Client", {
    "pid": int,
    "class": str,
    "mapped": bool,
    "at": list[int],  # layout coordinates of the top-left corner
    "size": list[int],
    "monitor": int,
    "workspace": Workspace,
})


def _socket_path() -> str | None:
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not signature or not runtime:
        return None
    return f"{runtime}/hypr/{signature}/.socket.sock"


def request(payload: str) -> str | None:
    """Send one request and return Hyprland's reply, or None if unreachable."""
    path = _socket_path()
    if path is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            sock.connect(path)
            sock.sendall(payload.encode())
            chunks: list[bytes] = []
            while chunk := sock.recv(65536):
                chunks.append(chunk)
        return b"".join(chunks).decode(errors="replace")
    except OSError:
        return None


def query(command: str) -> object:
    """Run a hyprctl query such as "clients" and return the parsed JSON, or None.

    The result is whatever JSON came back; check its shape before using it.
    """
    reply = request(f"j/{command}")
    try:
        return json.loads(reply) if reply is not None else None
    except ValueError:
        return None


def _field(data: object, key: str) -> object:
    """data[key] if data is a JSON object, else None."""
    return cast(dict[str, object], data).get(key) if isinstance(data, dict) else None


def lua(code: str) -> str | None:
    """Run Lua inside Hyprland (like `hyprctl repl`); returns its result or error text."""
    return request(f"repl {code}")


def monitors() -> list[Monitor]:
    result = query("monitors")
    return cast(list[Monitor], result) if isinstance(result, list) else []


def window_rounding() -> int | None:
    """Corner radius Hyprland gives windows (decoration:rounding), or None."""
    rounding = _field(query("getoption decoration:rounding"), "int")
    return rounding if isinstance(rounding, int) else None


def active_workspace_id() -> int | None:
    workspace_id = _field(query("activeworkspace"), "id")
    return workspace_id if isinstance(workspace_id, int) else None


def find_window(pid: int, window_class: str) -> Client | None:
    """This app's mapped window, as `hyprctl clients -j` describes it."""
    clients = query("clients")
    if not isinstance(clients, list):
        return None
    for client in cast(list[Client], clients):
        if (client.get("pid") == pid and client.get("class") == window_class
                and client.get("mapped", True)):
            return client
    return None


def monitor_local_position(client: Client) -> tuple[int, int] | None:
    """A window's top-left corner relative to its monitor."""
    try:
        x, y = client["at"]
        for mon in monitors():
            if mon.get("id") == client.get("monitor"):
                return int(x - mon["x"]), int(y - mon["y"])
        return int(x), int(y)
    except (KeyError, TypeError, ValueError):
        return None


def place_next_window(class_regex: str, x: int | None, y: int | None,
                      width: int, height: int) -> bool:
    """Add a window rule that opens the next window of this class at x, y.

    Hyprland applies rules when a window opens, so this is how a client can
    choose where its window appears. The previous placement rule is switched
    off first so they do not pile up. Coordinates are monitor-local.
    """
    where = f'move = "{int(x)} {int(y)}"' if x is not None and y is not None else "center = true"
    code = (
        "if hypr_ocr_translate_rule then hypr_ocr_translate_rule:set_enabled(false) end "
        "hypr_ocr_translate_rule = hl.window_rule({ name = 'hypr-ocr-translate-placement', "
        f"match = {{ class = '{class_regex}' }}, {where}, "
        f'size = "{int(width)} {int(height)}" }}) '
        "return 'ok'"
    )
    return lua(code) == "ok"
