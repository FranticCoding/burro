"""Burro's non-GUI logic: address parsing, storage and internal pages."""
import html
import ipaddress
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

SEARCH_URL = "https://duckduckgo.com/?q={}"
HOME = "burro:start"

_DOMAIN = re.compile(r"(?:[^\W_](?:[\w-]*[^\W_])?\.)+[^\W\d_][\w-]*\.?(?::\d+)?")
_LOCAL = re.compile(r"(localhost|\[[0-9a-fA-F:.]+\]|\d+\.\d+\.\d+\.\d+)(?::\d+)?")


def to_uri(text):
    """Turn address-bar text into a URI to load, or None if it is empty."""
    text = text.strip()
    if not text:
        return None
    if re.match(r"(https?|file)://\S+$|(burro|about):\S*$", text, re.I):
        return text
    if text.startswith(("/", "~/")) and Path(text).expanduser().exists():
        return Path(text).expanduser().resolve().as_uri()
    if not re.search(r"\s", text):
        host = re.split(r"[/?#]", text)[0]
        local = _LOCAL.fullmatch(host)
        if local and (local[1] == "localhost" or _is_ip(local[1])):
            return "http://" + text
        if _DOMAIN.fullmatch(host):
            return "https://" + text
    return SEARCH_URL.format(quote_plus(text))


def _is_ip(host):
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def is_web(uri):
    return bool(uri) and uri.startswith(("http://", "https://"))


def host_of(uri):
    try:
        return urlsplit(uri or "").hostname or uri or ""
    except ValueError:
        return uri or ""


def unique_path(folder, suggested):
    """A path in folder that does not exist yet, using only the suggested base name."""
    name = Path((suggested or "").replace("\\", "/")).name.replace("\0", "").lstrip(".") or "download"
    path = Path(folder) / name
    n = 1
    while path.exists():
        path = Path(folder) / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return path


class Store:
    """History and bookmarks in SQLite."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS history(
                url TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', visits INTEGER NOT NULL, last REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS bookmarks(
                url TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', added REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS ads_allowed(host TEXT PRIMARY KEY);
        """)

    def visit(self, url):
        if is_web(url):
            self.db.execute("INSERT INTO history VALUES(?, '', 1, ?) ON CONFLICT(url) "
                            "DO UPDATE SET visits = visits + 1, last = excluded.last", (url, time.time()))

    def set_title(self, url, title):
        self.db.execute("UPDATE history SET title = ? WHERE url = ?", (title, url))

    def recent(self, limit=500):
        return self.db.execute("SELECT url, title, last FROM history ORDER BY last DESC LIMIT ?", (limit,)).fetchall()

    def clear_history(self):
        self.db.execute("DELETE FROM history")
        self.db.execute("VACUUM")

    def bookmarks(self):
        return self.db.execute("SELECT url, title FROM bookmarks ORDER BY added").fetchall()

    def is_bookmarked(self, url):
        return self.db.execute("SELECT 1 FROM bookmarks WHERE url = ?", (url,)).fetchone() is not None

    def toggle_bookmark(self, url, title):
        """Add or remove a bookmark; returns True if it is now bookmarked."""
        if self.is_bookmarked(url):
            self.db.execute("DELETE FROM bookmarks WHERE url = ?", (url,))
            return False
        self.db.execute("INSERT INTO bookmarks VALUES(?, ?, ?)", (url, title or url, time.time()))
        return True

    def ads_allowed(self):
        return {host for host, in self.db.execute("SELECT host FROM ads_allowed")}

    def set_ads_allowed(self, host, allowed):
        self.db.execute("INSERT OR IGNORE INTO ads_allowed VALUES(?)" if allowed
                        else "DELETE FROM ads_allowed WHERE host = ?", (host,))

    def suggest(self, text, limit=6):
        """Bookmarks and history matching every word typed, bookmarks first."""
        words = text.split()
        if not words:
            return []
        where = " AND ".join([r"(url LIKE ? ESCAPE '\' OR title LIKE ? ESCAPE '\')"] * len(words))
        args = []
        for w in words:
            w = "%" + re.sub(r"([\\%_])", r"\\\1", w) + "%"
            args += [w, w]
        return self.db.execute(
            "SELECT url, MAX(title) FROM (SELECT url, title, 1 AS b, 0 AS visits, 0 AS last FROM bookmarks "
            "UNION ALL SELECT url, title, 0, visits, last FROM history) "
            f"WHERE {where} GROUP BY url ORDER BY MAX(b) DESC, MAX(visits) DESC, MAX(last) DESC LIMIT ?",
            (*args, limit)).fetchall()


_CSS = """
:root { color-scheme: light dark; --card: light-dark(#fff, #2b2b30); --dim: light-dark(#666, #aaa); }
body { font: 16px/1.5 system-ui, sans-serif; max-width: 820px; margin: 9vh auto; padding: 0 24px;
       background: light-dark(#f5f5f7, #1d1d20); color: light-dark(#222, #eee); }
h1 { font-size: 34px; margin: 0 0 6px; } p, small { color: var(--dim); }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 12px; margin-top: 28px; }
a { color: inherit; text-decoration: none; overflow-wrap: anywhere; }
.grid a { background: var(--card); border-radius: 12px; padding: 14px 16px; }
a:hover, a:focus-visible { text-decoration: underline; }
.grid b, .grid small { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
li { margin: 10px 0; } ul { list-style: none; padding: 0; } li small { display: block; }
"""


def page(title, body):
    return f"<!DOCTYPE html><meta charset=utf-8><title>{html.escape(title)}</title><style>{_CSS}</style>{body}"


def internal_page(name, store, private=False):
    esc = html.escape
    if name == "history":
        rows = "".join(
            f'<li><a href="{esc(u)}">{esc(t or u)}</a><small>{time.strftime("%d %b %Y, %H:%M", time.localtime(w))}'
            f" · {esc(host_of(u))}</small></li>" for u, t, w in store.recent())
        return page("History", f"<h1>History</h1><ul>{rows or '<p>Nothing here yet.</p>'}</ul>")
    if name == "private" or private:
        return page("Private window", "<h1>Private window</h1><p>History, cookies and site data from this window are "
                    "forgotten when you close it. Downloads and bookmarks are kept.</p>")
    tiles = "".join(f'<a href="{esc(u)}"><b>{esc(t or u)}</b><small>{esc(host_of(u))}</small></a>'
                    for u, t in store.bookmarks())
    hint = "" if tiles else "<p>Press Ctrl+D on any page to bookmark it, and it will show up here.</p>"
    return page("New Tab", f"<h1>Burro</h1><p>Type an address or search above.</p>{hint}<div class=grid>{tiles}</div>")


def error_page(heading, detail, uri):
    esc = html.escape
    retry = f'<p><a href="{esc(uri)}"><b>Try again</b></a></p>' if is_web(uri) else ""
    return page(heading, f"<h1>{esc(heading)}</h1><p>{esc(uri or '')}</p><p>{esc(detail)}</p>{retry}")
