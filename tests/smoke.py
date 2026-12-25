"""End-to-end test: drives the real browser against a local server with a temporary profile.
Usage: python3 tests/smoke.py [folder for screenshots]"""
import json, sys, tempfile, threading, time, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import burro, core, testsite
from burro import Gio, GLib, Gtk

SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
server = testsite.serve()
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{server.server_port}"
tmp = tempfile.TemporaryDirectory()
T = Path(tmp.name)
(T / "dl").mkdir()
app = burro.Browser(T / "data", T / "cache", T / "dl", Gio.ApplicationFlags.NON_UNIQUE,
                    fetch_list=lambda url: testsite.PAGES["/lists/" + url.rpartition("/")[2]])
results = []

def check(name, ok, info=""):
    results.append(bool(ok))
    print("PASS" if ok else "FAIL", name, "" if ok else info, flush=True)

def shot(win, name):
    if SHOTS:
        paint = Gtk.WidgetPaintable.new(win)
        snap = Gtk.Snapshot()
        paint.snapshot(snap, win.get_width(), win.get_height())
        node = snap.to_node()
        if node:
            win.get_renderer().render_texture(node, None).save_to_png(str(SHOTS / f"{name}.png"))

def js(view, code):
    out = []
    def done(v, r):
        try: out.append(v.evaluate_javascript_finish(r).to_string())
        except GLib.Error as e: out.append("ERR " + e.message)
    view.evaluate_javascript(code, -1, None, None, None, done)
    return out

def js_later(view, code, out):
    """Queue an evaluation whose result is appended to out; for polling until a page settles."""
    def done(v, r):
        try: out.append(v.evaluate_javascript_finish(r).to_string())
        except GLib.Error: pass  # page is mid-reload
    view.evaluate_javascript(code, -1, None, None, None, done)
    return []

def act(win, name): win.lookup_action(name).activate(None)
def loaded(v, title): return lambda: v.get_title() == title and not v.is_loading()

def steps():
    yield lambda: app.get_active_window() and app.get_active_window().view
    win = app.get_active_window()
    ok = yield loaded(win.view, "New Tab")
    check("start page", ok, win.view.get_title())
    win.address.set_text(BASE + "/"); win.address.emit("activate")
    ok = yield loaded(win.view, "Page One")
    check("address bar loads page", ok and win.address.get_text() == BASE + "/", win.address.get_text())
    check("history recorded with title", app.store.suggest("Page One"))
    out = js(win.view, "document.querySelector('a').click()")
    ok = yield loaded(win.view, "Page Two"); check("link click", ok)
    act(win, "back"); ok = yield loaded(win.view, "Page One"); check("back", ok)
    act(win, "forward"); ok = yield loaded(win.view, "Page Two"); check("forward", ok)
    act(win, "back"); yield loaded(win.view, "Page One")

    counts = []
    win.view.get_find_controller().connect("found-text", lambda _f, n: counts.append(n))
    act(win, "find"); win.find_entry.set_text("burro")
    ok = yield lambda: counts; check("find in page", ok and counts[-1] == 3, counts)
    win.find_bar.set_search_mode(False)
    act(win, "zoom-in"); check("zoom", abs(win.view.get_zoom_level() - 1.1) < .01); act(win, "zoom-reset")

    act(win, "bookmark"); check("bookmark", app.store.is_bookmarked(BASE + "/"))
    win.address.grab_focus(); win.address.set_text("page")
    ok = yield lambda: win.suggestions.get_mapped(); check("suggestions shown", ok)
    yield 0.5
    shot(win, "page"); win.suggestions.popdown()

    first = win.view
    act(win, "new-tab"); ok = yield loaded(win.view, "New Tab")
    check("new tab", ok and win.tabs.get_n_pages() == 2 and win.address.get_text() == "")
    yield 0.5
    shot(win, "start")
    win.open(BASE + "/two"); yield loaded(win.view, "Page Two")
    act(win, "close-tab"); ok = yield lambda: win.tabs.get_n_pages() == 1; check("close tab", ok and win.view is first)
    act(win, "reopen-tab"); ok = yield loaded(win.view, "Page Two"); check("reopen tab", ok)

    win.open(BASE + "/popup"); yield loaded(win.view, "Popup")
    n = win.tabs.get_n_pages(); js(win.view, "window.open('/two'); 1"); yield 1.0
    # evaluate_javascript counts as a user gesture, so this exercises the "create" path
    check("window.open makes a tab", win.tabs.get_n_pages() == n + 1, win.tabs.get_n_pages())

    win.open(BASE + "/file")
    ok = yield lambda: app.downloads and app.downloads[-1]["state"] != "active"
    check("download", ok and app.downloads[-1]["state"] == "Finished" and (T / "dl/test.bin").stat().st_size == 50000, app.downloads)

    win.open(BASE + "/frame"); yield loaded(win.view, "Frame"); yield 0.5
    out = js(win.view, "let r; try { r = String(document.getElementById('f').contentDocument?.body?.innerText || '') } catch (e) { r = '' } r")
    yield lambda: out; check("sites cannot read internal pages", out and "History" not in out[0], out)

    ok = yield lambda: len(app.blocker.filters) == 2 and not app.blocker.busy
    check("ad filters compiled", ok)
    probe = "[!!window.adLoaded, getComputedStyle(p).display, getComputedStyle(q).display].join()"
    win.open(BASE + "/ads"); yield loaded(win.view, "Ads"); yield 0.3
    out = js(win.view, probe); yield lambda: out
    check("ad script blocked, ad box hidden", out == ["false,none,block"], out)
    shot(win, "ads")
    act(win, "toggle-ads"); out = []
    yield lambda: "true,block,block" in out or js_later(win.view, probe, out)
    out = out[-1:]
    check("ads allowed on this site", out == ["true,block,block"] and app.store.ads_allowed() == {"127.0.0.1"}, out)
    for where in ("new tab", "start page"):
        if where == "new tab": act(win, "new-tab")
        else: win.open(core.HOME)
        yield loaded(win.view, "New Tab")
        win.open(BASE + "/ads"); yield loaded(win.view, "Ads"); yield 0.3
        out = js(win.view, probe); yield lambda: out
        check(f"still allowed when visited from {where}", out == ["true,block,block"], out)
    act(win, "toggle-ads"); out = []
    yield lambda: "false,none,block" in out or js_later(win.view, probe, out)
    out = out[-1:]
    check("blocking back on", out == ["false,none,block"] and not app.store.ads_allowed(), out)

    act(win, "history"); ok = yield loaded(win.view, "History"); check("history page", ok)
    win.open("http://127.0.0.1:1/"); ok = yield loaded(win.view, "This page could not be loaded")
    check("error page", ok, win.view.get_title())
    check("failed page not in history", not app.store.suggest("127.0.0.1:1/"))
    shot(win, "error")

    js(first, "document.cookie='a=b; max-age=9999'"); yield 0.5
    before = len(app.store.recent())
    act(win, "new-private-window"); yield lambda: app.get_active_window() is not win
    priv = next(w for w in app.get_windows() if getattr(w, "private", False))
    yield loaded(priv.view, "Private window")
    priv.open(BASE + "/cookie"); ok = yield loaded(priv.view, "Cookie")
    out = js(priv.view, "'[' + document.cookie + ']'"); yield lambda: out
    check("private window: separate cookies", ok and out == ["[]"], out)
    check("private window: no history", len(app.store.recent()) == before)
    yield 0.3
    shot(priv, "private")
    app.save_session()
    saved = [u for u, _ in json.loads((T / "data/session.json").read_text())]
    check("session saved without private tabs", BASE + "/" in saved and BASE + "/cookie" not in saved, saved)
    priv.close(); yield lambda: priv not in app.get_windows()

    again = app.new_window(restore=True)
    views = [p.get_child() for p in again.tabs.get_pages()]
    ok = yield lambda: views[0].get_title() == "Page One"
    check("session restore, other tabs lazy", ok and len(views) == len(saved) and all(v.pending for v in views[1:]))
    app.clear_data(again); yield 1.0
    check("clear data", app.store.recent() == [] and app.store.is_bookmarked(BASE + "/"))

def drive(gen, value=None):
    try:
        cond = gen.send(value)
    except StopIteration:
        return finish()
    except Exception:
        traceback.print_exc(); results.append(False)
        return finish()
    start = time.monotonic()
    def poll():
        spent = time.monotonic() - start
        if isinstance(cond, float):
            if spent < cond: return True
            drive(gen, True)
        elif cond(): drive(gen, True)
        elif spent > 6: drive(gen, False)
        else: return True
        return False
    GLib.timeout_add(40, poll)

def finish():
    print(f"{sum(results)}/{len(results)} passed", flush=True)
    app.quit()

app.connect("activate", lambda *_: GLib.idle_add(lambda: drive(steps()) and None))
app.run([])
tmp.cleanup()
sys.exit(0 if results and all(results) else 1)
