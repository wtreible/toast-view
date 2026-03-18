# toastview

A two-pane terminal file browser. Left pane shows a color-coded, icon-tagged file grid. Right pane shows a live preview and metadata for the hovered file.

---

## Preview

```
 ~/Projects/myapp
▸ src/           ▸ assets/        ▸ tests/         │ # README.md
▸ node_modules/  ▸ dist/          ▸ .github/        │ ────────────────────────
# index.ts       # server.ts      d config.json     │ A short project readme
d package.json   d tsconfig.json  ¶ LICENSE         │ with some text content.
¶ .gitignore     ¶ Dockerfile     ★ run.sh           │ ────────────────────────
                                                    │   type    text
                                                    │   size    4.2 K
                                                    │   perms   rw-r--r--
                                                    │   owner   user:staff
                                                    │   links   1
                                                    │   inode   48291043
                                                    │   mtime   2026-03-12 09:41
 6/18  ↑↓/jk:row  ←h/BS:up  →l/↵:enter  f:filter  g/G:top/bot  q:quit
```

Image preview with chafa:

```
 ~/Pictures/wallpapers
◉ city-night.png   ◉ mountain.jpg     ◉ abstract.webp    │ ◉ city-night.png
◉ ocean-dawn.jpg   ◉ forest-mist.png  ◉ neon-grid.avif   │ ────────────────────────
◉ desert-dusk.png  ◉ aurora.heic                         │ ▀▀███▓▒░░▒▓███▀▀
                                                         │ ░▒▓█████████▓▒░░
                                                         │ ████▓▒░░▒▓████▀▀
                                                         │ ░▒▓█████████▓▒░░
                                                         │ ████▓▒░░▒▓██████
                                                         │ ────────────────────────
                                                         │   type    image
                                                         │   size    3.8 M
                                                         │   perms   rw-r--r--
                                                         │   owner   user:staff
                                                         │   mtime   2026-01-04 18:22
 1/8   ↑↓/jk:row  ←h/BS:up  →l/↵:enter  f:filter  g/G:top/bot  q:quit
```

---

## Color legend

| Color        | Type                                          |
|--------------|-----------------------------------------------|
| Bold blue    | Directories                                   |
| Magenta      | Images (jpg, png, svg, heic…)                 |
| Red          | Video (mp4, mkv, mov…)                        |
| Cyan         | Audio (mp3, flac, ogg…)                       |
| Green        | Code (py, js, ts, rs, go, sh, c, cpp…)        |
| Yellow       | Data (json, yaml, toml, csv, sql…)            |
| White        | Text (md, txt, log, readme, dockerfile…)      |
| Orange/Red   | Archives (zip, tar, deb, dmg…)                |
| Green        | Executables                                   |
| White        | Symlinks (metadata shows `→ target`)          |

Colors are driven by the active `.vim` theme. Individual roles can be overridden in `config.yaml`.

---

## Features

- **Two-pane layout** — file grid left, preview + metadata right
- **Auto grid columns** — fills the left pane based on the longest filename
- **Live preview, above metadata**
  - Text / code — syntax-highlighted using the active color theme
  - Images — [`chafa`](https://hpjansson.org/chafa/) rendered inline; opens in a GUI viewer on Enter
  - Directories — nested listing
  - Binary files — type notice
- **Background prefetch** — previews queued in a thread pool (images first) on directory entry
- **LRU preview cache** — configurable max size; least-recently-used entries evicted automatically
- **Full ANSI renderer** — chafa SGR sequences parsed and mapped to curses color pairs
- **Vim colorschemes** — load any `.vim` theme from `colors/`; syntax highlighting uses the same palette
- **File filter** — press `f` to live-filter by substring or glob (e.g. `*.py`)
- **Open with** — press Enter on a file to get an editable open-with prompt
- **Symlink support** — links show `→ target` in metadata

---

## Requirements

| Dependency  | Required | Purpose                                              |
|-------------|----------|------------------------------------------------------|
| Python 3.9+ | ✓        | runtime                                              |
| `chafa`     | for images | renders images in the terminal                     |
| `pyyaml`    | optional | reads `config.yaml` (falls back to defaults without it) |
| `pygments`  | optional | syntax highlighting in previews                      |
| Nerd Font   | optional | file-type glyphs (`icons: nerd` in config)           |

**Install chafa:**
```bash
brew install chafa      # macOS
apt  install chafa      # Debian / Ubuntu
```

**Install pyyaml and pygments:**
```bash
pip install pyyaml pygments
```

**Install a Nerd Font** (for `icons: nerd`):

1. Download any font from [nerdfonts.com](https://www.nerdfonts.com/font-downloads) (e.g. *JetBrainsMono Nerd Font*)
2. Install it:
   - **macOS** — double-click the `.ttf`/`.otf` files, or drop them into `~/Library/Fonts/`
   - **Linux** — copy to `~/.local/share/fonts/` then run `fc-cache -fv`
3. Set the font in your terminal emulator, then set `icons: nerd` in `config.yaml`

---

## Usage

```bash
python3 toastview.py            # open current directory
python3 toastview.py ~/Pictures # open a specific directory
python3 toastview.py --help     # show help + shell wrapper snippet
```

---

## Default key bindings

| Key                     | Action                        |
|-------------------------|-------------------------------|
| `↑` `↓` / `j` `k`      | Move cursor                   |
| `←` `h` `Backspace`     | Go to parent directory        |
| `→` `l` `Enter`         | Enter directory / open file   |
| `f`                     | Filter files (substring/glob) |
| `.`                     | Toggle hidden files           |
| `g` / `Home`            | Jump to top                   |
| `G` / `End`             | Jump to bottom                |
| `q` `Q` `Esc`           | Quit                          |

All bindings are customisable in `config.yaml` — see the `keys:` section.

---

## Configuration

Config is loaded from the first of these paths that exists:

1. `~/.config/toastview/config.yaml` — user-level
2. `<script directory>/config.yaml` — project-level

A full annotated `config.yaml` is included in this repository. Key sections:

```yaml
theme: embark        # .vim colorscheme from colors/ (embark, zenburn, …)

icons: unicode       # unicode | nerd | ascii

show_hidden: false
grid_cols: 0         # 0 = auto

cache:
  max_entries: 40
  workers: 3

chafa:
  path: chafa

# Override individual theme colors. Values: a color name or 0-255 integer.
colors:
#  dir:       blue
#  image:     magenta
#  archive:   208       # 256-color orange
#  header_fg: black
#  header_bg: cyan
#  # … see config.yaml for all keys

keys:
  quit:          ['q', 'Q', 'esc']
  move_up:       ['up', 'k']
  move_down:     ['down', 'j']
  go_parent:     ['left', 'h', 'backspace']
  enter:         ['right', 'l', 'enter']
  jump_top:      ['home', 'g']
  jump_bottom:   ['end', 'G']
  toggle_hidden: ['.']
  filter:        ['f']
```

Named special keys: `up` `down` `left` `right` `enter` `backspace` `home` `end` `esc`

### Color themes

Place any `.vim` colorscheme file in `colors/` (next to the script, or in `~/.config/toastview/colors/`), then set `theme: <name>` in `config.yaml`. The parser supports both direct `hi` definitions (e.g. Zenburn) and variable-based `call s:h()` definitions (e.g. Embark).

To override specific roles without changing the theme, uncomment lines under `colors:` in `config.yaml`. These take precedence over the theme.

---

## Shell integration — cd on quit

Add this to `~/.zshrc` or `~/.bashrc` so quitting toastview changes your shell's working directory:

```bash
tv() {
    local tmp=$(mktemp)
    python3 /path/to/toastview.py "$@" --print-cwd "$tmp"
    local dir=$(cat "$tmp" 2>/dev/null)
    rm -f "$tmp"
    [ -n "$dir" ] && cd "$dir"
}
```
