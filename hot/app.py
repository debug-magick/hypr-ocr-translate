# pyright: basic
"""The popup: an ordinary GTK 4 window that Hyprland keeps floating.

Being a normal window, it moves with Super+drag, resizes with Super+right-drag
and lives on one workspace like everything else. A window rule in the
Hyprland config (see the README) makes it float, so opening it never re-tiles
other windows. Hiding closes the window; before it opens again the app adds a
window rule that puts it back where it was and at the size it had.

A screen selection opens it differently, unless it is already open here: as a
compact popup beside the selected area, as tall as its texts need, that closes
on a click outside it. That popup never changes the remembered place and size.
"""

import logging
import os
import signal
import subprocess
import threading
from collections.abc import Callable

os.environ["GDK_BACKEND"] = "wayland"


def _load_app_fonts() -> None:
    """Make fonts in themes/fonts (and the user's themes/fonts) usable by this
    app only, without installing them. Must run before GTK sets up text."""
    from ctypes import CDLL, c_char_p, c_void_p
    from pathlib import Path

    from .config import CONFIG_DIR

    try:
        fontconfig = CDLL("libfontconfig.so.1")
    except OSError:
        return
    fontconfig.FcConfigAppFontAddFile.argtypes = [c_void_p, c_char_p]
    for folder in (Path(__file__).with_name("themes") / "fonts", CONFIG_DIR / "themes" / "fonts"):
        if folder.is_dir():
            for font in sorted(folder.iterdir()):
                if font.suffix.lower() in (".ttf", ".otf"):
                    fontconfig.FcConfigAppFontAddFile(None, str(font).encode())


_load_app_fonts()

import gi  # noqa: E402

gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

# The stubs describe these modules, but there is no source for Pylance to find:
# GObject introspection builds them at runtime.
from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

from . import capture, config, hypr, ipc, placement, themes, translators, vocab  # noqa: E402

log = logging.getLogger(__name__)

APP_ID = "dev.local.HyprOcrTranslate"  # the window class Hyprland sees
CLASS_REGEX = r"^dev\\.local\\.HyprOcrTranslate$"  # as written inside a Lua string
# Names of the window rules that place the window and the compact popup.
PLACEMENT_RULE = "hypr-ocr-translate-placement"
POPUP_RULE = "hypr-ocr-translate-popup"
# direction -> (source, target) language
DIRECTIONS = {"de-en": ("DE", "EN"), "en-de": ("EN", "DE")}
LANGUAGE_NAMES = {"DE": "German", "EN": "English"}
AUTO_TRANSLATE_DELAY_MS = 500  # pause after typing before translating
SWITCH_TRANSLATE_DELAY_MS = 300  # pause after switching languages before translating
# A translation counts for the vocabulary once the text has stayed unchanged
# this long, so pausing halfway through typing a word does not count the half.
VOCAB_SETTLE_MS = 2500
DEFAULT_HEIGHT = 300
# Height of the input part (caption and box) above the divider until the user
# drags the divider; after that their choice is remembered.
DEFAULT_INPUT_HEIGHT = 130
# Smallest heights of the two text boxes in the normal window.
SOURCE_MIN_HEIGHT = 40
TARGET_MIN_HEIGHT = 60
# The compact popup a screen selection opens.
COMPACT_GAP = 8  # between the popup and the area, and the popup and the screen edge
COMPACT_TEXT_SHARE = 0.35  # a text box takes at most this share of the screen height; longer text scrolls
REFIT_DELAY_MS = 60  # collects quick changes into one resize
FIRST_FIT_DELAY_MS = 150  # after opening, when the popup's size is checked
ROLL_MS = 240  # how long the popup takes to grow or shrink, e.g. to roll down the result
ROLL_STEP_MS = 8  # time between the steps of that

BODY_SPACING = 6  # between the rows of the window

# What a button runs when clicked; it gets the button.
ButtonCallback = Callable[[Gtk.Button], object]


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) else None


class _Clip(Gtk.Widget):
    """Holds the result. While `clipping`, it asks for no height of its own
    and shows as much of the result as the window has room for, from its
    bottom: the rest is hidden under the input above, so as the compact popup
    grows, the result slides out from under the input."""

    def __init__(self, child: Gtk.Widget) -> None:
        super().__init__(overflow=Gtk.Overflow.HIDDEN, hexpand=True, vexpand=True)
        self.child: Gtk.Widget | None = child
        child.set_parent(self)
        self.clipping = False

    def set_clipping(self, clipping: bool) -> None:
        self.clipping = clipping
        self.queue_resize()

    def do_measure(self, orientation: Gtk.Orientation, for_size: int
                   ) -> tuple[int, int, int, int]:
        if self.child is None:
            return 0, 0, -1, -1
        minimum, natural, _, _ = self.child.measure(orientation, for_size)
        if self.clipping and orientation == Gtk.Orientation.VERTICAL:
            minimum = 0
        return minimum, natural, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        if self.child is None:
            return
        child_height = max(height, self.child.measure(Gtk.Orientation.VERTICAL, width)[0])
        shift = None
        if child_height > height:  # too little room: push it up, under the input
            shift = Gsk.Transform.new().translate(Graphene.Point().init(0, height - child_height))
        self.child.allocate(width, child_height, -1, shift)

    def do_dispose(self) -> None:
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)


class TranslatorApp:
    def __init__(self, initial_command: str | None) -> None:
        self.initial_command = initial_command
        self.cfg, self.cfg_error = config.load_config()
        state = config.load_state()
        direction = state.get("direction")
        self.direction = (direction if isinstance(direction, str) and direction in DIRECTIONS
                          else "de-en")
        # Remembered window geometry; x/y are monitor-local, None = centre it.
        self.x: int | None = _int_or_none(state.get("x"))
        self.y: int | None = _int_or_none(state.get("y"))
        self.width = _int_or_none(state.get("width")) or self.cfg.width
        self.height = _int_or_none(state.get("height")) or DEFAULT_HEIGHT
        self.input_height = _int_or_none(state.get("input_height")) or DEFAULT_INPUT_HEIGHT
        if self.x is not None and self.x < 0 or self.y is not None and self.y < 0:
            self.x = self.y = None
        theme = state.get("theme")
        self.theme_id: str | None = theme if isinstance(theme, str) else None
        self.busy = False  # a screen selection is in progress
        self.request_id = 0  # newest translation request; older replies are dropped
        self.last_request: tuple[str, str] | None = None  # (direction, text) last sent
        # (direction, input) that the result box holds the translation of
        self.result_for: tuple[str, str] | None = None
        self.pending_translation = 0  # GLib timer for translating once changes stop
        self.translating = False  # a translation is on its way and will be shown
        self.updating_text = False  # True while the app itself changes the text
        self.vocab_timer = 0  # GLib timer for counting a settled translation
        self.vocab_candidate: tuple[str, str] | None = None  # (German, English) to count
        self.vocab_last: str | None = None  # German counted last; Ctrl+Enter won't recount it
        # The compact popup a screen selection opens: the selected area (layout
        # coordinates: x, y, width, height) from the selection until the popup
        # closes; None while the window is the normal one.
        self.compact_area: placement.Rect | None = None
        # Where Hyprland was asked to put the popup; None once the user moved
        # or resized it, after which it keeps the size they gave it.
        self.compact_placed: placement.Rect | None = None
        self.compact_side: str | None = None  # side of the area it is on; it stays there
        self.compact_checked = False  # its place and size were checked after it opened
        self.refit_timer = 0  # GLib timer: fit the open popup to changed texts
        # Growing or shrinking the popup step by step: GLib timer, start time
        # (monotonic µs) and the rects it goes from and to.
        self.roll_timer = 0
        self.roll_start = 0
        self.roll_from: placement.Rect = (0, 0, 0, 0)
        self.roll_to: placement.Rect = (0, 0, 0, 0)
        self.click_watch = hypr.ClickWatch(os.getpid(),
                                           lambda: GLib.idle_add(self._on_click_outside))

        self.app = Gtk.Application(application_id=APP_ID,
                                   flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.connect("startup", self._on_startup)
        self.app.connect("activate", self._on_activate)
        self.app.connect("shutdown", self._on_shutdown)
        self.server = ipc.Server(lambda cmd: GLib.idle_add(self.handle_command, cmd))

    def run(self) -> int:
        return self.app.run([])

    # ---------------------------------------------------------------- lifecycle

    def _on_startup(self, _app: Gtk.Application) -> None:
        self.app.hold()  # keep running while the window is hidden
        display = Gdk.Display.get_default()
        if display is None:  # can't happen: GTK exits before "startup" without one
            raise RuntimeError("no display to open the window on")
        # No system beep on Backspace in an empty box and similar no-op keys.
        # This changes only this process, not the desktop-wide setting.
        Gtk.Settings.get_for_display(display).set_property("gtk-error-bell", False)
        # Both sit above the user's own gtk.css (here a full Breeze theme),
        # which GTK would otherwise let override the window's look.
        # The divider between the two boxes: a plain gap that shows a faint bar
        # on hover, unless a theme styles it. Added before the theme, so at the
        # same priority the theme's rules win.
        layout_css = Gtk.CssProvider()
        layout_css.load_from_string(
            "paned.st-split > separator { min-height: 6px; background: none;"
            " border: none; box-shadow: none; }"
            " paned.st-split > separator:hover { background-color: alpha(currentColor, 0.15);"
            " border-radius: 3px; }")
        Gtk.StyleContext.add_provider_for_display(
            display, layout_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.theme_css = Gtk.CssProvider()
        self.theme_css.connect("parsing-error", self._on_css_error)
        self.css_errors: list[str] = []
        Gtk.StyleContext.add_provider_for_display(
            display, self.theme_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        font_css = Gtk.CssProvider()  # the font_size setting wins over any theme
        font_css.load_from_string(f".st-body textview {{ font-size: {self.cfg.font_size}pt; }}")
        Gtk.StyleContext.add_provider_for_display(
            display, font_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
        # Hyprland rounds window corners; the theme's frame must follow the
        # same curve or its corners get cut off (see _match_window_corners).
        self.corner_css = Gtk.CssProvider()
        self.corner_radius: int | None = None
        Gtk.StyleContext.add_provider_for_display(
            display, self.corner_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
        self._build_window()
        self.apply_theme(self.theme_id)
        self.server.start()
        hypr.ClickWatch.remove_leftovers()
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._quit)
        log.info("Started")

    def _on_activate(self, _app: Gtk.Application) -> None:
        if self.initial_command:
            self.handle_command(self.initial_command)
            self.initial_command = None

    def _on_shutdown(self, _app: Gtk.Application) -> None:
        if self.compact_area is None:
            self._remember_geometry()
        self.click_watch.stop()
        self._save_state()
        self.server.close()
        log.info("Stopped")

    def _quit(self) -> bool:
        self.app.quit()
        return GLib.SOURCE_REMOVE

    def handle_command(self, command: str) -> bool:
        log.info("Command: %s", command)
        if command == "toggle":
            self.toggle()
        elif command == "show":
            self.show()
        elif command == "hide":
            self.hide()
        elif command == "capture":
            self.start_capture()
        elif command == "quit":
            self.app.quit()
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------------ window

    def _build_window(self) -> None:
        win = Gtk.Window(application=self.app, title="Hypr OCR Translate")
        win.add_css_class("hypr-ocr-translate")
        win.set_decorated(False)  # no GTK title bar; Hyprland draws the border
        win.set_default_size(self.width, self.height)
        win.connect("close-request", self._on_close_request)
        self.win = win

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BODY_SPACING)
        body.add_css_class("st-body")
        win.set_child(body)

        header = Gtk.Box(spacing=6)
        header.add_css_class("st-header")
        self.direction_button = self._button("", "Swap languages", self.swap_direction)
        self.direction_button.add_css_class("st-accent")
        header.append(self.direction_button)
        header.append(Gtk.Box(hexpand=True))
        self.theme_button = Gtk.MenuButton(label="Theme", tooltip_text="Change the look")
        self.theme_popover = Gtk.Popover(has_arrow=False)
        self.theme_button.set_popover(self.theme_popover)
        self.theme_button.set_create_popup_func(self._fill_theme_menu)  # re-read each time
        header.append(self.theme_button)
        # The buttons and their look come from config.toml (buttons, button_style).
        # name -> (icons to try, label, tooltip, callback)
        actions: dict[str, tuple[tuple[str, ...], str, str, ButtonCallback]] = {
            "select": (("view-fullscreen-symbolic", "zoom-select-symbolic"), "Select",
                       "Read text from the screen (Super+Y)", lambda *_: self.start_capture()),
            "copy": (("edit-copy-symbolic",), "Copy", "Copy the translation",
                     self.copy_translation),
            "hide": (("window-close-symbolic",), "Hide", "Hide (Esc or Super+Shift+Y)",
                     lambda *_: self.hide()),
        }
        for name in self.cfg.buttons:
            header.append(self._action_button(*actions[name], self.cfg.button_style))
        body.append(header)

        # The input on top, the translation below, and between them a divider
        # to drag down when the input is long. Resizing the window changes only
        # the translation's share; the input keeps the height it was given.
        self.source_caption = self._caption()
        self.source_view = self._text_view(editable=True)
        self.source_view.get_buffer().connect("changed", self._on_source_changed)
        self.source_scroller = self._scroller(self.source_view, "st-source", SOURCE_MIN_HEIGHT)
        source = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        source.append(self.source_caption)
        source.append(self.source_scroller)
        self.source_box = source

        self.target_caption = self._caption()
        self.target_view = self._text_view(editable=False)
        self.target_scroller = self._scroller(self.target_view, "st-target", TARGET_MIN_HEIGHT)
        target = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        target.append(self.target_caption)
        target.append(self.target_scroller)
        self.target_box = target
        self.result_clip = _Clip(target)

        self.split = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True,
                               start_child=source, end_child=self.result_clip,
                               resize_start_child=False, shrink_start_child=False,
                               resize_end_child=True, shrink_end_child=False)
        self.split.set_position(self.input_height)
        self.split.add_css_class("st-split")
        body.append(self.split)

        # A tiny max width stops long messages from widening the window; they
        # wrap inside the width it has instead.
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=1)
        self.status.add_css_class("st-status")
        body.append(self.status)

        # The compact popup grows and shrinks with what it shows.
        self.source_view.get_buffer().connect("changed", self._queue_refit)
        self.target_view.get_buffer().connect("changed", self._queue_refit)
        self.status.connect("notify::label", self._queue_refit)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        win.add_controller(keys)

        self._update_direction_labels()
        if self.cfg_error:
            self._set_status(self.cfg_error, error=True)
        elif missing_key := translators.missing_key_message(self.cfg):
            self._set_status(missing_key, error=True)
        else:
            self._set_status("")

    def _button(self, label: str, tooltip: str, callback: ButtonCallback) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.set_tooltip_text(tooltip)
        button.set_focus_on_click(False)
        button.connect("clicked", callback)
        return button

    def _action_button(self, icon_names: tuple[str, ...], label: str, tooltip: str,
                       callback: ButtonCallback, style: str) -> Gtk.Button:
        """A button as text, icon or icon+text. Without a usable icon it shows the text."""
        button = self._button(label, tooltip, callback)
        if style == "text":
            return button
        icon_theme = Gtk.IconTheme.get_for_display(button.get_display())
        icon = next((name for name in icon_names if icon_theme.has_icon(name)), None)
        if icon is None:
            return button
        if style == "icon":
            button.set_icon_name(icon)
            button.add_css_class("st-icon")
        else:  # icon+text
            content = Gtk.Box(spacing=5)
            content.append(Gtk.Image.new_from_icon_name(icon))
            content.append(Gtk.Label(label=label))
            button.set_child(content)
            button.add_css_class("st-icon-text")
        return button

    def _caption(self) -> Gtk.Label:
        label = Gtk.Label(xalign=0)
        label.add_css_class("st-caption")
        return label

    def _text_view(self, editable: bool) -> Gtk.TextView:
        view = Gtk.TextView(editable=editable, cursor_visible=editable,
                            wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        view.set_left_margin(8)
        view.set_right_margin(8)
        view.set_top_margin(6)
        view.set_bottom_margin(6)
        return view

    def _scroller(self, child: Gtk.Widget, css_class: str,
                  min_height: int) -> Gtk.ScrolledWindow:
        """A box that fills its part of the window and scrolls longer text."""
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                      min_content_height=min_height,
                                      vexpand=True)
        scroller.add_css_class(css_class)
        scroller.set_child(child)
        return scroller

    def _on_key(self, _ctrl: Gtk.EventControllerKey, keyval: int, _keycode: int,
                state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self.translate_source(force=True)
            return True
        return False

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        # Super+Q or any other "close window" only hides it; the app stays
        # running for the next key press.
        self.hide()
        return True

    # ----------------------------------------------------------------- themes

    def apply_theme(self, theme_id: str | None) -> None:
        theme = themes.find(theme_id)
        try:
            css = theme.path.read_text()
        except OSError as exc:
            self._set_status(f"Can't read theme {theme.path}: {exc}", error=True)
            return
        self.css_errors = []
        self.theme_css.load_from_string(css)  # replaces the previous theme at once
        self.theme_id = theme.id
        self._save_state()
        self._queue_refit()  # its fonts and spacing may need another height
        if self.css_errors:
            self._set_status(f"Theme '{theme.name}' has errors: " + "; ".join(self.css_errors[:2]),
                             error=True)
        log.info("Theme: %s", theme.id)

    def _on_css_error(self, _provider: Gtk.CssProvider, section: Gtk.CssSection,
                      error: GLib.Error) -> None:
        line = section.get_start_location().lines + 1
        self.css_errors.append(f"line {line}: {error.message}")
        log.warning("Theme CSS line %s: %s", line, error.message)

    def _fill_theme_menu(self, _button: Gtk.MenuButton) -> None:
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for theme in themes.available():
            row = Gtk.Box(spacing=6)
            mark = Gtk.Label(label="✓" if theme.id == self.theme_id else "")
            mark.set_size_request(14, -1)
            row.append(mark)
            row.append(Gtk.Label(label=theme.name, xalign=0))
            item = Gtk.Button(child=row)
            item.add_css_class("st-menu-item")
            if theme.id == self.theme_id:
                item.add_css_class("st-current")
            item.connect("clicked", self._on_theme_chosen, theme.id)
            menu.append(item)
        folder = Gtk.Button(label="Your own themes…", tooltip_text=str(themes.USER_DIR))
        label = folder.get_child()  # the Gtk.Label that label= created
        if isinstance(label, Gtk.Label):
            label.set_xalign(0)
        folder.add_css_class("st-menu-item")
        folder.connect("clicked", self._open_themes_folder)
        menu.append(Gtk.Separator())
        menu.append(folder)
        self.theme_popover.set_child(menu)

    def _on_theme_chosen(self, _button: Gtk.Button, theme_id: str) -> None:
        self.theme_popover.popdown()
        self.apply_theme(theme_id)

    def _open_themes_folder(self, *_args: object) -> None:
        self.theme_popover.popdown()
        try:
            themes.USER_DIR.mkdir(parents=True, exist_ok=True)
            readme = themes.USER_DIR / "README.txt"
            if not readme.exists():
                readme.write_text(themes.USER_README)
            subprocess.Popen(["xdg-open", str(themes.USER_DIR)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            self._set_status(f"Can't open {themes.USER_DIR}: {exc}", error=True)

    # ----------------------------------------------------------- show and hide

    def _window_info(self) -> hypr.Client | None:
        return hypr.find_window(os.getpid(), APP_ID)

    def _on_active_workspace(self) -> bool:
        info = self._window_info()
        if info is None:
            return True  # not under Hyprland: treat as here
        try:
            workspace_id = info["workspace"]["id"]
        except (KeyError, TypeError):
            workspace_id = None  # a Hyprland version that reports it differently
        return workspace_id == hypr.active_workspace_id()

    def toggle(self) -> None:
        if self.win.get_visible() and self._on_active_workspace():
            self.hide()
        else:
            self.show()

    def show(self) -> None:
        """Open on the current workspace, where it was last placed."""
        if self.win.get_visible():
            if self._on_active_workspace():
                self._focus_input()
                return
            self._close()  # it is on another workspace: reopen it here
        self._leave_compact()  # a selection still being read now goes into this window
        if not hypr.place_next_window(PLACEMENT_RULE, CLASS_REGEX, self.x, self.y,
                                      self.width, self.height):
            log.warning("Could not set the window placement rule")
        self._match_window_corners()
        self.win.set_default_size(self.width, self.height)
        self._focus_input()  # before mapping, so GTK does not pick the first button
        self.win.set_visible(True)

    def _focus_input(self) -> None:
        """Put the cursor at the end of the input, ready for typing.

        The text is not selected: a selection would become the primary
        selection and replace what middle-click pastes, e.g. text just
        selected in a browser to paste in here. Ctrl+A selects it all.
        """
        buffer = self.source_view.get_buffer()
        buffer.place_cursor(buffer.get_end_iter())
        self.win.set_focus(self.source_view)

    def _match_window_corners(self) -> None:
        """Round the theme's frame exactly like Hyprland rounds the window.

        Hyprland clips the window to rounded corners (decoration:rounding);
        a square frame drawn by the theme would lose its corners. Read again
        on every open, so changing Hyprland's decoration is picked up.
        """
        radius = hypr.window_rounding()
        if radius == self.corner_radius:
            return
        self.corner_radius = radius
        if radius:  # 0 or unknown: leave the theme's own corners alone
            self.corner_css.load_from_string(
                f"window.hypr-ocr-translate, window.hypr-ocr-translate > .st-body "
                f"{{ border-radius: {radius}px; }}")
        else:
            self.corner_css.load_from_string("")
        log.info("Window corner radius: %s", radius)

    def hide(self) -> None:
        self._count_vocab_now()
        self._close()

    def _close(self) -> None:
        if not self.win.get_visible():
            return
        if self.compact_area is None:  # the compact popup's place is never remembered
            self._remember_geometry()
        self._save_state()
        self.win.set_visible(False)
        self._leave_compact()

    def _remember_geometry(self) -> None:
        """Read where Hyprland has the window (the user may have moved it)."""
        if not self.win.get_visible():
            return
        info = self._window_info()
        if info is None:
            return
        position = hypr.monitor_local_position(info)
        if position is not None:
            self.x, self.y = position
        try:
            self.width, self.height = (int(v) for v in info["size"])
        except (KeyError, TypeError, ValueError):
            pass

    def _save_state(self) -> None:
        if self.compact_area is None:  # in the compact popup it fits the text instead
            self.input_height = self.split.get_position()  # where the divider was dragged
        config.save_state({"x": self.x, "y": self.y, "width": self.width,
                           "height": self.height, "input_height": self.input_height,
                           "direction": self.direction, "theme": self.theme_id})

    # ---------------------------------------------------------- compact popup

    def _leave_compact(self) -> None:
        """Back to the normal window's layout, for its next opening."""
        if self.compact_area is None:
            return
        self.click_watch.stop()
        for timer in (self.refit_timer, self.roll_timer):
            if timer:
                GLib.source_remove(timer)
        self.refit_timer = self.roll_timer = 0
        self.compact_area = self.compact_placed = self.compact_side = None
        self.result_clip.set_clipping(False)
        self.source_scroller.set_min_content_height(SOURCE_MIN_HEIGHT)
        self.target_scroller.set_min_content_height(TARGET_MIN_HEIGHT)
        self.split.set_position(self.input_height)

    def _show_compact(self) -> None:
        """Open the compact popup beside the selected area, with only the
        input showing; the result rolls down below it (see _refit_compact)."""
        if self.compact_area is None or self.win.get_visible():
            return
        self._match_window_corners()  # (its CSS changes no sizes)
        self.result_clip.set_clipping(True)
        monitor, (x, y, width, height) = self._compact_placement(self.width, opening=True)
        mon_x, mon_y, _, _ = (hypr.monitor_box(monitor) if monitor is not None else None
                              ) or (0, 0, 0, 0)
        # Hyprland's own animations would stretch the text while it grows.
        if monitor is not None and hypr.place_next_window(
                POPUP_RULE, CLASS_REGEX, round(x - mon_x), round(y - mon_y),
                width, height, monitor.get("name"), no_anim=True):
            self.compact_placed = (x, y, width, height)
        else:
            log.warning("Could not set the popup placement rule")
        self.win.set_default_size(width, height)
        self._focus_input()  # before mapping, so GTK does not pick the first button
        self.win.set_visible(True)
        if not self.click_watch.start():
            log.warning("Could not watch for clicks outside the popup")
        if self.compact_placed is not None:
            # Check it got that place and size (another rule may have changed
            # them), and roll down a result that is already there.
            self.compact_checked = False
            self.refit_timer = GLib.timeout_add(FIRST_FIT_DELAY_MS, self._refit_compact)

    def _compact_placement(self, width: int, opening: bool = False
                           ) -> tuple[hypr.Monitor | None, placement.Rect]:
        """The monitor and the popup's x, y, width, height (layout coordinates)
        beside the selected area, with the result, or without it when
        `opening`. Also fits the layout to that size.

        It is placed for the height it will have with its result, and grows
        down into that place: the input stays where it is while the result
        rolls out below it. While a translation is on its way, that height is
        a guess: a result about as tall as the input.
        """
        area = self.compact_area or (0, 0, 0, 0)
        x, y, w, h = area
        monitor = hypr.monitor_at(x + w / 2, y + h / 2)
        usable = hypr.usable_box(monitor) if monitor is not None else None
        if monitor is None or usable is None:
            input_only, full = self._fit_compact_layout(width, 400)
            return None, (0, 0, width, input_only if opening else full)
        gap = COMPACT_GAP + hypr.border_size()  # the border is drawn outside the size
        bounds = (usable[0] + gap, usable[1] + gap, usable[2] - 2 * gap, usable[3] - 2 * gap)
        width = max(1, min(width, bounds[2]))
        input_only, full = self._fit_compact_layout(width, round(bounds[3] * COMPACT_TEXT_SHARE))
        if full == input_only and self.translating:
            # The result takes about the input's height, and the status line
            # ("Translating…") goes away when it comes.
            full_later = input_only + self.source_box.measure(Gtk.Orientation.VERTICAL, -1)[0]
            if self.status.get_visible():
                full_later -= self.status.measure(Gtk.Orientation.VERTICAL, width)[0] + BODY_SPACING
        else:
            full_later = full
        if opening:
            self.compact_side = None
        left, top, self.compact_side = placement.beside(
            area, (width, min(full_later, bounds[3])), bounds, gap, prefer=self.compact_side)
        return monitor, (left, top, width, min(input_only if opening else full, bounds[3]))

    def _fit_compact_layout(self, width: int, max_text_height: int) -> tuple[int, int]:
        """Give each text box the height of its text (one line when empty, at
        most max_text_height). Returns the window heights at this width with
        only the input showing and with the result too (the same while there
        is no result); neither leaves empty space.

        A text view knows its text's height only after it has been shown, so
        the text is measured with Pango, in the view's own font, at the width
        the view gets: from its current size, or, while the window is hidden,
        from laying the window out at this width.
        """
        if not self.win.get_visible():
            self.win.measure(Gtk.Orientation.HORIZONTAL, -1)  # GTK wants a measure first
            self.win.allocate(width, self.win.measure(Gtk.Orientation.VERTICAL, width)[0], -1, None)
        for view, scroller in ((self.source_view, self.source_scroller),
                               (self.target_view, self.target_scroller)):
            layout = view.create_pango_layout(self._get_text(view))
            text_width = view.get_width() - view.get_left_margin() - view.get_right_margin()
            layout.set_width(max(1, text_width) * Pango.SCALE)
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            text_height = (layout.get_pixel_size()[1]
                           + view.get_top_margin() + view.get_bottom_margin())
            scroller.set_min_content_height(min(text_height, max_text_height))
        self.split.set_position(self.source_box.measure(Gtk.Orientation.VERTICAL, -1)[0])
        input_only = self.win.measure(Gtk.Orientation.VERTICAL, width)[0]  # the result clipped away
        if not self._get_text(self.target_view).strip():
            return input_only, input_only
        return input_only, input_only + self.target_box.measure(Gtk.Orientation.VERTICAL, -1)[0]

    def _queue_refit(self, *_args: object) -> None:
        if self.compact_placed is not None and self.win.get_visible() and not self.refit_timer:
            self.refit_timer = GLib.timeout_add(REFIT_DELAY_MS, self._refit_compact)

    def _refit_compact(self) -> bool:
        """Grow or shrink the open popup to its texts, still beside the area."""
        self.refit_timer = 0
        placed = self.compact_placed
        if placed is None or not self.win.get_visible():
            return GLib.SOURCE_REMOVE
        if self.source_view.get_width() <= 0:  # not laid out yet
            self._queue_refit()
            return GLib.SOURCE_REMOVE
        info = self._window_info()
        try:
            now = tuple(int(v) for v in (*info["at"], *info["size"])) if info else ()
        except (KeyError, TypeError, ValueError):
            now = ()
        if len(now) != 4:
            self._stop_compact_fitting()  # Hyprland can't say where it is
            return GLib.SOURCE_REMOVE
        if self.compact_checked and any(abs(a - b) > 2 for a, b in zip(now, placed)):
            # The user moved or resized it: from now on it keeps what they gave it.
            log.info("Popup moved by the user; no more fitting")
            self._stop_compact_fitting()
            return GLib.SOURCE_REMOVE
        self.compact_checked = True
        _, fitted = self._compact_placement(placed[2])
        if fitted != now:
            self._roll_to((now[0], now[1], now[2], now[3]), fitted)
        return GLib.SOURCE_REMOVE

    def _stop_compact_fitting(self) -> None:
        if self.roll_timer:
            GLib.source_remove(self.roll_timer)
            self.roll_timer = 0
        self.compact_placed = None

    def _roll_to(self, start: placement.Rect, end: placement.Rect) -> None:
        """Move the popup from start to end smoothly. It must be done step by
        step through Hyprland: a floating window can't resize itself. A new
        target while moving continues from where it is."""
        self.roll_from, self.roll_to = start, end
        self.roll_start = GLib.get_monotonic_time()
        if not self.roll_timer:
            self.roll_timer = GLib.timeout_add(ROLL_STEP_MS, self._roll_step)

    def _roll_step(self) -> bool:
        progress = min(1.0, (GLib.get_monotonic_time() - self.roll_start) / (ROLL_MS * 1000))
        eased = 1 - (1 - progress) ** 3  # fast at first, gently into place
        rect = tuple(round(a + (b - a) * eased) for a, b in zip(self.roll_from, self.roll_to))
        if rect != self.compact_placed:
            if not hypr.set_window_geometry(os.getpid(), *rect):
                log.warning("Could not resize the popup")
                self.roll_timer = 0
                self._stop_compact_fitting()
                return GLib.SOURCE_REMOVE
            self.compact_placed = (rect[0], rect[1], rect[2], rect[3])
        if progress >= 1:
            self.roll_timer = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _on_click_outside(self) -> bool:
        """A mouse button went down outside the popup: close it, unless the
        click is on one of its own menus, which can reach past its edge."""
        if self.compact_area is None or not self.win.get_visible():
            return GLib.SOURCE_REMOVE
        seat = self.win.get_display().get_default_seat()
        pointer = seat.get_pointer() if seat is not None else None
        if pointer is not None and pointer.get_surface_at_position()[0] is not None:
            return GLib.SOURCE_REMOVE  # the pointer is on a surface of this app
        log.info("Click outside the popup: hiding")
        self.hide()
        return GLib.SOURCE_REMOVE

    # ----------------------------------------------------------------- texts

    def _set_status(self, text: str, error: bool = False) -> None:
        """Show a message under the texts; "" hides the line, so it takes no space."""
        self.status.set_text(text)
        self.status.set_visible(bool(text))
        if error:
            self.status.add_css_class("st-error")
        else:
            self.status.remove_css_class("st-error")

    @staticmethod
    def _get_text(view: Gtk.TextView) -> str:
        buffer = view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def _set_source_text(self, text: str) -> None:
        """Change the top text without starting the typing timer."""
        self.updating_text = True
        try:
            self.source_view.get_buffer().set_text(text)
        finally:
            self.updating_text = False

    def _set_result(self, text: str, translates: tuple[str, str] | None) -> None:
        """Fill the result box; `translates` is the (direction, input) it translates."""
        self.target_view.get_buffer().set_text(text)
        self.result_for = translates if text.strip() else None

    def _update_direction_labels(self) -> None:
        source, target = DIRECTIONS[self.direction]
        self.direction_button.set_label(f"{source} → {target}")
        self.source_caption.set_text(LANGUAGE_NAMES[source])
        self.target_caption.set_text(LANGUAGE_NAMES[target])

    def swap_direction(self, *_args: object) -> None:
        """Switch the languages: the translation moves up into the input and is
        translated into the other language. Without a translation of the
        current input (still typing, or it failed), the input itself stays and
        is translated the other way."""
        source_text = self._get_text(self.source_view)
        target_text = self._get_text(self.target_view)
        has_result = self.result_for == (self.direction, source_text.strip())
        self.direction = "en-de" if self.direction == "de-en" else "de-en"
        self._update_direction_labels()
        self._save_state()
        if has_result:
            self._set_source_text(target_text)
            # The old input shows until the new translation replaces it, and a
            # quick second switch puts both texts back where they were.
            self._set_result(source_text, (self.direction, target_text.strip()))
        else:
            self._set_result("", None)  # for an older input, or in the wrong language
        self.request_id += 1  # a reply still on its way is for the old direction
        self.last_request = None  # send even if this text was sent before
        self._drop_vocab_candidate()
        # Wait a moment, so quick repeated switches send only the last direction.
        self._translate_later(SWITCH_TRANSLATE_DELAY_MS)

    def copy_translation(self, *_args: object) -> None:
        text = self._get_text(self.target_view).strip()
        if not text:
            self._set_status("Nothing to copy yet")
            return
        try:
            # wl-copy stays in the background to serve the clipboard, so its
            # output must not be captured or run() would wait for it.
            subprocess.run(["wl-copy"], input=text.encode(), stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3, check=True)
            self._set_status("Translation copied to the clipboard")
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("Copy failed: %s", exc)
            self._set_status("Copy failed: is wl-clipboard installed?", error=True)

    # ------------------------------------------------------- screen capture

    def start_capture(self) -> None:
        if self.busy:
            return
        self.busy = True
        source, _ = DIRECTIONS[self.direction]
        cfg, _ = config.load_config()
        threading.Thread(target=self._capture_worker, args=(capture.OCR_LANG[source], cfg),
                         name="capture", daemon=True).start()

    def _capture_worker(self, lang: str, cfg: config.Config) -> None:
        try:
            shot = capture.grab_screen()
            region = capture.select_region()
            if region is None:
                GLib.idle_add(self._capture_finished, None, None)
                return
            image = capture.crop(shot, region)
            del shot
            GLib.idle_add(self._capture_selected, region)
            text = capture.recognize(image, lang, cfg.ocr_scale, cfg.ocr_psm, cfg.tessdata_dir)
            GLib.idle_add(self._capture_finished, text, None)
        except capture.CaptureError as exc:
            GLib.idle_add(self._capture_finished, None, str(exc))
        except Exception:
            log.exception("Capture failed")
            GLib.idle_add(self._capture_finished, None,
                          f"Something went wrong, see {config.display_path(config.LOG_FILE)}")

    def _capture_selected(self, area: placement.Rect) -> bool:
        if self.win.get_visible() and self.compact_area is None and self._on_active_workspace():
            # Open here already: the text goes into it, like typed text.
            self.show()
            self._set_status("Reading text…")
        else:
            # A compact popup opens beside the area once the text is read; the
            # translation rolls down when it comes. (One still open is replaced.)
            self._close()
            self.compact_area = area
        return GLib.SOURCE_REMOVE

    def _capture_finished(self, text: str | None, error: str | None) -> bool:
        self.busy = False
        if text is None and error is None:  # selection cancelled with Escape
            return GLib.SOURCE_REMOVE
        compact = self.compact_area is not None and not self.win.get_visible()
        if not compact:
            self.show()
        if error or text is None or not text.strip():
            if compact:  # the texts of an earlier translation don't belong beside this area
                self._set_source_text("")
                self._set_result("", None)
            self._set_status(error or "No text found in that area. Try selecting it more tightly",
                             error=True)
            if compact:
                self._show_compact()
            return GLib.SOURCE_REMOVE
        self._set_source_text(text)
        if self.result_for == (self.direction, text.strip()):
            self._set_status("")  # the same text again: its translation is still there
        else:
            self._set_result("", None)
            # Even if this text was sent last: its translation is gone now.
            self.translate_source(force=True)
        if compact:
            self._show_compact()
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------ translation

    def _cancel_pending_translation(self) -> None:
        if self.pending_translation:
            GLib.source_remove(self.pending_translation)
            self.pending_translation = 0

    def _on_source_changed(self, _buffer: Gtk.TextBuffer) -> None:
        """Typing: translate once there has been a pause."""
        if self.updating_text:
            return
        self._drop_vocab_candidate()  # the text is still changing
        self._translate_later(AUTO_TRANSLATE_DELAY_MS)

    def _translate_later(self, delay_ms: int) -> None:
        """Translate once nothing has changed for delay_ms; each call restarts the wait."""
        self._cancel_pending_translation()
        self.pending_translation = GLib.timeout_add(delay_ms, self._translate_after_pause)

    def _translate_after_pause(self) -> bool:
        self.pending_translation = 0
        self.translate_source()
        return GLib.SOURCE_REMOVE

    def translate_source(self, force: bool = False) -> None:
        self._cancel_pending_translation()
        text = self._get_text(self.source_view).strip()
        if not text:
            self.request_id += 1
            self.translating = False
            self.last_request = None
            self.vocab_last = None  # cleared: the next text is a new encounter, even if the same
            self._drop_vocab_candidate()
            self._set_result("", None)
            self._set_status("")
            return
        if not force and self.last_request == (self.direction, text):
            return  # unchanged since the last translation; save the quota
        self.last_request = (self.direction, text)
        self.request_id += 1
        self._drop_vocab_candidate()  # replaced by this request
        source, target = DIRECTIONS[self.direction]
        self.translating = True
        self._set_status("Translating…")
        threading.Thread(target=self._translate_worker,
                         args=(self.request_id, text, source, target),
                         name="translate", daemon=True).start()

    def _translate_worker(self, request_id: int, text: str, source: str, target: str) -> None:
        # Re-read the config so a new key or a switch of service works at once.
        cfg, cfg_error = config.load_config()
        try:
            result = translators.translate(cfg, text, source, target)
            log.info("Translated %d characters with %s", len(text),
                     translators.display_name(cfg.translator))
            GLib.idle_add(self._translation_done, request_id, result, cfg_error, source, text)
        except translators.TranslationError as exc:
            GLib.idle_add(self._translation_done, request_id, None, str(exc), source, text)
        except Exception:
            log.exception("Translation failed")
            GLib.idle_add(self._translation_done, request_id, None,
                          f"Something went wrong, see {config.display_path(config.LOG_FILE)}",
                          source, text)

    def _translation_done(self, request_id: int, result: str | None,
                          error: str | None, source: str, text: str) -> bool:
        if request_id != self.request_id:
            return GLib.SOURCE_REMOVE
        self.translating = False
        if result is None:
            self.last_request = None  # let the next change (or Ctrl+Enter) retry
            self._set_result("", None)  # an older translation would not match
            self._set_status(error or "Translation failed", error=True)
            return GLib.SOURCE_REMOVE
        # The reply is current, so the direction has not changed since sending.
        self._set_result(result, (self.direction, text))
        if error:  # e.g. a mistake in config.toml; the translation itself worked
            self._set_status(error, error=True)
        else:
            self._set_status("")
        german, english = (text, result) if source == "DE" else (result, text)
        self._drop_vocab_candidate()
        self.vocab_candidate = (german, english)
        self.vocab_timer = GLib.timeout_add(VOCAB_SETTLE_MS, self._count_vocab_now)
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------- vocabulary

    def _drop_vocab_candidate(self) -> None:
        if self.vocab_timer:
            GLib.source_remove(self.vocab_timer)
            self.vocab_timer = 0
        self.vocab_candidate = None

    def _count_vocab_now(self) -> bool:
        """Hand the settled translation to the vocabulary (off the GTK thread:
        it may translate the word's dictionary form and talk to Anki)."""
        candidate = self.vocab_candidate
        self.vocab_timer = 0
        self.vocab_candidate = None
        if candidate is None:
            return GLib.SOURCE_REMOVE
        german, english = candidate
        key = " ".join(german.split()).casefold()
        if key == self.vocab_last:  # the same text again (Ctrl+Enter, or swapped back)
            return GLib.SOURCE_REMOVE
        self.vocab_last = key
        threading.Thread(target=self._vocab_worker, args=(self.request_id, german, english),
                         name="vocab", daemon=True).start()
        return GLib.SOURCE_REMOVE

    def _vocab_worker(self, request_id: int, german: str, english: str) -> None:
        try:
            news = vocab.record(german, english)
        except Exception:
            log.exception("Vocabulary failed")
            return
        if news:
            GLib.idle_add(self._show_vocab_news, request_id, news)

    def _show_vocab_news(self, request_id: int, news: str) -> bool:
        if request_id == self.request_id:  # don't cover up a newer translation's status
            self._set_status(news)
        return GLib.SOURCE_REMOVE
