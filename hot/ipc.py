"""Tiny Unix-socket protocol so a key press can talk to the running app.

`hypr-ocr-translate toggle` connects, sends "toggle\\n" and exits within a few
milliseconds. If nothing is listening, the caller starts the app instead.
"""

import logging
import os
import socket
import threading
from collections.abc import Callable

from .config import SOCKET_PATH

log = logging.getLogger(__name__)

COMMANDS = ("toggle", "show", "hide", "capture", "quit")


def send(command: str, timeout: float = 1.0) -> bool:
    """Deliver a command to the running app. False if none is running."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(SOCKET_PATH))
            sock.sendall(command.encode() + b"\n")
            return sock.recv(16).startswith(b"ok")
    except OSError:
        return False


class Server:
    """Accepts commands on a background thread and hands them to `handler`.

    Whatever `handler` returns is ignored.
    """

    def __init__(self, handler: Callable[[str], object]) -> None:
        self._handler = handler
        self._sock: socket.socket | None = None

    def start(self) -> None:
        # Only the process holding the lock gets here, so a leftover socket
        # file is from a crashed run and can go.
        try:
            SOCKET_PATH.unlink()
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)  # socket readable by this user only
        try:
            sock.bind(str(SOCKET_PATH))
        finally:
            os.umask(old_umask)
        sock.listen(8)
        self._sock = sock
        threading.Thread(target=self._serve, name="ipc", daemon=True).start()

    def _serve(self) -> None:
        while self._sock is not None:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(1.0)
                    command = conn.recv(64).decode(errors="replace").strip()
                    if command == "ping":  # "are you running?"
                        conn.sendall(b"ok\n")
                    elif command in COMMANDS:
                        conn.sendall(b"ok\n")
                        self._handler(command)
                    else:
                        conn.sendall(b"unknown\n")
                except OSError:
                    log.exception("IPC connection failed")

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()
            try:
                SOCKET_PATH.unlink()
            except FileNotFoundError:
                pass
