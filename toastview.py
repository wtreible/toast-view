#!/usr/bin/env python3
"""
toastview — two-pane terminal file browser

Navigation:
  ↑ ↓ / j k     move cursor           .     toggle hidden files
  ← / h / BS    go to parent dir      g/G   jump top / bottom
  → / l / ↵     enter directory       q     quit
  Home/End       jump top/bottom

Dependencies:
  chafa      — required for image preview  (brew install chafa / apt install chafa)
  pyyaml     — optional, for config.yaml   (pip install pyyaml)
  Nerd Font  — optional, for icons         (set icons: nerd in config.yaml)

Config file is read from (first found):
  ~/.config/toastview/config.yaml
  <script directory>/config.yaml

Color themes live in colors/<name>.vim (script dir or ~/.config/toastview/colors/).
Set `theme: <name>` in config.yaml to activate.  Bundled themes: zenburn, embark.
"""

import collections
import curses
import fnmatch
import grp
import os
import pwd
import queue
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── Vim theme parser ──────────────────────────────────────────────────────────
# Parsed highlight groups from the active .vim colorscheme file.
# Populated by _load_config(); used for both UI colors and pygments Style.
_VIM_GROUPS: dict = {}

# Maps toastview UI color roles → ordered list of (Vim group, attribute) to try.
# First match wins, allowing fallbacks across themes (e.g. VertSplit vs WinSeparator).
_VIM_ROLE_MAP: dict = {
    "dir":       [("Directory",   "cterm_fg")],
    "image":     [("Special",     "cterm_fg")],
    "video":     [("String",      "cterm_fg")],
    "audio":     [("Number",      "cterm_fg")],
    "code":      [("Comment",     "cterm_fg")],
    "data":      [("Identifier",  "cterm_fg")],
    "text":      [("Normal",      "cterm_fg")],
    "archive":   [("PreCondit",   "cterm_fg"), ("StorageClass", "cterm_fg"), ("PreProc", "cterm_fg")],
    "exec":      [("Function",    "cterm_fg")],
    "default":   [("Normal",      "cterm_fg")],
    "header_fg": [("StatusLine",  "cterm_fg")],
    "header_bg": [("StatusLine",  "cterm_bg")],
    "border":    [("VertSplit",   "cterm_bg"), ("WinSeparator", "cterm_fg")],
    "meta":      [("Identifier",  "cterm_fg")],
}

_HI_RE      = re.compile(r'^\s*hi(?:ghlight)?\s+(\w+)\s+(.*)', re.IGNORECASE)
_ATTR_RE    = re.compile(r'\b(gui(?:fg|bg)|cterm(?:fg|bg))=(\S+)', re.IGNORECASE)
# Embark-style: let s:name = { "gui": "#hex", "cterm": "N", "cterm16": "N" }
_VARDEF_RE  = re.compile(r'let\s+s:(\w+)\s*=\s*\{([^}]+)\}', re.IGNORECASE)
_VARALIAS_RE= re.compile(r'let\s+s:(\w+)\s*=\s*s:(\w+)', re.IGNORECASE)
_VAR_GUI_RE = re.compile(r'"gui"\s*:\s*"(#[0-9a-fA-F]+)"')
_VAR_CTM_RE = re.compile(r'"cterm"\s*:\s*"(\d+)"')
# Embark-style: call s:h("Group", {"fg": s:var, "bg": s:var})
_CALLH_RE   = re.compile(r'call\s+s:h\(\s*"(\w+)"\s*,\s*\{([^}]+)\}\)', re.IGNORECASE)
_FG_VAR_RE  = re.compile(r'"fg"\s*:\s*s:(\w+)')
_BG_VAR_RE  = re.compile(r'"bg"\s*:\s*s:(\w+)')


def _parse_vim_theme(vim_file: Path) -> dict:
    """Parse a Vim colorscheme .vim file.

    Handles two common patterns:
    • Direct `hi GroupName ctermfg=N guifg=#hex …`  (e.g. Zenburn)
    • Variable-based `call s:h("Group", {"fg": s:var})`  (e.g. Embark)

    Returns {GroupName: {fg_hex, bg_hex, cterm_fg, cterm_bg}}.
    When a group is defined multiple times the last definition wins.
    """
    try:
        text = vim_file.read_text(errors="replace")
    except OSError:
        return {}
    lines = text.splitlines()
    groups: dict = {}

    # ── Pattern 1: direct hi lines ────────────────────────────────────────────
    for line in lines:
        line = line.strip()
        if line.startswith('"'):
            continue
        m = _HI_RE.match(line)
        if not m:
            continue
        group, rest = m.group(1), m.group(2)
        entry = dict(groups.get(group, {}))
        for am in _ATTR_RE.finditer(rest):
            key, val = am.group(1).lower(), am.group(2)
            if val.upper() == "NONE":
                continue
            if   key == "guifg":   entry["fg_hex"]  = val
            elif key == "guibg":   entry["bg_hex"]  = val
            elif key == "ctermfg":
                try: entry["cterm_fg"] = int(val)
                except ValueError: pass
            elif key == "ctermbg":
                try: entry["cterm_bg"] = int(val)
                except ValueError: pass
        groups[group] = entry

    # ── Pattern 2: variable-based call s:h() ──────────────────────────────────
    # Step 1 — collect color variable dicts  {varname: {gui: hex, cterm: N}}
    vim_vars: dict = {}
    for line in lines:
        line = line.strip()
        m = _VARDEF_RE.match(line)
        if m:
            name, body = m.group(1), m.group(2)
            entry: dict = {}
            gm = _VAR_GUI_RE.search(body)
            if gm: entry["gui"] = gm.group(1)
            cm = _VAR_CTM_RE.search(body)
            if cm: entry["cterm"] = cm.group(1)
            vim_vars[name] = entry

    # Step 2 — resolve aliases  (let s:bg = s:space1)  up to 5 levels deep
    for _ in range(5):
        for line in lines:
            line = line.strip()
            m = _VARALIAS_RE.match(line)
            if m:
                dst, src = m.group(1), m.group(2)
                if dst not in vim_vars and src in vim_vars:
                    vim_vars[dst] = vim_vars[src]

    # Step 3 — parse call s:h(group, {fg/bg}) and resolve variables
    for line in lines:
        line = line.strip()
        if line.startswith('"'):
            continue
        m = _CALLH_RE.match(line)
        if not m:
            continue
        group, style = m.group(1), m.group(2)
        entry = dict(groups.get(group, {}))
        fg_m = _FG_VAR_RE.search(style)
        if fg_m:
            var = vim_vars.get(fg_m.group(1), {})
            if "gui"   in var: entry["fg_hex"]  = var["gui"]
            if "cterm" in var:
                try: entry["cterm_fg"] = int(var["cterm"])
                except ValueError: pass
        bg_m = _BG_VAR_RE.search(style)
        if bg_m:
            var = vim_vars.get(bg_m.group(1), {})
            if "gui"   in var: entry["bg_hex"]  = var["gui"]
            if "cterm" in var:
                try: entry["cterm_bg"] = int(var["cterm"])
                except ValueError: pass
        if entry:
            groups[group] = entry

    return groups


# ── YAML config ───────────────────────────────────────────────────────────────
_CONFIG_PATHS = [
    Path.home() / ".config" / "toastview" / "config.yaml",
    Path(__file__).parent / "config.yaml",
]

_THEME_PATHS = [
    Path.home() / ".config" / "toastview" / "colors",
    Path(__file__).parent / "colors",
]

def _read_theme_name() -> str:
    """Read just the `theme:` key from config files without requiring pyyaml."""
    for p in _CONFIG_PATHS:
        if p.is_file():
            try:
                with open(p) as f:
                    for line in f:
                        m = re.match(r'^\s*theme\s*:\s*(\w+)', line)
                        if m:
                            return m.group(1)
            except Exception:
                pass
    return ""


def _load_config() -> dict:
    global _VIM_GROUPS
    # Step 1: Load YAML config (requires pyyaml; gracefully skip if missing).
    cfg: dict = {}
    try:
        import yaml
        for p in _CONFIG_PATHS:
            if p.is_file():
                try:
                    with open(p) as f:
                        cfg = yaml.safe_load(f) or {}
                    break
                except Exception:
                    pass
    except ImportError:
        pass  # No pyyaml — theme loading below still works via text scan.

    # Step 2: Determine theme name.  cfg.get() works when pyyaml loaded the
    # config; _read_theme_name() is the fallback when it didn't.
    theme = cfg.get("theme") or _read_theme_name()

    # Step 3: Load theme file (vim parser has no external dependencies).
    if theme:
        for base in _THEME_PATHS:
            vim_path  = base / f"{theme}.vim"
            yaml_path = base / f"{theme}.yaml"
            if vim_path.is_file():
                _VIM_GROUPS = _parse_vim_theme(vim_path)
                colors_from_vim: dict = {}
                for role, candidates in _VIM_ROLE_MAP.items():
                    for group, attr in candidates:
                        val = _VIM_GROUPS.get(group, {}).get(attr)
                        if val is not None:
                            colors_from_vim[role] = val
                            break
                merged = dict(colors_from_vim)
                merged.update(cfg.get("colors") or {})
                cfg["colors"] = merged
                break
            elif yaml_path.is_file():
                try:
                    import yaml as _yaml
                    with open(yaml_path) as f:
                        theme_colors = _yaml.safe_load(f) or {}
                    merged = dict(theme_colors)
                    merged.update(cfg.get("colors") or {})
                    cfg["colors"] = merged
                except Exception:
                    pass
                break
    return cfg

_CFG = _load_config()

def _cfg(dotted_key: str, default):
    """Read a value from the loaded config by dotted key, with a fallback."""
    d = _CFG
    for part in dotted_key.split("."):
        if not isinstance(d, dict):
            return default
        d = d.get(part)
        if d is None:
            return default
    return d

# ── Parameters (override in config.yaml) ─────────────────────────────────────
ICON_STYLE    = _cfg("icons",              "unicode")  # unicode | nerd | ascii
SHOW_HIDDEN   = _cfg("show_hidden",        False)
GRID_COLS     = _cfg("grid_cols",          0)          # 0 = auto
CACHE_MAX     = _cfg("cache.max_entries",  40)
CACHE_WORKERS = _cfg("cache.workers",      3)

# ── File type → extension sets ────────────────────────────────────────────────
EXT_MAP: dict[str, set[str]] = {
    "image":   {"jpg","jpeg","png","gif","bmp","svg","webp","tiff","tif","ico",
                "heic","heif","avif","raw","cr2","nef","arw","psd","xcf"},
    "video":   {"mp4","mkv","avi","mov","wmv","flv","webm","m4v","vob","3gp","ogv"},
    "audio":   {"mp3","wav","flac","ogg","m4a","aac","opus","wma","mid","midi","aiff","ape"},
    "code":    {"py","js","ts","jsx","tsx","c","cpp","cc","cxx","h","hpp","hh","rs","go",
                "java","rb","php","swift","kt","cs","sh","bash","zsh","fish","lua",
                "vim","el","clj","hs","ml","scala","r","jl","zig","nim","ex","exs",
                "erl","dart","coffee","css","scss","sass","less","html","htm",
                "vue","svelte","astro","tf","hcl","proto","pyx","pxd","wgsl","glsl",
                "vert","frag","mjs","cjs","lock"},
    "data":    {"json","yaml","yml","toml","ini","cfg","conf","env","sql","db","sqlite",
                "sqlite3","csv","tsv","ndjson","jsonl","parquet","feather"},
    "text":    {"txt","md","rst","org","tex","log","nfo","readme","license",
                "changelog","makefile","dockerfile","gitignore","gitattributes",
                "editorconfig","prettierrc","eslintrc"},
    "archive": {"zip","tar","gz","bz2","xz","7z","rar","deb","rpm","pkg","dmg",
                "iso","img","tgz","tbz2","txz","zst","lz4"},
}

# ── Icons ─────────────────────────────────────────────────────────────────────
# Nerd Font PUA glyphs — requires a Nerd Font terminal font
_NF = {
    "dir":     "\uf07b ",   "image":   "\uf1c5 ",   "video":   "\uf1c8 ",
    "audio":   "\uf1c7 ",   "code":    "\uf1c9 ",   "data":    "\uf1c0 ",
    "text":    "\uf15c ",   "archive": "\uf1c6 ",   "exec":    "\uf013 ",
    "link":    "\uf0c1 ",   "default": "\uf15b ",
}
# Unicode symbols from standard blocks — works in most monospace terminal fonts
_UNICODE = {
    "dir":     "▸ ",   # U+25B8  small right triangle
    "image":   "◉ ",   # U+25C9  fisheye
    "video":   "▶ ",   # U+25B6  play triangle
    "audio":   "♪ ",   # U+266A  eighth note
    "code":    "# ",   # ASCII   universal code marker
    "data":    "≡ ",   # U+2261  triple bar
    "text":    "¶ ",   # U+00B6  pilcrow
    "archive": "▪ ",   # U+25AA  small filled square
    "exec":    "★ ",   # U+2605  star
    "link":    "→ ",   # U+2192  rightwards arrow
    "default": "· ",   # U+00B7  middle dot
}
# Plain ASCII — no font requirements at all
_ASCII = {
    "dir":     "[/] ", "image":   "[i] ", "video":   "[v] ", "audio":   "[a] ",
    "code":    "[c] ", "data":    "[d] ", "text":    "[t] ", "archive": "[z] ",
    "exec":    "[x] ", "link":    "[~] ", "default": "[ ] ",
}
ICONS = {"nerd": _NF, "ascii": _ASCII}.get(ICON_STYLE, _UNICODE)

# ── Color helpers ─────────────────────────────────────────────────────────────
_COLOR_NAMES = {
    "black": 0, "red": 1, "green": 2, "yellow": 3,
    "blue": 4, "magenta": 5, "cyan": 6, "white": 7, "default": -1,
}

def _color(cfg_key: str, fallback: int) -> int:
    val = _cfg(f"colors.{cfg_key}", None)
    if val is None:
        return fallback
    if isinstance(val, int):
        return val
    return _COLOR_NAMES.get(str(val).lower(), fallback)

# ── Color pair indices (1–14 reserved for UI; 15+ dynamic ANSI preview) ──────
CP = {
    "dir": 1, "image": 2, "video": 3, "audio": 4,
    "code": 5, "data": 6, "text": 7, "archive": 8,
    "exec": 9, "link": 10, "default": 10,
    "header": 11, "sel": 12, "border": 13, "meta": 14,
}
_NEXT_PAIR = 15
_DYN_PAIRS: dict[tuple[int, int], int] = {}


def _init_colors() -> None:
    curses.start_color()
    curses.use_default_colors()
    bg = -1

    def _pair(pair_idx: int, fg: int, bg: int = -1) -> None:
        # Clamp fg/bg to valid range; curses raises error for out-of-range idx.
        if fg != -1 and fg >= curses.COLORS:
            fg = fg % 8          # graceful degradation to nearest 8-color
        if bg != -1 and bg >= curses.COLORS:
            bg = -1
        try:
            curses.init_pair(pair_idx, fg, bg)
        except curses.error:
            pass

    _pair(CP["dir"],     _color("dir",      4))   # blue
    _pair(CP["image"],   _color("image",    5))   # magenta
    _pair(CP["video"],   _color("video",    1))   # red
    _pair(CP["audio"],   _color("audio",    6))   # cyan
    _pair(CP["code"],    _color("code",     2))   # green
    _pair(CP["data"],    _color("data",     3))   # yellow
    _pair(CP["text"],    _color("text",     7))   # white
    arch_default = 208 if curses.COLORS >= 256 else 1              # orange or red
    _pair(CP["archive"], _color("archive",  arch_default))
    _pair(CP["exec"],    _color("exec",     2))   # green
    _pair(CP["default"], _color("default",  7))   # white
    hdr_fg = _color("header_fg", 0)   # black
    hdr_bg = _color("header_bg", 6)   # cyan
    _pair(CP["header"],  hdr_fg, hdr_bg)
    _pair(CP["sel"],     hdr_fg, hdr_bg)
    _pair(CP["border"],  _color("border",   6))   # cyan
    _pair(CP["meta"],    _color("meta",     3))   # yellow


def _dyn_pair(fg: int, bg: int) -> int:
    """Allocate (or reuse) a curses color pair for ANSI preview rendering."""
    global _NEXT_PAIR
    key = (fg, bg)
    if key not in _DYN_PAIRS:
        if _NEXT_PAIR < min(curses.COLOR_PAIRS, 256):
            try:
                curses.init_pair(_NEXT_PAIR, fg, bg)
                _DYN_PAIRS[key] = _NEXT_PAIR
                _NEXT_PAIR += 1
            except curses.error:
                return 0
        else:
            return 0
    return _DYN_PAIRS.get(key, 0)


# ── File helpers ──────────────────────────────────────────────────────────────
def file_type(path: Path) -> str:
    try:
        if path.is_symlink():
            return "link"
        if path.is_dir():
            return "dir"
        ext = path.suffix.lstrip(".").lower()
        for ftype, exts in EXT_MAP.items():
            if ext in exts:
                return ftype
        if os.access(path, os.X_OK) and path.is_file():
            return "exec"
    except OSError:
        pass
    return "default"


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    for unit in ("K", "M", "G", "T"):
        n /= 1024.0
        if n < 1024 or unit == "T":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} P"


def fmt_perms(mode: int) -> str:
    s = ""
    for r, w, x in [
        (stat.S_IRUSR, stat.S_IWUSR, stat.S_IXUSR),
        (stat.S_IRGRP, stat.S_IWGRP, stat.S_IXGRP),
        (stat.S_IROTH, stat.S_IWOTH, stat.S_IXOTH),
    ]:
        s += ("r" if mode & r else "-") + ("w" if mode & w else "-") + ("x" if mode & x else "-")
    return s


def get_meta(path: Path) -> dict:
    try:
        st = path.lstat()
        try:    owner = pwd.getpwuid(st.st_uid).pw_name
        except Exception: owner = str(st.st_uid)
        try:    group = grp.getgrgid(st.st_gid).gr_name
        except Exception: group = str(st.st_gid)
        return {
            "size":  human_size(st.st_size),
            "perms": fmt_perms(st.st_mode),
            "owner": owner,
            "group": group,
            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "links": st.st_nlink,
            "inode": st.st_ino,
        }
    except OSError:
        return {}


def list_dir(path: Path, show_hidden: bool = False) -> list:
    try:
        entries = list(path.iterdir())
    except PermissionError:
        return []
    if not show_hidden:
        entries = [e for e in entries if not e.name.startswith(".")]
    dirs  = sorted([e for e in entries if e.is_dir()],     key=lambda p: p.name.lower())
    files = sorted([e for e in entries if not e.is_dir()], key=lambda p: p.name.lower())
    return dirs + files


# ── Preview generators ────────────────────────────────────────────────────────
def preview_text(path: Path, nlines: int) -> list:
    try:
        with open(path, "r", errors="replace") as f:
            return [ln.expandtabs(4).rstrip("\n") for _, ln in zip(range(nlines), f)]
    except Exception as e:
        return [f"[{e}]"]


def preview_image(path: Path, w: int, h: int) -> list:
    chafa_bin = _cfg("chafa.path", "chafa")
    if not shutil.which(chafa_bin):
        return [
            f"[chafa not found — required for image preview]",
            f"  brew install chafa",
            f"  apt  install chafa",
        ]
    try:
        # Force a known terminal type so chafa doesn't probe /dev/tty for
        # color/size capabilities. Probing writes escape sequences directly to
        # the real terminal and the responses leak into curses' input buffer.
        chafa_env = {**os.environ, "TERM": "xterm-256color"}
        chafa_env.pop("COLORTERM", None)   # COLORTERM triggers 24-bit probing
        r = subprocess.run(
            [chafa_bin, f"--size={w}x{h}", "--animate=false",
             "--colors=256", str(path)],
            capture_output=True, text=True, timeout=8,
            stdin=subprocess.DEVNULL, env=chafa_env,
            start_new_session=True,   # detach from controlling tty so chafa
        )                             # can't open /dev/tty to probe for caps
        lines = [_strip_non_sgr(ln) for ln in r.stdout.splitlines()]
        # Drop lines that became empty after stripping control sequences
        # (chafa emits cursor-hide on its own line at the start)
        return [ln for ln in lines if _visible_len(ln) > 0]
    except Exception as e:
        return [f"[chafa error: {e}]"]


def preview_dir(path: Path, nlines: int) -> list:
    entries = list_dir(path)[:nlines]
    if not entries:
        return ["(empty)"]
    return [
        f" {ICONS.get(file_type(e), ICONS['default'])}{e.name}{'/' if e.is_dir() else ''}"
        for e in entries
    ]


# ── Syntax-highlighted previews (requires pygments) ───────────────────────────
# Maps Vim highlight groups → pygments token dotted-paths.
_VIM_PYGMENTS: list = [
    ("Normal",     "fg", ""),             # default / base token color
    ("Comment",    "fg", "Comment"),
    ("String",     "fg", "Literal.String"),
    ("Number",     "fg", "Literal.Number"),
    ("Float",      "fg", "Literal.Number.Float"),
    ("Boolean",    "fg", "Keyword.Constant"),
    ("Keyword",    "fg", "Keyword"),
    ("Conditional","fg", "Keyword"),
    ("Function",   "fg", "Name.Function"),
    ("Identifier", "fg", "Name"),
    ("Type",       "fg", "Keyword.Type"),
    ("Statement",  "fg", "Keyword.Reserved"),
    ("Constant",   "fg", "Name.Constant"),
    ("Special",    "fg", "Name.Other"),
    ("PreProc",    "fg", "Comment.Preproc"),
    ("Define",     "fg", "Comment.Preproc"),
    ("Operator",   "fg", "Operator"),
    ("Tag",        "fg", "Name.Tag"),
    ("Error",      "fg", "Generic.Error"),
    ("Todo",       "fg", "Comment.Special"),
]

_pygments_style_cache: list = [None]  # [0] = built Style or False (unavailable)


def _get_pygments_style():
    """Build (and cache) a pygments Style from the parsed Vim theme groups.

    Returns a Style class on success, or None if pygments is not installed or
    no .vim theme has been loaded.
    """
    if _pygments_style_cache[0] is not None:
        return _pygments_style_cache[0] if _pygments_style_cache[0] is not False else None
    if not _VIM_GROUPS:
        _pygments_style_cache[0] = False
        return None
    try:
        from pygments.style import Style as _PygStyle
        from pygments.token import Token as _Tok
    except ImportError:
        _pygments_style_cache[0] = False
        return None

    bg  = _VIM_GROUPS.get("Normal", {}).get("bg_hex",  "#3f3f3f")
    # Ignore #000000 — it comes from a zenburn_transparent conditional override,
    # not the standard background.  Fall back to Zenburn's default dark gray.
    if not bg or bg.lower() in ("#000000", "#000"):
        bg = "#3f3f3f"
    dfg = _VIM_GROUPS.get("Normal", {}).get("fg_hex",  "#dcdccc")
    styles: dict = {}

    def _resolve_token(dotted: str):
        tok = _Tok
        for part in dotted.split("."):
            tok = getattr(tok, part)
        return tok

    for vim_group, component, token_path in _VIM_PYGMENTS:
        g = _VIM_GROUPS.get(vim_group, {})
        hex_color = g.get("fg_hex" if component == "fg" else "bg_hex")
        if not hex_color or not hex_color.startswith("#"):
            continue
        tok = _resolve_token(token_path) if token_path else _Tok
        # Don't overwrite a more-specific token already set
        if tok not in styles:
            styles[tok] = hex_color

    _pygments_style_cache[0] = type(
        "_VimStyle", (_PygStyle,),
        {"background_color": bg, "default_style": dfg, "styles": styles},
    )
    return _pygments_style_cache[0]


def _hl_preview(path: Path, nlines: int) -> Optional[list]:
    """Return syntax-highlighted lines (with embedded ANSI SGR) or None.

    Returns None when pygments is not installed, the file type has no lexer, or
    any error occurs — the caller falls back to plain preview_text().
    """
    style = _get_pygments_style()
    if style is None:
        return None
    try:
        from pygments import highlight as _pyhl
        from pygments.lexers import get_lexer_for_filename
        from pygments.formatters import Terminal256Formatter as _TF
    except ImportError:
        return None
    try:
        lexer = get_lexer_for_filename(str(path), stripnl=False)
    except Exception:
        return None
    try:
        content = path.read_text(errors="replace")
    except OSError:
        return None
    try:
        colored = _pyhl(content, lexer, _TF(style=style))
        lines = colored.splitlines()[:nlines]
        # pygments appends a trailing reset — filter fully-empty lines
        return [ln for ln in lines if ln.strip() or "\x1b" in ln]
    except Exception:
        return None


def _make_preview_lines(path: Path, ftype: str, w: int, h: int) -> list:
    """Generate preview lines for a file. Safe to call from background threads."""
    if ftype == "dir":
        return preview_dir(path, h)
    if ftype == "image":
        return preview_image(path, w, h)
    if ftype in ("text", "code", "data"):
        hl = _hl_preview(path, h)
        if hl is not None:
            return hl
        return preview_text(path, h)
    try:
        with open(path, "r", errors="strict") as f:
            return [ln.expandtabs(4).rstrip("\n") for _, ln in zip(range(h), f)]
    except UnicodeDecodeError:
        return [f"[binary file  {path.suffix or 'no extension'}]"]
    except Exception as e:
        return [f"[{e}]"]


# ── ANSI helpers ──────────────────────────────────────────────────────────────
def _strip_non_sgr(text: str) -> str:
    """Keep only SGR (color/style) ANSI escape sequences; discard all others.

    Handles the full ANSI/VT grammar:
      CSI sequences ending in 'm' → kept (SGR colors/styles)
      All other CSI sequences     → discarded (cursor move, erase, etc.)
      OSC sequences               → discarded (title setting, etc.)
      Other Fe/Fs escapes         → discarded
    """
    out: list = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch != "\x1b":
            out.append(ch)
            i += 1
            continue
        # ESC — need at least one more character
        if i + 1 >= n:
            i += 1
            continue
        nch = text[i + 1]
        if nch == "[":
            # CSI: ESC [ {param bytes 0x30-0x3f} {inter bytes 0x20-0x2f} {final byte}
            j = i + 2
            while j < n and 0x30 <= ord(text[j]) <= 0x3f:
                j += 1
            while j < n and 0x20 <= ord(text[j]) <= 0x2f:
                j += 1
            if j < n:
                if text[j] == "m":          # SGR — keep
                    out.append(text[i : j + 1])
                i = j + 1
            else:
                i = j                       # unterminated — discard
        elif nch == "]":
            # OSC: ESC ] ... BEL  or  ESC ] ... ESC backslash
            j = i + 2
            while j < n:
                if text[j] == "\x07":
                    j += 1
                    break
                if text[j] == "\x1b" and j + 1 < n and text[j + 1] == "\\":
                    j += 2
                    break
                j += 1
            i = j                           # discard OSC
        else:
            i += 2                          # other 2-byte escape — discard
    return "".join(out)


def _visible_len(line: str) -> int:
    """Count printable characters (excluding all ANSI escape sequences)."""
    count, i, n = 0, 0, len(line)
    while i < n:
        if line[i] == "\x1b" and i + 1 < n and line[i + 1] == "[":
            i += 2
            while i < n and (0x20 <= ord(line[i]) <= 0x3f):
                i += 1
            if i < n:
                i += 1  # consume final byte
        elif line[i] == "\x1b":
            i += 2      # 2-byte escape
        else:
            count += 1
            i += 1
    return count


def _sanitize_line(line: str) -> str:
    """Remove null bytes that cause curses addstr to raise ValueError."""
    return line.replace("\x00", "")


# ── ANSI SGR → curses renderer ────────────────────────────────────────────────
_ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")
_C16 = [
    curses.COLOR_BLACK, curses.COLOR_RED,     curses.COLOR_GREEN,  curses.COLOR_YELLOW,
    curses.COLOR_BLUE,  curses.COLOR_MAGENTA, curses.COLOR_CYAN,   curses.COLOR_WHITE,
]


def _ansi_to_curses_color(ansi_idx: int) -> int:
    if curses.COLORS >= 256:
        return ansi_idx
    if ansi_idx < 8:
        return _C16[ansi_idx]
    if 8 <= ansi_idx < 16:
        return _C16[ansi_idx - 8]
    return -1


def render_ansi(win, y: int, x: int, text: str, max_w: int) -> None:
    """Render a line with ANSI SGR escape sequences into a curses window."""
    fg, bg, bold = -1, -1, False
    col = x
    parts = _ANSI_RE.split(text)
    i = 0
    while i < len(parts):
        chunk = parts[i]
        if chunk and col - x < max_w:
            avail = max_w - (col - x)
            out   = chunk[:avail]
            pair  = _dyn_pair(fg, bg)
            attr  = curses.color_pair(pair) | (curses.A_BOLD if bold else 0)
            out = _sanitize_line(out)
            try:
                win.addstr(y, col, out, attr)
            except (curses.error, ValueError):
                pass
            col += len(out)
        i += 1
        if i >= len(parts):
            break
        codes_str = parts[i]
        codes = [int(c) if c else 0 for c in codes_str.split(";")] if codes_str else [0]
        j = 0
        while j < len(codes):
            c = codes[j]
            if   c == 0:   fg = bg = -1; bold = False
            elif c == 1:   bold = True
            elif c == 22:  bold = False
            elif 30 <= c <= 37:  fg = _ansi_to_curses_color(c - 30)
            elif c == 39:        fg = -1
            elif 40 <= c <= 47:  bg = _ansi_to_curses_color(c - 40)
            elif c == 49:        bg = -1
            elif 90 <= c <= 97:
                fg = _ansi_to_curses_color(c - 82) if curses.COLORS >= 256 else _ansi_to_curses_color(c - 90)
            elif 100 <= c <= 107:
                bg = _ansi_to_curses_color(c - 92) if curses.COLORS >= 256 else _ansi_to_curses_color(c - 100)
            elif c == 38:
                if j + 2 < len(codes) and codes[j + 1] == 5:
                    fg = _ansi_to_curses_color(codes[j + 2]); j += 2
                elif j + 4 < len(codes) and codes[j + 1] == 2:
                    r, g, b = codes[j+2], codes[j+3], codes[j+4]
                    fg = 16 + (r // 51) * 36 + (g // 51) * 6 + (b // 51); j += 4
            elif c == 48:
                if j + 2 < len(codes) and codes[j + 1] == 5:
                    bg = _ansi_to_curses_color(codes[j + 2]); j += 2
                elif j + 4 < len(codes) and codes[j + 1] == 2:
                    r, g, b = codes[j+2], codes[j+3], codes[j+4]
                    bg = 16 + (r // 51) * 36 + (g // 51) * 6 + (b // 51); j += 4
            j += 1
        i += 1


# ── Background preview cache ──────────────────────────────────────────────────
# Priority used by the prefetch queue (lower = higher priority).
_PREFETCH_PRIO = {"image": 0, "code": 1, "text": 1, "data": 1, "dir": 2}


class PreviewCache:
    """Thread-safe LRU preview cache with a background prefetch thread pool.

    On entering a directory, prefetch() queues all entries for generation.
    Images are prioritised over text files since chafa is slower than a head().
    Cache evicts the least-recently-used entry when max_entries is reached.
    """

    def __init__(self, maxsize: int = CACHE_MAX, workers: int = CACHE_WORKERS) -> None:
        self._data: collections.OrderedDict = collections.OrderedDict()
        self._maxsize = maxsize
        self._lock = threading.Lock()
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._active_dir = ""
        # Daemon threads exit automatically when the main process exits.
        for _ in range(max(1, workers)):
            threading.Thread(target=self._worker, daemon=True).start()

    # ── Public API ────────────────────────────────────────────────────────────
    def get(self, key: tuple) -> Optional[list]:
        with self._lock:
            val = self._data.get(key)
            if val is not None:
                self._data.move_to_end(key)
            return val

    def put(self, key: tuple, value: list) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def prefetch(self, entries: list, w: int, h: int, cwd: str) -> None:
        """Queue all entries in a new directory for background preview generation.

        Old work items are drained first so workers don't waste time on a
        directory the user has already left.
        """
        self._active_dir = cwd
        # Drain stale work items.
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except queue.Empty:
                break
        for entry in entries:
            ftype = file_type(entry)
            key   = (str(entry), w, h)
            with self._lock:
                if key in self._data:
                    continue                    # already cached
            prio = _PREFETCH_PRIO.get(ftype, 3)
            # Secondary sort by name for deterministic ordering within a priority.
            self._queue.put((prio, str(entry), ftype, w, h, cwd))

    # ── Worker ────────────────────────────────────────────────────────────────
    def _worker(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            _prio, path_str, ftype, w, h, queued_dir = item  # noqa: F841
            try:
                # If the user has already moved to a different directory, skip.
                if queued_dir != self._active_dir:
                    continue
                key = (path_str, w, h)
                with self._lock:
                    if key in self._data:
                        continue            # another worker beat us to it
                lines = _make_preview_lines(Path(path_str), ftype, w, h)
                self.put(key, lines)
            finally:
                self._queue.task_done()


# ── Key bindings ─────────────────────────────────────────────────────────────
_SPECIAL_KEYS = {
    "up":        lambda: curses.KEY_UP,
    "down":      lambda: curses.KEY_DOWN,
    "left":      lambda: curses.KEY_LEFT,
    "right":     lambda: curses.KEY_RIGHT,
    "sleft":     lambda: curses.KEY_SLEFT,    # Shift+Left
    "sright":    lambda: curses.KEY_SRIGHT,   # Shift+Right
    "enter":     lambda: curses.KEY_ENTER,
    "backspace": lambda: curses.KEY_BACKSPACE,
    "home":      lambda: curses.KEY_HOME,
    "end":       lambda: curses.KEY_END,
    "esc":       lambda: 27,
}

_DEFAULT_KEYS: dict[str, list] = {
    "quit":          ["q", "Q", "esc"],
    "move_up":       ["up", "k"],
    "move_down":     ["down", "j"],
    "move_left":     ["left"],               # arrow keys navigate the grid
    "move_right":    ["right"],
    "go_parent":     ["sleft", "h", "backspace"],   # Shift+Left or vim h
    "enter":         ["sright", "l", "enter"],      # Shift+Right or vim l
    "jump_top":      ["home", "g"],
    "jump_bottom":   ["end", "G"],
    "toggle_hidden": ["."],
    "filter":        ["f"],
}



def _resolve_keymap() -> dict[int, str]:
    """Build {curses_keycode: action} from config (with defaults as fallback).
    Must be called after curses.initscr() so KEY_* constants are valid.
    """
    cfg_keys = _cfg("keys", {})
    keymap: dict[int, str] = {}
    for action, defaults in _DEFAULT_KEYS.items():
        spec = cfg_keys.get(action, defaults) if isinstance(cfg_keys, dict) else defaults
        if not isinstance(spec, list):
            spec = [spec]
        for k in spec:
            k = str(k)
            if k in _SPECIAL_KEYS:
                code = _SPECIAL_KEYS[k]()
                if code is not None:
                    keymap[code] = action
            elif len(k) == 1:
                keymap[ord(k)] = action
    # These extra codes always work regardless of config so Enter and
    # Backspace feel natural on any keyboard layout.
    keymap.setdefault(ord("\n"),          "enter")
    keymap.setdefault(ord("\r"),          "enter")
    keymap.setdefault(127,                "go_parent")   # DEL → backspace
    return keymap


# ── Grid layout helper ────────────────────────────────────────────────────────
def calc_grid(entries: list, pane_w: int) -> tuple:
    """Return (ncols, col_w) for a multi-column grid in pane_w columns."""
    if not entries:
        return 1, pane_w
    icon_w   = len(next(iter(ICONS.values())))
    max_name = max((len(e.name) + (1 if e.is_dir() else 0)) for e in entries)
    col_w    = max(6, icon_w + max_name + 2)
    if GRID_COLS > 0:
        ncols = GRID_COLS
    else:
        ncols = max(1, (pane_w - 1) // col_w)
    col_w = (pane_w - 1) // ncols
    return ncols, col_w


# ── Main TUI ──────────────────────────────────────────────────────────────────
class ToastView:
    def __init__(self, scr: "curses._CursesWindow", start: Path) -> None:
        self.scr         = scr
        self.cwd         = start.resolve()
        self.cursor      = 0
        self.scroll      = 0
        self.show_hid    = SHOW_HIDDEN
        self.entries: list      = []
        self._all_entries: list = []
        self._filter      = ""
        self._filter_mode = False
        self._open_mode     = False   # "open with" prompt active
        self._open_cmd      = ""      # current editable command string
        self._open_pos      = 0       # cursor position within _open_cmd
        self._open_detached = False   # run detached (GUI app, no curses suspend)
        self._pcache      = PreviewCache()

    # ── Entry point ───────────────────────────────────────────────────────────
    def run(self) -> None:
        _init_colors()
        curses.curs_set(0)
        self.scr.timeout(50)
        self._reload()
        self._pcache.prefetch(self.entries, *self._preview_dims(), str(self.cwd))
        keymap = _resolve_keymap()
        while True:
            self._draw()
            key = self.scr.getch()
            if key == -1:
                continue
            # Discard any terminal-query responses that chafa may have left in
            # the TTY input buffer (e.g. OSC 11 background-color replies).
            curses.flushinp()

            # Open-with prompt: all keys are consumed here.
            if self._open_mode:
                if key == 27:                                  # esc — cancel
                    self._open_mode = False
                elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER):
                    self._execute_open_cmd()
                    self._open_mode = False
                elif key == curses.KEY_LEFT:
                    self._open_pos = max(0, self._open_pos - 1)
                elif key == curses.KEY_RIGHT:
                    self._open_pos = min(len(self._open_cmd), self._open_pos + 1)
                elif key == curses.KEY_HOME:
                    self._open_pos = 0
                elif key == curses.KEY_END:
                    self._open_pos = len(self._open_cmd)
                elif key in (curses.KEY_BACKSPACE, 127, 8):   # backspace
                    if self._open_pos > 0:
                        self._open_cmd = (self._open_cmd[:self._open_pos - 1]
                                          + self._open_cmd[self._open_pos:])
                        self._open_pos -= 1
                elif key == curses.KEY_DC:                     # delete-forward
                    if self._open_pos < len(self._open_cmd):
                        self._open_cmd = (self._open_cmd[:self._open_pos]
                                          + self._open_cmd[self._open_pos + 1:])
                elif 32 <= key <= 126:                         # printable — insert
                    self._open_cmd = (self._open_cmd[:self._open_pos]
                                      + chr(key)
                                      + self._open_cmd[self._open_pos:])
                    self._open_pos += 1
                continue  # consume everything; no normal dispatch

            # Filter mode: printable ASCII feeds the query; function keys navigate.
            if self._filter_mode:
                if key == 27:                              # esc — clear & exit
                    self._filter = ""
                    self._filter_mode = False
                    self._apply_filter()
                    continue
                elif key in (curses.KEY_BACKSPACE, 127, 8):
                    self._filter = self._filter[:-1]
                    self._apply_filter()
                    continue
                elif key in (ord("\n"), ord("\r")):        # enter — confirm & exit
                    self._filter_mode = False
                    continue
                elif 32 <= key <= 126:                     # printable char → filter
                    self._filter += chr(key)
                    self._apply_filter()
                    continue
                # function keys (>= 256) fall through to normal navigation

            action = keymap.get(key)
            if action == "quit":
                break
            elif action == "move_up":
                self._move_row(-1)
            elif action == "move_down":
                self._move_row(+1)
            elif action == "move_left":
                self._move_col(-1)
            elif action == "move_right":
                self._move_col(+1)
            elif action == "go_parent":
                self._go_parent()
            elif action == "enter":
                self._enter()
            elif action == "jump_top":
                self.cursor = 0; self._fix_scroll()
            elif action == "jump_bottom":
                self.cursor = max(0, len(self.entries) - 1); self._fix_scroll()
            elif action == "toggle_hidden":
                self.show_hid = not self.show_hid; self._reload()
                self._pcache.prefetch(self.entries, *self._preview_dims(), str(self.cwd))
            elif action == "filter":
                self._filter_mode = True
            elif key == curses.KEY_RESIZE:
                self.scr.clear()

    # ── Navigation ────────────────────────────────────────────────────────────
    def _move_row(self, delta: int) -> None:
        """Move one row in column-major order.

        Down traverses rows within the current column first, then advances to
        the next column.  Up is the reverse.  Wraps at the absolute list
        boundaries (first and last file).

        Example — 3×3 grid, starting at (col=0, row=0):
          down: (0,1) → (0,2) → (1,0) → (1,1) → …  wrap at last file → (0,0)
          up from (0,0): wraps to last file.
        """
        if not self.entries:
            return
        _, w = self.scr.getmaxyx()
        ncols, _ = calc_grid(self.entries, w // 2)
        n = len(self.entries)

        col = self.cursor % ncols
        row = self.cursor // ncols

        if delta > 0:  # ── down ──────────────────────────────────────────────
            new_row, new_col = row + 1, col
            if new_row * ncols + new_col >= n:   # bottom of this column
                new_col += 1
                new_row  = 0
            if new_col >= ncols or new_row * ncols + new_col >= n:
                new_col, new_row = 0, 0           # wrap to first file
            self.cursor = new_row * ncols + new_col

        else:           # ── up ────────────────────────────────────────────────
            new_row, new_col = row - 1, col
            if new_row < 0:                      # top of this column
                new_col -= 1
                if new_col < 0:
                    self.cursor = n - 1          # wrap to last file
                else:
                    new_row = (n - new_col - 1) // ncols
                    self.cursor = new_row * ncols + new_col
            else:
                self.cursor = new_row * ncols + new_col

        self._fix_scroll()

    def _move_col(self, delta: int) -> None:
        if not self.entries:
            return
        self.cursor = (self.cursor + delta) % len(self.entries)
        self._fix_scroll()

    def _go_parent(self) -> None:
        parent = self.cwd.parent
        if parent == self.cwd:
            return
        old = self.cwd
        self.cwd = parent
        self._filter = ""
        self._filter_mode = False
        self._reload()
        try:
            self.cursor = next(i for i, e in enumerate(self.entries) if e == old)
        except StopIteration:
            self.cursor = 0
        self._fix_scroll()
        self._pcache.prefetch(self.entries, *self._preview_dims(), str(self.cwd))

    def _enter(self) -> None:
        if not self.entries:
            return
        sel = self.entries[self.cursor]
        if sel.is_dir():
            self.cwd    = sel
            self.cursor = 0
            self.scroll = 0
            self._filter = ""
            self._filter_mode = False
            self._reload()
            self._pcache.prefetch(self.entries, *self._preview_dims(), str(self.cwd))
        else:
            if file_type(sel) == "image":
                if sys.platform == "darwin":
                    default_cmd = "open"
                    self._open_detached = True
                elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
                    default_cmd = "xdg-open"
                    self._open_detached = True
                else:
                    # No GUI available — preview is already shown in the right pane.
                    return
            else:
                default_cmd = (os.environ.get("VISUAL")
                               or os.environ.get("EDITOR")
                               or "vi")
                self._open_detached = False
            self._open_cmd  = f"{default_cmd} {shlex.quote(str(sel))}"
            self._open_pos  = len(default_cmd)  # cursor right after the program name
            self._open_mode = True

    def _execute_open_cmd(self) -> None:
        cmd = self._open_cmd.strip()
        if not cmd:
            return
        if self._open_detached:
            # GUI app (open / xdg-open) — launch in background, keep TUI alive.
            try:
                subprocess.Popen(
                    cmd, shell=True,
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
        else:
            # Terminal app (editor, etc.) — suspend curses, run, then restore.
            curses.endwin()
            try:
                subprocess.run(cmd, shell=True)
            except Exception:
                pass
            # Curses is still initialised; force a full repaint on the next draw.
            self.scr.clear()
            self.scr.refresh()

    def _reload(self) -> None:
        self._all_entries = list_dir(self.cwd, self.show_hid)
        self._apply_filter()

    def _apply_filter(self) -> None:
        q = self._filter
        if not q:
            self.entries = list(self._all_entries)
        elif any(c in q for c in ("*", "?")):
            self.entries = [e for e in self._all_entries
                            if fnmatch.fnmatch(e.name.lower(), q.lower())]
        else:
            self.entries = [e for e in self._all_entries if q.lower() in e.name.lower()]
        self.cursor = min(self.cursor, max(0, len(self.entries) - 1))
        self._fix_scroll()

    def _fix_scroll(self) -> None:
        if not self.entries:
            return
        h, w = self.scr.getmaxyx()
        ncols, _ = calc_grid(self.entries, w // 2)
        list_h   = max(1, h - 2)
        cur_row  = self.cursor // ncols
        if cur_row < self.scroll:
            self.scroll = cur_row
        elif cur_row >= self.scroll + list_h:
            self.scroll = cur_row - list_h + 1

    def _preview_dims(self) -> tuple:
        """Compute (preview_w, preview_h) from current terminal dimensions."""
        h, w = self.scr.getmaxyx()
        right_w   = max(8, w - (w // 2) - 1)
        META_KV   = 7
        preview_h = max(2, h - 2 - META_KV - 3)   # h - (name+sep+sep+meta+status)
        preview_w = max(4, right_w - 2)
        return preview_w, preview_h

    # ── Drawing ───────────────────────────────────────────────────────────────
    def _draw(self) -> None:
        try:
            h, w = self.scr.getmaxyx()
            self.scr.erase()
            left_w  = w // 2
            right_x = left_w + 1
            right_w = w - right_x

            self._draw_header(w)
            self._draw_left(left_w, h)
            self._draw_divider(left_w, h)
            self._draw_right(right_x, right_w, h)
            self._draw_status(h, w)
            self.scr.refresh()
        except Exception:
            # Swallow any rendering error so a bad filename / binary content
            # never terminates the process. The next redraw will retry.
            try:
                self.scr.refresh()
            except Exception:
                pass

    def _draw_header(self, w: int) -> None:
        hid   = " [+hidden]" if self.show_hid else ""
        title = f" {ICONS['dir']}{self.cwd}{hid}"
        if len(title) > w - 1:
            title = f" {ICONS['dir']}…{str(self.cwd)[-(w - 7):]}{hid}"
        attr = curses.color_pair(CP["header"]) | curses.A_BOLD
        try:
            self.scr.addstr(0, 0, title[: w - 1].ljust(w - 1), attr)
        except curses.error:
            pass

    def _draw_divider(self, x: int, h: int) -> None:
        attr = curses.color_pair(CP["border"])
        for y in range(1, h - 1):
            try:
                self.scr.addch(y, x, curses.ACS_VLINE, attr)
            except curses.error:
                pass

    def _draw_left(self, width: int, h: int) -> None:
        if not self.entries:
            try:
                self.scr.addstr(1, 1, "(empty)", curses.color_pair(CP["default"]))
            except curses.error:
                pass
            return

        ncols, col_w = calc_grid(self.entries, width)
        list_h    = h - 2
        first_row = self.scroll
        last_row  = first_row + list_h

        for abs_idx, entry in enumerate(self.entries):
            row = abs_idx // ncols
            col = abs_idx  % ncols
            if row < first_row or row >= last_row:
                continue
            y = (row - first_row) + 1
            x = col * col_w

            ftype = file_type(entry)
            icon  = ICONS.get(ftype, ICONS["default"])
            name  = entry.name + ("/" if entry.is_dir() else "")
            cell  = f" {icon}{name}"[: col_w - 1].ljust(col_w - 1)

            base = curses.color_pair(CP.get(ftype, CP["default"]))
            if ftype == "dir":
                base |= curses.A_BOLD
            attr = (curses.color_pair(CP["sel"]) | curses.A_BOLD) if abs_idx == self.cursor else base

            try:
                self.scr.addstr(y, x, cell, attr)
            except curses.error:
                pass

    def _draw_right(self, x: int, width: int, h: int) -> None:
        if not self.entries or width < 8:
            return

        sel   = self.entries[self.cursor]
        ftype = file_type(sel)
        meta  = get_meta(sel)

        # ── Layout ────────────────────────────────────────────────────────────
        # row 1          : filename
        # row 2          : ── separator ── (top of preview region)
        # rows 3..y_sep2 : preview content
        # row y_sep2     : ── separator ── (top of metadata region)
        # rows y_meta..  : metadata kv rows (anchored to bottom)
        META_KV   = 7 + (1 if ftype == "link" else 0)
        y_name    = 1
        y_sep1    = 2
        y_sep2    = max(y_sep1 + 2, h - 2 - META_KV)
        y_meta    = y_sep2 + 1
        preview_h = y_sep2 - y_sep1 - 1
        preview_w = width - 2

        def _put(row: int, text: str, attr: int = 0) -> None:
            if row < 1 or row >= h - 1:
                return
            try:
                self.scr.addstr(row, x, _sanitize_line(text)[: width - 1], attr)
            except curses.error:
                pass

        def _sep(row: int) -> None:
            _put(row, "─" * (width - 1), curses.color_pair(CP["border"]))

        # ── Filename ──────────────────────────────────────────────────────────
        _put(y_name,
             f" {ICONS.get(ftype, ICONS['default'])}{sel.name}",
             curses.color_pair(CP.get(ftype, CP["default"])) | curses.A_BOLD)
        _sep(y_sep1)

        # ── Preview ───────────────────────────────────────────────────────────
        if preview_h > 0 and preview_w >= 4:
            cache_key = (str(sel), preview_w, preview_h)
            lines = self._pcache.get(cache_key)

            if lines is None:
                if ftype == "image":
                    # Image rendering is slow — show a placeholder while the
                    # background thread works; it will appear on the next redraw.
                    lines = ["  [rendering…]"]
                else:
                    # Text/data/dir previews are fast enough to generate inline.
                    lines = _make_preview_lines(sel, ftype, preview_w, preview_h)
                    self._pcache.put(cache_key, lines)

            # Use the ANSI renderer for images and syntax-highlighted text.
            # Check the first few lines — line 0 may be plain (e.g. a shebang
            # rendered in default color) even when the rest are highlighted.
            use_ansi = ftype == "image" or any(
                "\x1b" in ln for ln in lines[:5]
            )
            for i, line in enumerate(lines[:preview_h]):
                row = y_sep1 + 1 + i
                if row >= y_sep2:
                    break
                if use_ansi:
                    render_ansi(self.scr, row, x, line, width - 1)
                else:
                    _put(row, line)

        # ── Metadata ──────────────────────────────────────────────────────────
        _sep(y_sep2)
        kv = curses.color_pair(CP["meta"])

        def _kv(row: int, label: str, value: str) -> None:
            _put(row, f"  {label:<7} {value}", kv)

        if meta:
            _kv(y_meta + 0, "type",  ftype)
            _kv(y_meta + 1, "size",  meta.get("size", "?"))
            _kv(y_meta + 2, "perms", meta.get("perms", "?"))
            _kv(y_meta + 3, "owner", f"{meta.get('owner','?')}:{meta.get('group','?')}")
            _kv(y_meta + 4, "links", str(meta.get("links", "?")))
            _kv(y_meta + 5, "inode", str(meta.get("inode", "?")))
            _kv(y_meta + 6, "mtime", meta.get("mtime", "?"))
            if ftype == "link":
                try:
                    _kv(y_meta + 7, "→", os.readlink(sel))
                except OSError:
                    pass
        else:
            _put(y_meta, "  [permission denied]", curses.color_pair(CP["video"]))

    def _draw_status(self, h: int, w: int) -> None:
        attr = curses.color_pair(CP["header"])
        rev  = attr | curses.A_REVERSE

        if self._open_mode:
            # Render:  " Open with: <editable command>  esc:cancel"
            # The character at _open_pos is shown in reverse video as the cursor.
            prefix  = " Open with: "
            suffix  = "  esc:cancel"
            cmd     = self._open_cmd
            pos     = self._open_pos
            x = 0
            def _sput(text: str, a: int = 0) -> None:
                nonlocal x
                if x >= w - 1:
                    return
                s = text[: w - 1 - x]
                try:
                    self.scr.addstr(h - 1, x, s, a or attr)
                except curses.error:
                    pass
                x += len(s)
            _sput(prefix)
            for i, ch in enumerate(cmd):
                _sput(ch, rev if i == pos else attr)
            _sput(" ", rev if pos == len(cmd) else attr)  # end cursor
            _sput(suffix)
            if x < w - 1:
                try:
                    self.scr.addstr(h - 1, x, " " * (w - 1 - x), attr)
                except curses.error:
                    pass
            return

        n   = len(self.entries)
        pos_str = f" {self.cursor + 1}/{n}" if n else " 0/0"
        if self._filter_mode:
            hint = f"filter: {self._filter}▌  esc:cancel  ↵:confirm"
        elif self._filter:
            hint = f"filter: {self._filter}  f:edit  esc:clear  ↑↓←→:nav  q:quit"
        else:
            hint = "↑↓/jk:row  ←h/BS:up  →l/↵:enter  .:hidden  f:filter  q:quit"
        bar = f"{pos_str}  {hint}"
        try:
            self.scr.addstr(h - 1, 0, bar[: w - 1].ljust(w - 1), attr)
        except curses.error:
            pass


# ── Shell wrapper (copy-paste to .zshrc / .bashrc) ────────────────────────────
_SHELL_WRAPPER = """
# ── toastview shell wrapper ───────────────────────────────────────────────────
# Quitting toastview will cd your shell into the last visited directory.
# Add to ~/.zshrc or ~/.bashrc:
#
# tv() {
#     local tmp=$(mktemp)
#     python3 SCRIPT_PATH "$@" --print-cwd "$tmp"
#     local dir=$(cat "$tmp" 2>/dev/null)
#     rm -f "$tmp"
#     [ -n "$dir" ] && cd "$dir"
# }
"""


# ── Entry point ───────────────────────────────────────────────────────────────
def main() -> None:
    args = sys.argv[1:]
    if "--help" in args:
        print(__doc__)
        print(_SHELL_WRAPPER)
        return

    start = Path(args[0]).expanduser() if args and not args[0].startswith("--") else Path.cwd()
    if not start.is_dir():
        sys.exit(f"toastview: {start}: not a directory")

    try:
        curses.wrapper(lambda scr: ToastView(scr, start).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
