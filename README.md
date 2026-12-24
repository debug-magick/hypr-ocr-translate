# hypr-ocr-translate

A small popup for Hyprland that reads text from the screen and translates it
between German and English with DeepL or Google Translate. The text is read
with OCR (text recognition, done by Tesseract), so it works on anything you can
see, such as game chat and quest text.

The popup is an ordinary window that floats, so opening it never makes
Hyprland rearrange your other windows. Otherwise it behaves like any window:
move it with **Super+drag**, resize it with **Super+right-drag**, and it stays
on the workspace where you opened it. It reopens where you left it, at the
size you gave it, also after a restart. Opening it on another workspace brings
it to that one.

**Super+Y** opens it differently: as a compact popup right beside the text you
selected, only as tall as the two texts need. It opens with the text it read
as soon as that is done, and the translation slides out from under it when it
comes, while the text it read stays where it is. It goes above the selection;
when there is no room there (a selection at the top of the screen), it goes on
the side of the selection that faces the middle of the screen. A click
anywhere outside it closes it. If the window is already open on this
workspace, the text goes into it instead, as before. The compact popup never
changes where the normal window opens or its size.

The German text is translated half a second after you stop typing; there is no
Translate button.

## One-time setup

The app needs Hyprland with the Lua config, because it places its window
through Hyprland's Lua socket.

1. Install the packages (Arch):

   ```sh
   sudo pacman -S --needed python python-gobject gtk4 python-pillow \
       tesseract tesseract-data-deu tesseract-data-eng grim slurp wl-clipboard
   ```

   For the [vocabulary cards](#vocabulary-and-anki-cards), optionally also
   `anki` and `python-simplemma` (AUR).

   `tesseract-data-deu` and `tesseract-data-eng` let Tesseract read German
   and English text. Python 3.11 or newer is needed.

2. Make the `hypr-ocr-translate` command available. From the project folder:

   ```sh
   ln -s "$PWD/hypr-ocr-translate" ~/.local/bin/hypr-ocr-translate
   ```

3. Get a DeepL API key at <https://www.deepl.com/your-account/keys>. The free
   plan allows 500,000 characters a month. Put the key in
   `~/.config/hypr-ocr-translate/config.toml` (the file is created the first
   time the app starts):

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

4. Add the keys and the float rule to your Hyprland config, for example
   `~/.config/hypr/custom.lua`:

   ```lua
   hl.bind("SUPER + Y", hl.dsp.exec_cmd("~/.local/bin/hypr-ocr-translate capture"),
       { description = "hypr-ocr-translate: translate text on screen" })
   hl.bind("SUPER + SHIFT + Y", hl.dsp.exec_cmd("~/.local/bin/hypr-ocr-translate toggle"),
       { description = "hypr-ocr-translate: show or hide" })
   -- Float it so opening it never re-tiles other windows.
   hl.window_rule({
       name = "hypr-ocr-translate",
       match = { class = "^(dev\\.local\\.HyprOcrTranslate)$" },
       float = true,
   })
   ```

The first key press starts the app (about half a second); after that it stays
in the background and responds instantly.

## Using the popup

| Control | What it does |
|---|---|
| **Super+Y** | Select an area of the screen; its text is read and translated in a compact popup beside it (or in the window, if that is open) |
| Click outside the compact popup | Close it |
| **Super+Shift+Y** | Show or hide the popup |
| **Super+drag** / **Super+right-drag** | Move / resize, like any window |
| **DE → EN** | Switch direction; the translation moves up into the input and is translated into the other language |
| **Select** (⛶ icon) | Same as Super+Y |
| **Copy** (copy icon) | Copy the translation, e.g. to paste into WoW chat |
| Hide button, **Esc** or **Super+Q** | Hide (Super+Shift+Y brings it back) |
| **Ctrl+Enter** | Translate now instead of waiting half a second |

The top text box is editable: fix a misread word, or type your own text, and
the translation follows after a short pause. To answer someone in German,
switch to **EN → DE**, type your English message, then press **Copy**.

## Vocabulary and Anki cards

The app can count the German words you translate and turn the ones you keep
looking up into Anki cards, with English on the front and German on the back.
It is off until you set `vocab = true` in the config.

- Only a single word or a two-word phrase is counted (`sicher`, `guten Morgen`).
  Longer text is a sentence, not vocabulary, and is ignored. So is text with
  digits. Both directions count: in EN → DE the German side is the result.
- A translation counts once the text has stayed unchanged for 2.5 seconds, or
  when you hide the popup, so pausing in the middle of typing a word does not
  count the half you typed. Translating the same text again with Ctrl+Enter
  does not count twice.
- Counting ignores upper and lower case. With `python-simplemma` installed
  (AUR), every form of a word adds to the same count, under its dictionary
  form: `sicheren`, `Sichere` and `sicher` all count as `sicher`, `Häuser` as
  `Haus`. If the word you translated was in another form, its card gets the
  dictionary form, translated once more (one extra short request).
- When a word reaches `vocab_threshold` translations, it becomes a card once,
  and the status line says so.

**Straight into a deck:** cards go directly into `anki_deck` (created if
needed) through [AnkiConnect](https://ankiweb.net/shared/info/2055492159), an
Anki add-on. In Anki: *Tools → Add-ons → Get Add-ons…*, code `2055492159`,
then restart Anki. Anki only has to be running in the background; you never
open the import screen. If it is not running, new cards wait and are added
the next time a card is made or you run `hypr-ocr-translate vocab`. Cards get
the tag `hypr-ocr-translate`. A card whose English is already in the deck is
not added twice.

Every card is also written to `~/.local/share/hypr-ocr-translate/cards.tsv`,
which Anki can import (*File → Import*). The counts are in `vocab.json` in
the same folder (`"counts": {"sicher": 2, "gemein": 1}`).

`hypr-ocr-translate vocab` lists every counted word with its count, marks the
ones that have a card, and sends waiting cards to Anki.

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
Marcellus and Cinzel come with the app (`hypr_ocr_translate/themes/fonts/`,
SIL Open Font License) and are loaded for this app only, not installed.
Fonts you put in `~/.config/hypr-ocr-translate/themes/fonts/` are loaded too
(restart to pick them up).

**Your own themes:** Theme → *Your own themes…* opens
`~/.config/hypr-ocr-translate/themes/` (with a README explaining which parts
can be styled). Every `.css` file there shows up in the menu. Start from a copy
of a built-in theme in `hypr_ocr_translate/themes/`, and put
`/* name: My Theme */` on the first line to name it. After editing, pick the
theme again to reload it. Text size always comes from `font_size`.

## Settings

`~/.config/hypr-ocr-translate/config.toml` (created on first start):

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
| `vocab` | `false` | Count translated German words and make Anki cards (see above) |
| `vocab_threshold` | `3` | How many translations make a word a card |
| `anki_deck` | `"German"` | Deck the cards go into; `"Parent::Child"` for a sub-deck |
| `anki_note_type` | `"Basic"` | Note type of the cards: first field front (English), second back (German) |
| `anki_connect_url` | `"http://127.0.0.1:8765"` | Where AnkiConnect listens |

To restart, run `hypr-ocr-translate quit`; the next key press starts it again.

## How it works

1. `grim` takes a screenshot of the whole screen first, so the selection
   overlay is not in it.
2. `slurp` lets you choose the area, which is cut out of that screenshot.
3. The image is enlarged and cleaned up (light text on dark backgrounds is
   separated from its outline), then read by `tesseract`.
4. Wrapped lines are joined back into sentences; chat lines starting with `[`
   stay separate.
5. The text goes to the service chosen by `translator`: DeepL or Google.

The popup is a plain GTK 4 window with the class `dev.local.HyprOcrTranslate`.
The float rule from the setup makes it float. When the window is hidden, the
app asks Hyprland where it is and how big it is, then closes it. Just before
opening it again, the app adds a window rule at run time (through Hyprland's
Lua socket, like `hyprctl repl`) that opens it at that place and size.
Key presses run `hypr-ocr-translate capture|toggle`, which hands the command
to the running app over a Unix socket in `$XDG_RUNTIME_DIR`.

The compact popup has a window rule of its own, with a place worked out from
the selection and its monitor, leaving out the space bars keep free. Its height
is measured from its texts before it opens. When its texts change while it is
open (the translation comes, or you type), the app resizes it through Hyprland
in small steps, since a floating window can't resize itself. Until the popup
has grown, the result is pushed up under the input, so it slides out from
under it. The popup is placed for the height it will have with the result (a
result as tall as the input, while the translation is on its way), and grows
down into that place, so the input doesn't move. The rule turns
off Hyprland's animations for the popup, which would stretch the text while it
grows. While it is open, the app adds mouse binds to
Hyprland that let every click through; a click outside the popup sends a
custom event, which the app reads from Hyprland's event socket, and the popup
closes unless the click was on one of its own menus. The binds are removed
when the popup closes.

| File | Contents |
|---|---|
| `hypr-ocr-translate` | The command; starts the app from this folder |
| `hypr_ocr_translate/cli.py` | Passes a command to the running app, or starts it |
| `hypr_ocr_translate/app.py` | The popup window, showing and hiding, auto-translation |
| `hypr_ocr_translate/capture.py` | Screenshot, area selection, OCR, text clean-up |
| `hypr_ocr_translate/translators/` | The translation services: `deepl.py`, `google.py`, shared errors and requests in `base.py`; `__init__.py` picks the one from the config |
| `hypr_ocr_translate/themes.py`, `themes/*.css` | Theme list and the built-in themes |
| `hypr_ocr_translate/ipc.py` | Commands from the key presses |
| `hypr_ocr_translate/hypr.py` | Window, monitor and workspace queries; the placement rules; resizing the popup; clicks outside it |
| `hot/placement.py` | Where the compact popup goes beside the selected area |
| `hypr_ocr_translate/config.py` | Settings and saved position |
| `hot/vocab/` | Word counts and Anki cards: `words.py` decides what counts, `anki.py` talks to AnkiConnect, `__init__.py` keeps the files |

Saved position, size, direction and theme: `~/.local/state/hypr-ocr-translate/state.json`.
Log: `~/.local/state/hypr-ocr-translate/hypr-ocr-translate.log`.
Word counts and cards: `~/.local/share/hypr-ocr-translate/`.

## License

MIT, see [LICENSE](LICENSE). The bundled fonts in `hot/themes/fonts/` are under the SIL Open Font License 1.1.
