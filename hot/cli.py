"""Command line: forward a command to the running app, or start it.

Kept free of GTK imports so a key press that only toggles the popup costs a
few milliseconds instead of a full GTK start-up.
"""

import fcntl
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from . import config, ipc
from .usage import USAGE

help_commands = ("-h", "--help", "help")
valid_commands = (*ipc.COMMANDS, "daemon")

def main(argv: list[str] | None = None) -> int:
    args = _resolve_args(sys.argv, argv)
    command = args[0] if args else "toggle"
    
    if command in help_commands:
        print(USAGE)
        return 0
    if command == "vocab" and len(args) == 1:  # works without the app running
        from .vocab import report
        print(report())
        return 0
    if _are_args_invalid(command, args):
        print(USAGE, file=sys.stderr)
        return 2

    # Fast path: the app is already running.
    if ipc.send("ping" if command == "daemon" else command):
        return 0
    if command in ("hide", "quit"):
        return 0  # nothing running, nothing to do

    # Become the app. The lock stops two quick key presses from starting two.
    lock_fd = os.open(config.LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        # Another copy is starting; hand it the command once it listens.
        for _ in range(50):
            time.sleep(0.1)
            if ipc.send("ping" if command == "daemon" else command):
                return 0
        print("hypr-ocr-translate: another copy is starting but does not answer",
              file=sys.stderr)
        return 1

    _setup_logging()
    try:
        from .app import TranslatorApp  # imports GTK: only needed here
        return TranslatorApp(None if command == "daemon" else command).run()
    except Exception:
        logging.getLogger(config.APP_NAME).exception("Crashed")
        raise


def _resolve_args (sysArgs: list[str], directlyPassedArgs: list[str] | None) -> list[str]:
    return sysArgs[1:] if directlyPassedArgs is None else directlyPassedArgs


def _are_args_invalid (command: str, args: list[str]) -> bool:
    return command not in valid_commands or len(args) > 1


def _setup_logging() -> None:
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(config.LOG_FILE, maxBytes=256_000, backupCount=1)]
    if sys.stderr is not None and sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

