"""Talking to Hyprland over its IPC socket (what `hyprctl` does)."""

import json
import logging
import os
import socket
import threading
from collections.abc import Callable
from typing import TypedDict, cast

log = logging.getLogger(__name__)

# The parts of Hyprland's JSON replies this app reads. The replies have more
# fields; these list only the ones used here.


class Workspace(TypedDict):
    id: int
    name: str


class Monitor(TypedDict):
    id: int
    name: str
    x: int  # layout coordinates of the top-left corner
    y: int
    width: int  # in physical pixels
    height: int
    scale: float
    transform: int  # 1 and 3 (and 5, 7) are rotated by 90 degrees
    reserved: list[int]  # kept free for bars: left, top, right, bottom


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


def _socket_path(name: str = ".socket.sock") -> str | None:
    """Hyprland's request socket, or with name=".socket2.sock" its event socket."""
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not signature or not runtime:
        return None
    return f"{runtime}/hypr/{signature}/{name}"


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


def monitor_box(mon: Monitor) -> tuple[float, float, float, float] | None:
    """A monitor's x, y, width and height in layout (logical) coordinates."""
    try:
        scale = float(mon.get("scale") or 1)
        width, height = mon["width"] / scale, mon["height"] / scale
        if mon.get("transform", 0) % 2 == 1:  # rotated 90/270 degrees
            width, height = height, width
        return float(mon["x"]), float(mon["y"]), width, height
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def usable_box(mon: Monitor) -> tuple[int, int, int, int] | None:
    """The part of a monitor that bars leave free, as x, y, width, height."""
    box = monitor_box(mon)
    if box is None:
        return None
    x, y, width, height = box
    reserved = mon.get("reserved")
    left, top, right, bottom = (reserved if isinstance(reserved, list) and len(reserved) == 4
                                and all(isinstance(v, int) for v in reserved) else (0, 0, 0, 0))
    return (round(x + left), round(y + top),
            round(width - left - right), round(height - top - bottom))


def monitor_at(x: float, y: float) -> Monitor | None:
    """The monitor showing this layout point, or else the nearest one."""
    def distance(mon: Monitor) -> float:
        box = monitor_box(mon)
        if box is None:
            return float("inf")
        left, top, width, height = box
        dx = max(left - x, 0, x - (left + width))
        dy = max(top - y, 0, y - (top + height))
        return dx * dx + dy * dy
    return min(monitors(), key=distance, default=None)


def _option_int(name: str) -> int | None:
    """An integer or boolean setting, such as "decoration:rounding"; None if unknown."""
    reply = query(f"getoption {name}")
    for key in ("int", "bool"):
        value = _field(reply, key)
        if isinstance(value, int):  # bool is an int too
            return int(value)
    return None


def window_rounding() -> int | None:
    """Corner radius Hyprland gives windows (decoration:rounding), or None."""
    return _option_int("decoration:rounding")


def border_size() -> int:
    """Width of the border Hyprland draws around windows, outside their size."""
    return max(0, _option_int("general:border_size") or 0)


def border_grab_size() -> int:
    """How far outside a window a click still grabs its border to resize it."""
    grab = border_size()
    if _option_int("general:resize_on_border"):
        grab += max(0, _option_int("general:extend_border_grab_area") or 0)
    return grab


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


def _lua_string(text: str) -> str:
    return json.dumps(text)  # a JSON string is also a valid Lua string


def place_next_window(name: str, class_regex: str, x: int | None, y: int | None,
                      width: int, height: int, monitor: str | None = None,
                      no_anim: bool = False) -> bool:
    """Add a window rule that opens the next window of this class at x, y.

    Hyprland applies rules when a window opens, so this is how a client can
    choose where its window appears. Coordinates are local to the monitor it
    opens on: the focused one, or `monitor` (a name) if given. `no_anim`
    turns off Hyprland's animations for the window.

    A rule with the name of an earlier one updates that one and switches it
    back on, keeping settings this call leaves out. So each kind of placement
    has its own name and always gives the same settings. The placement rule
    used last is switched off first, so only this one applies.
    """
    where = f'move = "{int(x)} {int(y)}"' if x is not None and y is not None else "center = true"
    if monitor:
        where += f", monitor = {_lua_string(monitor)}"
    if no_anim:
        where += ", no_anim = true"
    code = (
        "if hypr_ocr_translate_rule then hypr_ocr_translate_rule:set_enabled(false) end "
        f"hypr_ocr_translate_rule = hl.window_rule({{ name = {_lua_string(name)}, "
        f"match = {{ class = '{class_regex}' }}, {where}, "
        f'size = "{int(width)} {int(height)}" }}) '
        "return 'ok'"
    )
    return lua(code) == "ok"


def set_window_geometry(pid: int, x: int, y: int, width: int, height: int) -> bool:
    """Move and resize the open window of this process; x, y in layout coordinates.

    The window must ask Hyprland: a floating window that resizes itself keeps
    the size Hyprland gave it. Resizing keeps the window's centre in place,
    so the move comes after it, relative to where the window then is (which
    w.at gives at once, before any animation ends): a relative move means
    the same in every coordinate system.
    """
    code = (
        f"local w = hl.get_window('pid:{int(pid)}') "
        "if not w then return 'gone' end "
        f"hl.dispatch(hl.dsp.window.resize({{ x = {int(width)}, y = {int(height)}, window = w }})) "
        f"local dx, dy = {int(x)} - w.at.x, {int(y)} - w.at.y "
        "if dx ~= 0 or dy ~= 0 then "
        "hl.dispatch(hl.dsp.window.move({ x = dx, y = dy, relative = true, window = w })) end "
        "return 'ok'"
    )
    return lua(code) == "ok"


CLICK_EVENT = "hypr-ocr-translate-click"

# Lua that removes the click binds, also ones left behind by a run that crashed.
_UNBIND_CLICKS = (
    "if hypr_ocr_translate_clicks then "
    "for _, b in ipairs(hypr_ocr_translate_clicks) do pcall(b.remove, b) end end "
    "hypr_ocr_translate_clicks = nil "
)


class ClickWatch:
    """Reports mouse clicks that land outside this process's window.

    Wayland tells a window nothing about clicks elsewhere, and losing focus
    is no sign of one: with follow_mouse, moving the pointer over another
    window takes the focus. So while watching, Hyprland gets mouse binds that
    let every click through (non_consuming); a click outside the window and
    its border sends a custom event, which arrives here on Hyprland's event
    socket. The window's own menus can reach past it: `on_click` decides.
    """

    def __init__(self, pid: int, on_click: Callable[[], object]) -> None:
        self._pid = pid
        self._on_click = on_click  # called on a background thread
        self._sock: socket.socket | None = None

    def start(self) -> bool:
        """Start watching; False if Hyprland can't be reached."""
        self.stop()
        path = _socket_path(".socket2.sock")
        if path is None:
            return False
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
        except OSError:
            sock.close()
            return False
        self._sock = sock
        # Listen before binding, so no click is missed.
        threading.Thread(target=self._read, args=(sock,), name="hypr-events",
                         daemon=True).start()
        margin = border_grab_size()
        code = (
            _UNBIND_CLICKS
            + "hypr_ocr_translate_clicks = {} "
            "local function clicked() "
            f"local w, p = hl.get_window('pid:{int(self._pid)}'), hl.get_cursor_pos() "
            "if not w or not p then return end "
            f"local m = {margin} "
            "if p.x >= w.at.x - m and p.x < w.at.x + w.size.x + m "
            "and p.y >= w.at.y - m and p.y < w.at.y + w.size.y + m then return end "
            f"hl.dispatch(hl.dsp.event({_lua_string(CLICK_EVENT)})) "
            "end "
            "for _, button in ipairs({ 'mouse:272', 'mouse:273', 'mouse:274' }) do "
            "table.insert(hypr_ocr_translate_clicks, "
            "hl.bind(button, clicked, { non_consuming = true })) end "
            "return 'ok'"
        )
        if lua(code) != "ok":
            self.stop()
            return False
        return True

    def stop(self) -> None:
        """Stop watching. Safe to call when not watching."""
        sock, self._sock = self._sock, None
        if sock is None:
            return
        lua(_UNBIND_CLICKS + "return 'ok'")
        try:
            sock.shutdown(socket.SHUT_RDWR)  # wakes the reading thread
        except OSError:
            pass
        sock.close()

    @staticmethod
    def remove_leftovers() -> None:
        """Remove click binds that a run which crashed left in Hyprland."""
        lua(_UNBIND_CLICKS + "return 'ok'")

    def _read(self, sock: socket.socket) -> None:
        pending = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            *lines, pending = (pending + chunk).split(b"\n")
            if f"custom>>{CLICK_EVENT}".encode() in lines and self._sock is sock:
                try:
                    self._on_click()
                except Exception:
                    log.exception("Click handler failed")
