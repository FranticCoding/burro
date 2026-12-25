"""Converts Adblock Plus filter lists to WebKit content-blocker rules, and keeps them up to date."""
import json
import re
import threading
import time
import urllib.request
from pathlib import Path

LISTS = {
    "easylist": "https://easylist.to/easylist/easylist.txt",
    "easyprivacy": "https://easylist.to/easylist/easyprivacy.txt",
}
MAX_AGE = 4 * 86400       # the lists ask to be refreshed every 4 days
MAX_RULES = 150_000       # WebKit's limit per compiled list
MAX_BYTES = 30_000_000
VERSION = 1               # bump when the conversion changes, to force a rebuild

_COSMETIC = re.compile(r"#(@?)#")
_UNSUPPORTED_COSMETIC = re.compile(r"#@?[?$%]@?\$?#")
_TYPES = {"script": "script", "image": "image", "stylesheet": "style-sheet", "font": "font", "media": "media",
          "xmlhttprequest": "fetch", "websocket": "websocket", "ping": "ping", "other": "other"}
_ALL = sorted(set(_TYPES.values()))
_IGNORE = {"type": "ignore-previous-rules"}


def _domains(items, sep):
    """Split a domain list into (included, excluded), or None if it cannot be expressed."""
    include, exclude, dropped = [], [], False
    for d in filter(None, items.lower().split(sep)):
        target = exclude if d[0] == "~" else include
        try:
            d = d.lstrip("~").encode("idna").decode()
        except UnicodeError:
            d = "*"
        if not re.fullmatch(r"[a-z0-9.-]+", d):
            dropped = dropped or target is include
            continue
        target.append("*" + d)
    return None if dropped and not include else (include, exclude)


def _scoped(trigger, domains):
    include, exclude = domains
    if include:  # WebKit cannot combine both; the included domains are the narrower test
        trigger["if-domain"] = include
    elif exclude:
        trigger["unless-domain"] = exclude
    return trigger


def _url_regex(pattern):
    """Translate an ABP address pattern to WebKit's limited regex syntax."""
    start = end = ""
    if pattern.startswith("||"):
        start, pattern = r"^[^:]+://+([^:/]+\.)?", pattern[2:]
    elif pattern.startswith("|"):
        start, pattern = "^", pattern[1:]
    if pattern.endswith("|"):
        end, pattern = "$", pattern[:-1]
    pattern = pattern.rstrip("*") if not end else pattern
    pattern = pattern.lstrip("*") if not start else pattern
    if not pattern.isascii() or not re.search(r"[A-Za-z0-9]", pattern):
        return None
    if pattern.endswith("^") and not end:
        pattern = pattern[:-1]
        # After a bare host a separator always exists; elsewhere it may also be the end of the address.
        end = "[:/]" if start.endswith("?") and re.fullmatch(r"[\w.-]+", pattern) else r"([^a-zA-Z0-9_.%-].*)?$"
    body = "".join(".*" if c == "*" else "[^a-zA-Z0-9_.%-]" if c == "^" else
                   c if c.isalnum() or c in "_-/:%&=,;~!@#<>'\" " else "\\" + c for c in pattern)
    return start + body + end


def _network(line):
    """Convert one address rule to (phase, rule), or None if WebKit cannot express it."""
    allow = line.startswith("@@")
    line = line[2:] if allow else line
    pattern, options = line, ""
    if m := re.search(r"\$(~?[a-z][\w-]*(?:=[^,]*)?(?:,~?[a-z][\w-]*(?:=[^,]*)?)*)$", line):
        pattern, options = line[:m.start()], m[1]
    if len(pattern) > 1 and pattern[0] == pattern[-1] == "/":
        return None  # raw regular expressions use syntax WebKit lacks
    regex = _url_regex(pattern)
    if not regex:
        return None

    trigger, types, excluded, page_level, important, child = {"url-filter": regex}, set(), set(), set(), False, False
    skipped_type = False
    for opt in filter(None, options.split(",")):
        name = opt.lstrip("~")
        if name in _TYPES:
            (excluded if opt[0] == "~" else types).add(_TYPES[name])
        elif opt in ("third-party", "3p"):
            trigger["load-type"] = ["third-party"]
        elif opt in ("~third-party", "1p", "first-party"):
            trigger["load-type"] = ["first-party"]
        elif opt.startswith("domain="):
            domains = _domains(opt[7:], "|")
            if domains is None:
                return None
            _scoped(trigger, domains)
        elif opt == "match-case":
            trigger["url-filter-is-case-sensitive"] = True
        elif opt == "important":
            important = True
        elif opt == "subdocument":
            child = True
        elif opt in ("popup", "object") or (opt == "document" and not allow):
            skipped_type = True
        elif allow and opt in ("document", "elemhide", "generichide"):
            page_level.add(opt)
        elif opt in ("~subdocument", "~object", "~document", "~popup"):
            pass
        else:
            return None

    if page_level:  # "allow" rules that switch off filtering for a whole site
        host = re.fullmatch(r"\|\|([a-z0-9.-]+)\^?", pattern.lower())
        if not host:
            return None
        phase = "allow-page" if "document" in page_level else "allow-hiding" if "elemhide" in page_level \
            else "allow-generic"
        return phase, {"trigger": {"url-filter": ".*", "if-domain": ["*" + host[1]]}, "action": _IGNORE}

    if types:
        trigger["resource-type"] = sorted(types)
    elif child:
        trigger["resource-type"], trigger["load-context"] = ["document"], ["child-frame"]
    elif skipped_type:
        return None
    else:  # never block a page the user navigates to, only what it loads
        trigger["resource-type"] = [t for t in _ALL if t not in excluded]
    action = _IGNORE if allow else {"type": "block"}
    return ("allow" if allow else "important" if important else "block"), {"trigger": trigger, "action": action}


def convert(texts):
    """Convert {name: list text} to {name: [rules]}.

    WebKit applies rules in order and an exception only cancels rules before it in the same list,
    so each list gets every list's exceptions, and rules are arranged by phase.
    """
    phases = ("hide-generic", "allow-generic", "hide", "allow-hiding", "block", "allow", "important", "allow-page")
    out = {name: {p: [] for p in phases} for name in texts}
    shared = {p: [] for p in phases if p.startswith("allow")}
    unhide, generic = {}, []
    for name, text in texts.items():
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] in "![":
                continue
            if _UNSUPPORTED_COSMETIC.search(line):
                continue
            if m := _COSMETIC.search(line):
                domains, selector = _domains(line[:m.start()], ","), line[m.end():]
                if domains is None or ":-abp-" in selector or "+js(" in selector:
                    continue
                if m[1]:
                    unhide.setdefault(selector, []).extend(domains[0])
                elif domains[0]:
                    out[name]["hide"].append((selector, domains))
                else:
                    generic.append((name, selector, domains[1]))
            elif found := _network(line):
                phase, rule = found
                (shared if phase in shared else out[name])[phase].append(rule)

    def hide(selector, domains):
        return {"trigger": _scoped({"url-filter": ".*"}, domains),
                "action": {"type": "css-display-none", "selector": selector}}

    for name, selector, exclude in generic:
        out[name]["hide-generic"].append(hide(selector, ([], exclude + unhide.get(selector, []))))
    for rules in out.values():
        kept = []
        for selector, (include, exclude) in rules["hide"]:
            include = [d for d in include if d not in unhide.get(selector, ())]
            if include:
                kept.append(hide(selector, (include, exclude)))
        rules["hide"] = kept
        rules.update(shared)
    return {name: [r for p in phases for r in rules[p]][:MAX_RULES] for name, rules in out.items()}


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(MAX_BYTES + 1)
    text = data.decode("utf-8", "replace")
    if len(data) > MAX_BYTES or not text.startswith("[Adblock"):
        raise ValueError(f"{url} did not return a filter list")
    return text


class Blocker:
    """Compiles filter lists in the background and hands them to web views."""

    def __init__(self, folder, on_ready, fetch=download):
        from gi.repository import GLib, WebKit
        self.GLib, self.on_ready, self.fetch = GLib, on_ready, fetch
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.stamp = self.folder / "updated.json"
        self.store = WebKit.UserContentFilterStore.new(str(self.folder / "compiled"))
        self.filters, self.busy = {}, False

    def start(self):
        for name in LISTS:
            self.store.load(name, None, self._loaded, name)
        self.update_if_old()
        self.GLib.timeout_add_seconds(3600, lambda: self.update_if_old() or True)

    def update_if_old(self):
        try:
            info = json.loads(self.stamp.read_text())
            fresh = info["version"] == VERSION and 0 <= time.time() - info["time"] < MAX_AGE
        except (OSError, ValueError, KeyError, TypeError):
            fresh = False
        if not fresh and not self.busy:
            self.busy = True
            threading.Thread(target=self._build, daemon=True).start()

    def _build(self):  # worker thread
        try:
            rules = convert({name: self.fetch(url) for name, url in LISTS.items()})
            blobs = {name: json.dumps(r, separators=(",", ":")).encode() for name, r in rules.items()}
            self.GLib.idle_add(self._compile, blobs)
        except Exception as e:  # offline or bad data: keep the lists we have, retry within the hour
            print(f"Ad blocker: could not update filter lists: {e}")
            self.GLib.idle_add(self._done)

    def _compile(self, blobs):  # one at a time, to limit memory use
        if not blobs:
            self.stamp.write_text(json.dumps({"version": VERSION, "time": time.time()}))
            return self._done()
        name = next(iter(blobs))

        def saved(store, result):
            try:
                self._use(name, store.save_finish(result))
            except self.GLib.Error as e:
                print(f"Ad blocker: could not compile {name}: {e.message}")
                self._done()
                return
            del blobs[name]
            self._compile(blobs)
        self.store.save(name, self.GLib.Bytes.new(blobs[name]), None, saved)
        return False

    def _done(self):
        self.busy = False
        return False

    def _loaded(self, store, result, name):
        try:
            compiled = store.load_finish(result)
        except self.GLib.Error:
            return  # not built yet
        if name not in self.filters:
            self._use(name, compiled)

    def _use(self, name, compiled):
        self.filters[name] = compiled
        self.on_ready()

    def apply(self, view, enabled):
        """Turn filtering on or off for a view; cheap if nothing changed."""
        wanted = tuple(self.filters.values()) if enabled else ()
        manager = view.get_user_content_manager()
        if getattr(manager, "active_filters", ()) != wanted:
            manager.remove_all_filters()
            for f in wanted:
                manager.add_filter(f)
            manager.active_filters = wanted
