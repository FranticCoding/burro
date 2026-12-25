#!/usr/bin/python3
"""Burro: a small tabbed web browser on WebKitGTK and libadwaita."""
import json
import os
import sys
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango, WebKit

import adblock
import core

APP_ID = "io.github.franticcoding.Burro"
ACTIONS = {  # window action -> shortcuts
    "new-tab": ["<Ctrl>t"], "close-tab": ["<Ctrl>w"], "reopen-tab": ["<Ctrl><Shift>t"],
    "new-window": ["<Ctrl>n"], "new-private-window": ["<Ctrl><Shift>p"],
    "back": ["<Alt>Left"], "forward": ["<Alt>Right"], "reload": ["<Ctrl>r", "F5"],
    "hard-reload": ["<Ctrl><Shift>r"], "home": ["<Alt>Home"],
    "focus-address": ["<Ctrl>l", "<Alt>d"], "bookmark": ["<Ctrl>d"], "history": ["<Ctrl>h"],
    "toggle-ads": ["<Ctrl><Shift>b"],
    "clear-data": ["<Ctrl><Shift>Delete"], "find": ["<Ctrl>f"], "print": ["<Ctrl>p"],
    "zoom-in": ["<Ctrl>plus", "<Ctrl>equal"], "zoom-out": ["<Ctrl>minus"], "zoom-reset": ["<Ctrl>0"],
    "fullscreen": ["F11"], "inspector": ["F12"],
}


class Window(Adw.ApplicationWindow):
    def __init__(self, app, private=False):
        super().__init__(application=app, title="Burro", default_width=1200, default_height=800)
        self.app, self.private, self.closed_tabs = app, private, []
        self.session = WebKit.NetworkSession.new_ephemeral() if private else app.session
        if private:
            app.setup_session(self.session)
            self.add_css_class("private")

        for name in ACTIONS:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, f=getattr(self, "do_" + name.replace("-", "_") + "_"): f())
            self.add_action(action)

        self.back = self.button("go-previous-symbolic", "Back", "back")
        self.forward = self.button("go-next-symbolic", "Forward", "forward")
        self.reload = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Reload")
        self.reload.connect("clicked", self.on_reload_clicked)
        self.shield = self.button("security-high-symbolic", "Ad blocking", "toggle-ads")
        self.star = self.button("non-starred-symbolic", "Bookmark this page", "bookmark")

        self.address = Gtk.Entry(hexpand=True, placeholder_text="Search or enter address",
                                 input_purpose=Gtk.InputPurpose.URL)
        self.address.connect("activate", self.on_address_activate)
        self.address.connect("changed", self.on_address_changed)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_address_key)
        self.address.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: GLib.idle_add(self.address.select_region, 0, -1))
        focus.connect("leave", lambda *_: self.suggestions.popdown())
        self.address.add_controller(focus)
        self.updating_address = False

        self.suggest_list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.suggest_list.connect("row-activated", lambda _l, row: self.open(row.uri))
        self.suggestions = Gtk.Popover(child=self.suggest_list, autohide=False, has_arrow=False, can_focus=False)
        box = Gtk.Box()
        box.append(self.address)
        self.suggestions.set_parent(box)

        menu = Gio.Menu()
        for section in (
            (("New window", "new-window"), ("New private window", "new-private-window")),
            (("History", "history"), ("Reopen closed tab", "reopen-tab"), ("Clear browsing data…", "clear-data")),
            (("Find in page", "find"), ("Print…", "print"), ("Zoom in", "zoom-in"), ("Zoom out", "zoom-out"),
             ("Reset zoom", "zoom-reset"), ("Full screen", "fullscreen"), ("Web inspector", "inspector")),
        ):
            part = Gio.Menu()
            for label, action in section:
                part.append(label, "win." + action)
            menu.append_section(None, part)

        self.download_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, width_request=320,
                                     margin_top=8, margin_bottom=8, margin_start=8, margin_end=8)
        popover = Gtk.Popover(child=self.download_list)
        popover.connect("map", self.on_downloads_shown)
        self.download_button = Gtk.MenuButton(icon_name="folder-download-symbolic", tooltip_text="Downloads",
                                              popover=popover)

        header = Adw.HeaderBar(title_widget=Adw.Clamp(child=box, maximum_size=820, hexpand=True))
        for w in (self.back, self.forward, self.reload):
            header.pack_start(w)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Menu", menu_model=menu))
        header.pack_end(self.download_button)
        header.pack_end(self.button("tab-new-symbolic", "New tab", "new-tab"))
        header.pack_end(self.star)
        header.pack_end(self.shield)
        if private:
            header.pack_start(Gtk.Label(label="Private", css_classes=["heading", "accent"]))

        self.tabs = Adw.TabView(vexpand=True)
        self.tabs.connect("notify::selected-page", lambda *_: self.on_tab_switched())
        self.tabs.connect("close-page", self.on_close_page)
        self.tabs.connect("page-detached", self.on_page_detached)
        self.tabs.connect("create-window", self.on_tab_dragged_out)

        self.find_entry = Gtk.SearchEntry(hexpand=True, placeholder_text="Find in page")
        self.find_entry.connect("search-changed", lambda *_: self.find_text())
        self.find_entry.connect("activate", lambda *_: self.view and self.view.get_find_controller().search_next())
        self.find_entry.connect("next-match", lambda *_: self.view.get_find_controller().search_next())
        self.find_entry.connect("previous-match", lambda *_: self.view.get_find_controller().search_previous())
        self.find_bar = Gtk.SearchBar(child=self.find_entry)
        self.find_bar.connect_entry(self.find_entry)
        self.find_bar.connect("notify::search-mode-enabled", self.on_find_toggled)

        self.hover = Gtk.Label(halign=Gtk.Align.START, valign=Gtk.Align.END, visible=False, can_target=False,
                               ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=90, css_classes=["hover-link"])
        overlay = Gtk.Overlay(child=self.tabs)
        overlay.add_overlay(self.hover)
        self.toasts = Adw.ToastOverlay(child=overlay)
        self.bars = Adw.ToolbarView(content=self.toasts)
        for bar in (header, Adw.TabBar(view=self.tabs), self.find_bar):
            self.bars.add_top_bar(bar)
        self.set_content(self.bars)
        self.connect("notify::fullscreened", lambda *_: self.bars.set_reveal_top_bars(not self.is_fullscreen()))
        self.connect("close-request", self.on_close_request)

    @staticmethod
    def button(icon, tip, action):
        return Gtk.Button(icon_name=icon, tooltip_text=tip, action_name="win." + action)

    # ---- tabs ----
    @property
    def view(self):
        page = self.tabs.get_selected_page()
        return page.get_child() if page else None

    def add_tab(self, uri=None, select=True, related=None, title=None, lazy=False):
        """Open a tab. A lazy tab only loads once it is selected."""
        view = self.app.make_view(self, related)
        parent = self.tabs.get_selected_page() if related or not select else None
        page = self.tabs.add_page(view, parent) if parent else self.tabs.append(view)
        page.set_title(title or "New Tab")
        if lazy:
            view.pending = uri
        elif uri:
            self.app.load(view, uri)
        if select:
            self.tabs.set_selected_page(page)
        return view

    def open(self, uri):
        self.suggestions.popdown()
        view = self.view or self.add_tab()
        self.app.load(view, uri)
        view.grab_focus()

    def on_tab_switched(self):
        view = self.view
        if not view:
            return
        if view.pending:
            uri, view.pending = view.pending, None
            self.app.load(view, uri)
        self.app.blocker.apply(view, self.app.blocks_ads(view))
        self.hover.set_visible(False)
        self.find_bar.set_search_mode(False)
        self.refresh(view, force=True)

    def on_close_page(self, _tabs, page):
        uri = self.app.uri_of(page.get_child())
        if core.is_web(uri):
            self.closed_tabs.append(uri)
        return Gdk.EVENT_PROPAGATE  # let libadwaita finish closing it

    def on_page_detached(self, *_):
        if self.tabs.get_n_pages() == 0:
            GLib.idle_add(lambda: self.tabs.get_n_pages() == 0 and self.close() and None)
        self.app.queue_save()

    def on_tab_dragged_out(self, _tabs):
        if self.private:
            return None  # keep private tabs in their own window
        win = Window(self.app)
        win.present()
        return win.tabs

    def on_close_request(self, *_):
        self.app.save_session()
        self.suggestions.unparent()
        return False

    # ---- toolbar state ----
    def refresh(self, view, force=False):
        """Sync the toolbar with a view, if it is the visible one."""
        page = self.tabs.get_page(view)
        page.set_loading(view.is_loading())
        page.set_title(view.get_title() or core.host_of(self.app.uri_of(view)) or "New Tab")
        page.set_icon(view.get_favicon())
        if view is not self.view:
            return
        uri = self.app.uri_of(view)
        self.set_title(f"{page.get_title()} - Burro")
        self.lookup_action("back").set_enabled(view.can_go_back())
        self.lookup_action("forward").set_enabled(view.can_go_forward())
        self.lookup_action("bookmark").set_enabled(core.is_web(uri))
        loading = view.is_loading()
        self.reload.set_icon_name("process-stop-symbolic" if loading else "view-refresh-symbolic")
        self.reload.set_tooltip_text("Stop" if loading else "Reload")
        self.address.set_progress_fraction(view.get_estimated_load_progress() if loading else 0)
        marked = core.is_web(uri) and self.app.store.is_bookmarked(uri)
        self.star.set_icon_name("starred-symbolic" if marked else "non-starred-symbolic")
        blocking = self.app.blocks_ads(view)
        self.lookup_action("toggle-ads").set_enabled(core.is_web(uri))
        self.shield.set_icon_name("security-high-symbolic" if blocking else "security-low-symbolic")
        self.shield.set_tooltip_text("Ads and trackers are blocked. Click to allow them on this site" if blocking
                                     else "Ads are allowed on this site. Click to block them")
        editing = self.address.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN
        if force or not editing:
            self.updating_address = True
            self.address.set_text("" if uri.startswith(("burro:", "about:blank")) else uri)
            self.updating_address = False
        icon = tip = None
        if uri.startswith("https:"):
            icon, tip = "channel-secure-symbolic", "Encrypted connection"
        elif uri.startswith("http:"):
            icon, tip = "channel-insecure-symbolic", "Not encrypted: others on the network can read this page"
        self.address.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, icon)
        if icon:
            self.address.set_icon_tooltip_text(Gtk.EntryIconPosition.PRIMARY, tip)

    # ---- address bar ----
    def on_address_activate(self, entry):
        row = self.suggest_list.get_selected_row() if self.suggestions.is_visible() else None
        uri = row.uri if row else core.to_uri(entry.get_text())
        if uri:
            self.open(uri)

    def on_address_changed(self, entry):
        if self.updating_address:
            return
        self.suggest_list.remove_all()
        found = self.app.store.suggest(entry.get_text())
        for uri, title in found:
            row = Gtk.ListBoxRow()
            row.uri = uri
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for text, css in ((title or uri, []), (uri, ["caption", "dim-label"])):
                box.append(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=css))
            row.set_child(box)
            self.suggest_list.append(row)
        self.suggest_list.unselect_all()
        if found:
            self.suggestions.set_size_request(max(self.address.get_width(), 200), -1)
            self.suggestions.popup()
        else:
            self.suggestions.popdown()

    def on_address_key(self, _c, key, _code, _mods):
        if key == Gdk.KEY_Escape:
            if self.suggestions.is_visible():
                self.suggestions.popdown()
            elif self.view:
                self.refresh(self.view, force=True)
                self.view.grab_focus()
            return True
        if key in (Gdk.KEY_Down, Gdk.KEY_Up) and self.suggestions.is_visible():
            row = self.suggest_list.get_selected_row()
            i = (row.get_index() if row else -1) + (1 if key == Gdk.KEY_Down else -1)
            target = self.suggest_list.get_row_at_index(i) if i >= 0 else None
            if target or i < 0:
                self.suggest_list.select_row(target)
            return True
        return False

    # ---- actions ----
    def do_new_tab_(self):
        self.add_tab(core.HOME)
        self.address.grab_focus()

    def do_close_tab_(self):
        if page := self.tabs.get_selected_page():
            self.tabs.close_page(page)

    def do_reopen_tab_(self):
        if self.closed_tabs:
            self.add_tab(self.closed_tabs.pop())

    def do_new_window_(self):
        self.app.new_window()

    def do_new_private_window_(self):
        self.app.new_window(private=True)

    def do_back_(self):
        self.view.go_back()

    def do_forward_(self):
        self.view.go_forward()

    def do_reload_(self):
        self.view.reload()

    def do_hard_reload_(self):
        self.view.reload_bypass_cache()

    def do_home_(self):
        self.open(core.HOME)

    def do_history_(self):
        self.add_tab("burro:history")

    def do_focus_address_(self):
        self.address.grab_focus()

    def do_print_(self):
        WebKit.PrintOperation.new(self.view).run_dialog(self)

    def do_zoom_in_(self):
        self.view.set_zoom_level(min(self.view.get_zoom_level() + 0.1, 5))

    def do_zoom_out_(self):
        self.view.set_zoom_level(max(self.view.get_zoom_level() - 0.1, 0.3))

    def do_zoom_reset_(self):
        self.view.set_zoom_level(1)

    def do_fullscreen_(self):
        self.unfullscreen() if self.is_fullscreen() else self.fullscreen()

    def do_inspector_(self):
        self.view.get_inspector().show()

    def on_reload_clicked(self, _b):
        self.view.stop_loading() if self.view.is_loading() else self.view.reload()

    def do_bookmark_(self):
        uri = self.app.uri_of(self.view)
        added = self.app.store.toggle_bookmark(uri, self.view.get_title())
        self.toasts.add_toast(Adw.Toast(title="Bookmark added" if added else "Bookmark removed", timeout=2))
        self.refresh(self.view)

    def do_toggle_ads_(self):
        blocking = self.app.toggle_ads(self.view)
        host = core.host_of(self.app.uri_of(self.view))
        self.toasts.add_toast(Adw.Toast(title=f"Ads {'blocked' if blocking else 'allowed'} on {host}",
                                        use_markup=False, timeout=3))

    def do_clear_data_(self):
        dialog = Adw.AlertDialog(heading="Clear browsing data?",
                                 body="This deletes your history, cookies, cache and site data, and signs you out of "
                                      "websites. Bookmarks and downloaded files are kept.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Clear data")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, r: r == "clear" and self.app.clear_data(self))
        dialog.present(self)

    # ---- find ----
    def do_find_(self):
        self.find_bar.set_search_mode(True)
        self.find_entry.grab_focus()

    def find_text(self):
        finder, text = self.view.get_find_controller(), self.find_entry.get_text()
        if text:
            finder.search(text, WebKit.FindOptions.CASE_INSENSITIVE | WebKit.FindOptions.WRAP_AROUND, 1000)
        else:
            finder.search_finish()

    def on_find_toggled(self, bar, _p):
        if not bar.get_search_mode() and self.view:
            self.view.get_find_controller().search_finish()

    # ---- downloads ----
    def on_downloads_shown(self, popover):
        self.fill_downloads()
        GLib.timeout_add(500, lambda: popover.get_mapped() and (self.fill_downloads() or True))

    def fill_downloads(self):
        while child := self.download_list.get_first_child():
            self.download_list.remove(child)
        if not self.app.downloads:
            self.download_list.append(Gtk.Label(label="No downloads yet", css_classes=["dim-label"]))
        for item in reversed(self.app.downloads[-8:]):
            row = Gtk.Box(spacing=8)
            info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER, spacing=4)
            info.append(Gtk.Label(label=item["name"], xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE))
            row.append(info)
            if item["state"] == "active":
                info.append(Gtk.ProgressBar(fraction=item["download"].get_estimated_progress()))
                button = Gtk.Button(icon_name="process-stop-symbolic", tooltip_text="Cancel")
                button.connect("clicked", lambda _b, d=item["download"]: d.cancel())
                row.append(button)
            else:
                info.append(Gtk.Label(label=item["state"], xalign=0, wrap=True, css_classes=["caption", "dim-label"]))
                if item["state"] == "Finished":
                    button = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show in folder")
                    button.connect("clicked", lambda _b, p=item["path"]: self.show_in_folder(p))
                    row.append(button)
            self.download_list.append(row)

    def show_in_folder(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).open_containing_folder(self, None, None)


class Browser(Adw.Application):
    def __init__(self, data_dir=None, cache_dir=None, download_dir=None, flags=Gio.ApplicationFlags.HANDLES_OPEN,
                 fetch_list=adblock.download):
        super().__init__(application_id=APP_ID, flags=flags)
        self.data = Path(data_dir or Path(GLib.get_user_data_dir()) / "burro")
        self.cache = Path(cache_dir or Path(GLib.get_user_cache_dir()) / "burro")
        self.download_dir = Path(download_dir or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
                                 or Path.home())
        self.downloads, self.save_timer = [], 0
        self.fetch_list = fetch_list

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = core.Store(self.data / "burro.db")
        self.session = WebKit.NetworkSession.new(str(self.data / "webkit"), str(self.cache))
        self.session.get_cookie_manager().set_persistent_storage(
            str(self.data / "cookies.sqlite"), WebKit.CookiePersistentStorage.SQLITE)
        self.setup_session(self.session)
        self.ads_allowed = self.store.ads_allowed()
        self.ads_allowed_private = set()  # choices made in private windows are never saved
        self.blocker = adblock.Blocker(self.data / "adblock", self.on_filters_ready, self.fetch_list)
        self.blocker.start()

        context = WebKit.WebContext.get_default()
        context.register_uri_scheme("burro", self.serve_internal)
        # Websites must not be able to embed or link into Burro's own pages.
        context.get_security_manager().register_uri_scheme_as_display_isolated("burro")

        self.settings = WebKit.Settings(enable_developer_extras=True, enable_smooth_scrolling=True,
                                        enable_back_forward_navigation_gestures=True)
        css = Gtk.CssProvider()
        css.load_from_string(".hover-link { background: @popover_bg_color; color: @popover_fg_color; padding: 3px 9px;"
                             " border-top-right-radius: 8px; font-size: 0.9em; }"
                             " window.private headerbar { background: #3b2a55; color: white; }")
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, keys in ACTIONS.items():
            self.set_accels_for_action("win." + name, keys)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: (self.save_session(), self.quit()))
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Ctrl>q"])

    def do_activate(self):
        if self.get_windows():
            self.get_active_window().present()
        else:
            self.new_window(restore=True)

    def do_open(self, files, _n, _hint):
        win = next((w for w in self.get_windows() if isinstance(w, Window) and not w.private), None)
        win = win or self.new_window(restore=True, blank=False)
        for f in files:
            win.add_tab(f.get_uri())
        win.present()

    def new_window(self, private=False, restore=False, blank=True):
        win = Window(self, private)
        for uri, title in self.load_session() if restore else []:
            win.add_tab(uri, select=False, title=title, lazy=True)
        if win.tabs.get_n_pages():
            win.on_tab_switched()
        elif blank:
            win.add_tab("burro:private" if private else core.HOME)
        win.present()
        if not win.view or not core.is_web(self.uri_of(win.view)):
            win.address.grab_focus()
        return win

    # ---- session ----
    def queue_save(self):
        if not self.save_timer:
            self.save_timer = GLib.timeout_add_seconds(3, self.save_session)

    def save_session(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = 0
        windows = [w for w in self.get_windows() if isinstance(w, Window) and not w.private]
        if windows:
            tabs = []
            for w in windows:
                for page in w.tabs.get_pages():
                    uri = self.uri_of(page.get_child())
                    if core.is_web(uri):
                        tabs.append([uri, page.get_title()])
            tmp = self.data / "session.json.tmp"
            tmp.write_text(json.dumps(tabs), encoding="utf-8")
            os.replace(tmp, self.data / "session.json")
        return GLib.SOURCE_REMOVE

    def load_session(self):
        try:
            return [(u, t) for u, t in json.loads((self.data / "session.json").read_text("utf-8")) if core.is_web(u)]
        except (OSError, ValueError, TypeError, AttributeError):
            return []

    def clear_data(self, win):
        self.store.clear_history()
        manager = self.session.get_website_data_manager()

        def done(m, result):
            try:
                m.clear_finish(result)
                text = "Browsing data cleared"
            except GLib.Error as e:
                text = f"Could not clear everything: {e.message}"
            win.toasts.add_toast(Adw.Toast(title=text, use_markup=False))
        manager.clear(WebKit.WebsiteDataTypes.ALL, 0, None, done)

    # ---- web views ----
    def setup_session(self, session):
        session.set_itp_enabled(True)  # limits cross-site tracking
        session.get_website_data_manager().set_favicons_enabled(True)
        session.connect("download-started", self.on_download)

    def make_view(self, win, related=None):
        # Each tab has its own content manager so ad blocking can be switched per site. The exception is
        # tabs opened by a page: WebKit always uses the opener's manager for those, so share it openly.
        manager = related.get_user_content_manager() if related else WebKit.UserContentManager()
        common = {"settings": self.settings, "user_content_manager": manager}
        view = (WebKit.WebView(related_view=related, **common) if related
                else WebKit.WebView(network_session=win.session, **common))
        view.private, view.pending, view.target = win.private, None, None
        view.loading_error = view.is_error = False
        self.blocker.apply(view, True)
        for prop in ("title", "uri", "favicon", "estimated-load-progress", "is-loading"):
            view.connect("notify::" + prop, self.on_view_changed)
        view.connect("load-changed", self.on_load_changed)
        view.connect("load-failed", self.on_load_failed)
        view.connect("load-failed-with-tls-errors", self.on_tls_failed)
        view.connect("web-process-terminated", self.on_crash)
        view.connect("create", self.on_create)
        view.connect("close", self.on_view_close)
        view.connect("decide-policy", self.on_policy)
        view.connect("permission-request", self.on_permission)
        view.connect("mouse-target-changed", self.on_hover)
        return view

    @staticmethod
    def uri_of(view):
        return view.pending or view.get_uri() or ""

    def on_view_changed(self, view, prop):
        win = view.get_root()
        if isinstance(win, Window):
            win.refresh(view)
        if prop.name == "title" and view.get_title() and not view.private and not view.is_error:
            self.store.set_title(view.get_uri(), view.get_title())

    # ---- ad blocking ----
    def load(self, view, uri):
        """Load an address with the right filters in place before the first request goes out."""
        view.target = uri
        self.blocker.apply(view, self.blocks_ads(view))
        view.load_uri(uri)

    def blocks_ads(self, view):
        host = core.host_of(view.target or self.uri_of(view))
        return host not in self.ads_allowed and not (view.private and host in self.ads_allowed_private)

    def toggle_ads(self, view):
        """Switch blocking for the view's site and reload; returns True if ads are now blocked."""
        host, allow = core.host_of(self.uri_of(view)), self.blocks_ads(view)
        if view.private:
            (self.ads_allowed_private.add if allow else self.ads_allowed_private.discard)(host)
        if not view.private or not allow and host in self.ads_allowed:
            (self.ads_allowed.add if allow else self.ads_allowed.discard)(host)
            self.store.set_ads_allowed(host, allow)
        self.blocker.apply(view, not allow)
        view.reload()
        return not allow

    def on_filters_ready(self):
        for win in self.get_windows():
            if isinstance(win, Window):
                for page in win.tabs.get_pages():
                    self.blocker.apply(page.get_child(), self.blocks_ads(page.get_child()))

    def on_load_changed(self, view, event):
        if event == WebKit.LoadEvent.COMMITTED:
            view.target = None
        # The address can still be blank when a load starts, which says nothing about the site.
        if event != WebKit.LoadEvent.FINISHED and core.is_web(view.target or view.get_uri()):
            self.blocker.apply(view, self.blocks_ads(view))
        if event == WebKit.LoadEvent.STARTED:
            view.is_error, view.loading_error = view.loading_error, False
        elif event == WebKit.LoadEvent.COMMITTED:
            if not view.private:
                if not view.is_error:
                    self.store.visit(view.get_uri())
                self.queue_save()
        win = view.get_root()
        if isinstance(win, Window):
            win.refresh(view)

    def show_error(self, view, heading, detail, uri):
        view.loading_error = True
        view.load_alternate_html(core.error_page(heading, detail, uri), uri, None)
        return True

    def on_load_failed(self, view, _event, uri, error):
        if view.target == uri:
            view.target = None
        if (error.matches(WebKit.NetworkError.quark(), WebKit.NetworkError.CANCELLED)
                or error.matches(WebKit.PolicyError.quark(), WebKit.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE)):
            return False
        return self.show_error(view, "This page could not be loaded", error.message, uri)

    def on_tls_failed(self, view, uri, _cert, _errors):
        return self.show_error(view, "This connection is not secure",
                               "The site's security certificate is not valid, so someone could be impersonating it. "
                               "Burro did not open the page.", uri)

    def on_crash(self, view, _reason):
        self.show_error(view, "This page stopped working", "The page's process crashed or ran out of memory.",
                        view.get_uri() or core.HOME)

    def on_create(self, view, _action):
        return view.get_root().add_tab(related=view)

    def on_view_close(self, view):
        win = view.get_root()
        if isinstance(win, Window):
            win.tabs.close_page(win.tabs.get_page(view))

    def on_policy(self, view, decision, kind):
        if kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri()
            new_tab = action.get_mouse_button() == 2 or (
                action.get_mouse_button() == 1 and action.get_modifiers() & Gdk.ModifierType.CONTROL_MASK)
            if new_tab and action.get_navigation_type() == WebKit.NavigationType.LINK_CLICKED and core.is_web(uri):
                view.get_root().add_tab(uri, select=False)
                decision.ignore()
                return True
        elif kind == WebKit.PolicyDecisionType.RESPONSE and not decision.is_mime_type_supported():
            decision.download()
            return True
        return False

    def on_permission(self, view, request):
        if isinstance(request, WebKit.PointerLockPermissionRequest):
            request.allow()
            return True
        if isinstance(request, WebKit.GeolocationPermissionRequest):
            what = "know your location"
        elif isinstance(request, WebKit.NotificationPermissionRequest):
            what = "send you notifications"
        elif isinstance(request, WebKit.UserMediaPermissionRequest):
            parts = [n for n, on in (("microphone", WebKit.user_media_permission_is_for_audio_device(request)),
                                     ("camera", WebKit.user_media_permission_is_for_video_device(request))) if on]
            what = "use your " + " and ".join(parts) if parts else "capture your screen"
        else:
            request.deny()
            return True
        dialog = Adw.AlertDialog(heading=f"Allow this site to {what}?", body=core.host_of(view.get_uri()))
        dialog.add_response("deny", "Don't allow")
        dialog.add_response("allow", "Allow")
        dialog.set_close_response("deny")
        dialog.connect("response", lambda _d, r: request.allow() if r == "allow" else request.deny())
        dialog.present(view)
        return True

    def on_hover(self, view, hit, _mods):
        win = view.get_root()
        if isinstance(win, Window):
            link = hit.get_link_uri() if hit.context_is_link() else None
            win.hover.set_text(link or "")
            win.hover.set_visible(bool(link))

    def serve_internal(self, request):
        view = request.get_web_view()
        text = core.internal_page(request.get_path(), self.store, bool(view and view.private))
        data = GLib.Bytes.new(text.encode())
        request.finish(Gio.MemoryInputStream.new_from_bytes(data), data.get_size(), "text/html")

    # ---- downloads ----
    def on_download(self, _session, download):
        item = {"download": download, "name": "Starting…", "path": None, "state": "active"}
        self.downloads.append(item)

        def decide(d, suggested):
            item["path"] = core.unique_path(self.download_dir, suggested)
            item["name"] = item["path"].name
            d.set_destination(str(item["path"]))
            self.toast(f"Downloading {item['name']}")
            return True

        def failed(_d, error):
            item["state"] = "Cancelled" if error.matches(
                WebKit.DownloadError.quark(), WebKit.DownloadError.CANCELLED_BY_USER) else f"Failed: {error.message}"
            self.toast(f"{item['name']}: {item['state'].lower()}")

        def finished(_d):
            if item["state"] == "active":
                item["state"] = "Finished"
                self.toast(f"Downloaded {item['name']}")

        download.connect("decide-destination", decide)
        download.connect("failed", failed)
        download.connect("finished", finished)

    def toast(self, text):
        win = self.get_active_window()
        if isinstance(win, Window):
            win.toasts.add_toast(Adw.Toast(title=text, use_markup=False, timeout=3))


if __name__ == "__main__":
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Burro")
    args = [sys.argv[0]] + [core.to_uri(a) or a for a in sys.argv[1:]]
    sys.exit(Browser().run(args))
