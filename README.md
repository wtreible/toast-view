# toastview

A two-pane terminal file browser. Left pane shows a color-coded, icon-tagged file grid. Right pane shows a live preview and metadata for the hovered file.

---

## Preview

```
 ~/Projects/myapp
▸ src/          ▸ assets/        ▸ tests/         │ # README.md
▸ node_modules/ ▸ dist/          ▸ .github/        │ ────────────────────────
# index.ts      # server.ts      d config.json     │ # README.md
d package.json  d tsconfig.json  ¶ LICENSE         │ ────────────────────────
¶ .gitignore    ¶ Dockerfile     ★ run.sh           │   type    text
                                                   │   size    4.2 K
                                                   │   perms   rw-r--r--
                                                   │   owner   user:staff
                                                   │   links   1
                                                   │   inode   48291043
                                                   │   mtime   2026-03-12 09:41
 6/18  ↑↓/jk:row  ←h/BS:up  →l/↵:enter  .:hidden  g/G:top/bot  q:quit
```

Image preview with chafa:

```
 ~/Pictures/wallpapers
◉ city-night.png   ◉ mountain.jpg    ◉ abstract.webp   │ ◉ city-night.png
◉ ocean-dawn.jpg   ◉ forest-mist.png ◉ neon-grid.avif  │ ────────────────────────
◉ desert-dusk.png  ◉ aurora.heic                        │ ▀▀▀███▓▓▒░░▒▓███▀▀
                                                        │ ░░▒▒▓▓████████▓▒░░░
                                                        │ ████▓▓░░▒▒▓▓████▀▀▀
                                                        │ ▒▒░░▓▓████▓▒░▒▓████
                                                        │ ▀▀████▓▒░░░▒▓██▀▀▀▀
                                                        │ ░░▒▓█████████▓▒░░▒▒░
                                                        │ ████▓▒░▒▓████████▓▒
                                                        │   type    image
                                                        │   size    3.8 M
                                                        │   perms   rw-r--r--
                                                        │   owner   user:staff
                                                        │   links   1
                                                        │   inode   50129371
                                                        │   mtime   2026-01-04 18:22
 1/9   ↑↓/jk:row  ←h/BS:up  →l/↵:enter  .:hidden  g/G:top/bot  q:quit
```

---

## Color legend

| Color   | Type                                            |
|---------|-------------------------------------------------|
| Bold blue    | Directories                                |
| Magenta      | Images (jpg, png, svg, psd, heic…)         |
| Red          | Video (mp4, mkv, mov…)                     |
| Cyan         | Audio (mp3, flac, ogg…)                    |
| Green        | Code (py, js, ts, rs, go, sh, c, cpp…)     |
| Yellow       | Data (json, yaml, toml, csv, sql…)         |
| White        | Text (md, txt, log, readme, dockerfile…)   |
| Orange/Red   | Archives (zip, tar, deb, dmg…)             |
| Green        | Executables                                |
| White        | Symlinks (metadata shows `→ target`)       |

All colors are fully configurable in `config.yaml`.

---

## Features

- **Two-pane layout** — file grid left, preview + metadata right
- **Auto grid columns** — fills the left pane based on the longest filename
- **Live preview, above metadata**
  - Text / code / data → `head`-style content
  - Images → [`chafa`](https://hpjansson.org/chafa/) with full ANSI color (256-color and 24-bit mapped to curses color pairs)
  - Directories → nested listing
  - Binary files → type notice
- **Background prefetch** — on entering a directory, all previews are queued in a thread pool (images first, then text). Fast cache hits from the moment you hover.
- **LRU preview cache** — configurable max size; least-recently-used entries evicted automatically
- **Full ANSI renderer** — chafa's SGR escape sequences are parsed and mapped to curses color pairs; non-color sequences (cursor-hide, erase, etc.) are stripped cleanly
- **Symlink support** — links show `→ target` in metadata
- **YAML config** — colors, icons, cache size, prefetch workers, key bindings

---

## Requirements

| Dependency | Required | Purpose |
|------------|----------|---------|
| Python 3.9+ | ✓ | runtime |
| `chafa` | **required for image preview** | renders images in the terminal |
| `pyyaml` | optional | reads `config.yaml` (falls back to defaults without it) |
| Nerd Font | optional | file-type glyphs (set `icons: nerd` in config) |

**Install chafa:**
```bash
brew install chafa      # macOS
apt  install chafa      # Debian / Ubuntu
```

**Install pyyaml:**
```bash
pip install pyyaml
```

---

## Usage

```bash
python3 toastview.py            # open current directory
python3 toastview.py ~/Pictures # open a specific directory
python3 toastview.py --help     # show help + shell wrapper snippet
```

---

## Default key bindings

| Key                           | Action                      |
|-------------------------------|-----------------------------|
| `↑` `↓` / `j` `k`            | Move cursor (by grid row)   |
| `←` `h` `Backspace`           | Go to parent directory      |
| `→` `l` `Enter`               | Enter directory             |
| `.`                           | Toggle hidden files         |
| `g` / `Home`                  | Jump to top                 |
| `G` / `End`                   | Jump to bottom              |
| `q` `Q` `Esc`                 | Quit                        |

All bindings are customisable in `config.yaml` — see the `keys:` section.

---

## Configuration

Config is loaded from the first of these paths that exists:

1. `~/.config/toastview/config.yaml` — user-level
2. `<script directory>/config.yaml` — project-level

A full annotated `config.yaml` is included in this repository. Key sections:

```yaml
icons: unicode       # unicode | nerd | ascii

show_hidden: false
grid_cols: 0         # 0 = auto

cache:
  max_entries: 40
  workers: 3         # background prefetch threads (images queued first)

chafa:
  path: chafa        # path/name of chafa binary

colors:
  dir: blue
  image: magenta
  archive: 208       # 256-color orange
  header_fg: black
  header_bg: cyan
  # … see config.yaml for all keys

keys:
  quit:          ['q', 'Q', 'esc']
  move_up:       ['up', 'k']
  move_down:     ['down', 'j']
  go_parent:     ['left', 'h', 'backspace']
  enter:         ['right', 'l', 'enter']
  jump_top:      ['home', 'g']
  jump_bottom:   ['end', 'G']
  toggle_hidden: ['.']
```

Named special keys: `up` `down` `left` `right` `enter` `backspace` `home` `end` `esc`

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
# toast-view
