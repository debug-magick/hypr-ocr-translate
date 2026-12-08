# Screen Translator

A small popup for Hyprland that reads text from the screen and translates it
between German and English with DeepL or Google Translate. 

The popup is an ordinary window that floats, so opening it never makes
Hyprland rearrange your other windows. Otherwise it behaves like any window:
move it with **Super+drag**, resize it with **Super+right-drag**, and it stays
on the workspace where you opened it. It reopens where you left it, at the
size you gave it, also after a restart. Pressing Super+Y on another workspace
brings it to that one.

The German text is translated half a second after you stop typing; there is no
Translate button.

## One-time setup

1. Install the German text-recognition data:

   ```sh
   sudo pacman -S tesseract-data-deu
   ```

2. Get a DeepL API key at <https://www.deepl.com/your-account/keys>. The free
   plan allows 500,000 characters a month. Put the key in
   `~/.config/screen-translator/config.toml`:

   ```toml
   deepl_api_key = "your-key:fx"
   ```

   The key is read on every translation, so no restart is needed.

   **Or use Google Translate** (official Cloud Translation API): in a Google
   Cloud project, enable the *Cloud Translation API* (this needs billing set
   up; there is a free monthly allowance), create a key under *APIs &
   Services → Credentials*, and set:

   ```toml
   translator = "google"
   google_api_key = "your-google-key"
   ```

   Switch back any time with `translator = "deepl"`; it applies on the next
   translation. The service is chosen only in the config, not in the window.



The first key press starts the app (about half a second); after that it stays
in the background and responds instantly.

## Using the popup

| Control | What it does |
|---|---|
| **Super+drag** / **Super+right-drag** | Move / resize, like any window |
| **DE → EN** | Switch direction; the two texts swap places |
| **Select** (⛶ icon) | Same as Super+Shift+Y |
| **Copy** (copy icon) | Copy the translation, e.g. to paste into WoW chat |
| Hide button, **Esc** or **Super+Q** | Hide (Super+Y brings it back) |
| **Ctrl+Enter** | Translate now instead of waiting half a second |

The top text box is editable: fix a misread word, or type your own text, and
the translation follows after a short pause. To answer someone in German,
switch to **EN → DE**, type your English message, then press **Copy**.

## Themes

Click **Theme** in the window to switch; the change is immediate and
remembered. Built in:

| Theme | Look |
|---|---|
| **WoW Minimal** | See-through dark backing like the chat and damage meter, gold headings like the quest tracker, cream chat-style text, no frame; made for a light WoW UI |
| **WoW Gold** (default) | Dark game panel, bronze frame, gold headings, red buttons |
| **WoW Parchment** | Quest log: brown text on parchment |
| **WoW Tooltip** | Navy tooltip with a silver frame |
| **Dark** | Plain dark window |
| **Witcher 3** | No frame: warm dark backdrop fading to black, brass rules that fade out at both ends, spaced serif capitals, the game's red selection bar on hover, quest-yellow language switch, white subtitle-style text |
| **Total War: Warhammer III** | Dark metal panel in a double gold frame with a title banner, gold carved capitals, bevelled gunmetal buttons, crimson language switch, translation on a parchment scroll |
| **Drova** | Like the game's dialogue boxes: dark see-through panel in a pixel-art frame of black and copper lines worn to cream in places, headings in a small name tab on a copper rule, cream serif text |

The WoW themes use a Friz Quadrata font for headings and buttons if one is
installed, otherwise Marcellus, a free font in the same carved-letter style;
their text uses Arial Narrow or Nimbus Sans Narrow. The Witcher 3 and
Warhammer III themes use Cinzel, a free font with classical carved capitals.
The Drova theme uses P052, the free Palatino-style font that comes with
Ghostscript (`gsfonts`), or Noto Serif if it is missing.
Marcellus and Cinzel come with the app (`screen_translator/themes/fonts/`,
SIL Open Font License) and are loaded for this app only, not installed.
Fonts you put in `~/.config/screen-translator/themes/fonts/` are loaded too
(restart to pick them up).

**Your own themes:** Theme → *Your own themes…* opens
`~/.config/screen-translator/themes/` (with a README explaining which parts
can be styled). Every `.css` file there shows up in the menu. Start from a copy
of a built-in theme in `screen_translator/themes/`, and put
`/* name: My Theme */` on the first line to name it. After editing, pick the
theme again to reload it. Text size always comes from `font_size`.

``
## Settings

`~/.config/screen-translator/config.toml` (created on first start):

| Setting | Default | Meaning |
|---|---|---|
| `translator` | `"deepl"` | Which service translates: `"deepl"` or `"google"`; applies on the next translation |
| `deepl_api_key` | `""` | Your DeepL key (`DEEPL_AUTH_KEY` env var overrides) |
| `google_api_key` | `""` | Your Google Cloud Translation key (`GOOGLE_TRANSLATE_API_KEY` env var overrides) |
| `english_variant` | `"EN-US"` | DeepL only: `"EN-US"` or `"EN-GB"` |
| `german_formality` | `"default"` | DeepL only: `"prefer_less"` for informal *du*, `"prefer_more"` for *Sie* |
| `width` | `480` | Starting width; after that the size you give the window is kept |
| `font_size` | `14` | Text size in points; restart to apply |
| `buttons` | `["select", "copy", "hide"]` | Which buttons the top row has, in this order; restart to apply |
| `button_style` | `"icon"` | `"text"`, `"icon"` or `"icon+text"`; restart to apply |
| `ocr_scale` | `3` | How much to enlarge the selection before reading it |
| `ocr_psm` | `6` | Tesseract layout mode: 6 one block, 4 a column of lines, 3 automatic |
| `tessdata_dir` | `""` | Custom folder for tesseract language files |

To restart, run `screen-translator quit`; the next Super+Y starts it again.

## How it works

1. `grim` takes a screenshot of the whole screen first, so the selection
   overlay is not in it.
2. `slurp` lets you choose the area, which is cut out of that screenshot.
3. The image is enlarged and cleaned up (light text on dark backgrounds is
   separated from its outline), then read by `tesseract`.
4. Wrapped lines are joined back into sentences; chat lines starting with `[`
   stay separate.
5. The text goes to the service chosen by `translator`: DeepL or Google.

The popup is a plain GTK 4 window with the class `dev.local.ScreenTranslator`.
The rule in `custom.lua` makes it float. When the window is hidden, the app
asks Hyprland where it is and how big it is, then closes it. Just before
opening it again, the app adds a window rule at run time (through Hyprland's
Lua socket, like `hyprctl repl`) that opens it at that place and size.
Key presses run `screen-translator toggle|capture`, which hands the command to
the running app over a Unix socket in `$XDG_RUNTIME_DIR`.

| File | Contents |
|---|---|
| `screen_translator/app.py` | The popup window, showing and hiding, auto-translation |
| `screen_translator/capture.py` | Screenshot, area selection, OCR, text clean-up |
| `screen_translator/translators/` | The translation services: `deepl.py`, `google.py`, shared errors and requests in `base.py`; `__init__.py` picks the one from the config |
| `screen_translator/themes.py`, `themes/*.css` | Theme list and the built-in themes |
| `screen_translator/ipc.py` | Commands from the key presses |
| `screen_translator/hypr.py` | Window, monitor and workspace queries; the placement rule |
| `screen_translator/config.py` | Settings and saved position |

Saved position, size, direction and theme: `~/.local/state/screen-translator/state.json`.
Log: `~/.local/state/screen-translator/screen-translator.log`.

## Requirements

Arch packages: `python` (3.11+), `python-gobject`, `gtk4`, `python-pillow`, `tesseract`, `tesseract-data-deu`, `tesseract-data-eng`,
`grim`, `slurp`, `wl-clipboard`.
