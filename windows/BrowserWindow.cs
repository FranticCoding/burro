using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace Burro;

public class Tab
{
    public readonly WebView2 View = new() { Visibility = Visibility.Hidden };
    public readonly Image Icon = new() { Width = 16, Height = 16, Margin = new Thickness(0, 0, 8, 0) };
    public readonly TextBlock Label = new() { Width = 140, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center };
    public readonly ListBoxItem Header;
    public readonly Button Close = new() { Content = "\uE8BB", FontFamily = BrowserWindow.Symbols, FontSize = 9, Padding = new Thickness(6), ToolTip = "Close tab", Focusable = false };
    public string? Pending;          // address of a restored tab that has not been loaded yet
    public string Requested = "";    // where the page itself is heading, so its own request is never blocked
    public bool Loading;
    public Task Ready = Task.CompletedTask;

    public Tab()
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal };
        row.Children.Add(Icon);
        row.Children.Add(Label);
        row.Children.Add(Close);
        Header = new ListBoxItem { Content = row, Tag = this, Padding = new Thickness(10, 4, 4, 4), Focusable = false };
    }

    public CoreWebView2? Core => View.CoreWebView2;
    public string Url => Pending ?? Core?.Source ?? "";
    public string Title { get => Label.Text; set => Header.ToolTip = Label.Text = value; }
}

public class BrowserWindow : Window
{
    public static readonly FontFamily Symbols = new("Segoe Fluent Icons, Segoe MDL2 Assets");
    static App App => App.Current;

    public bool IsPrivate { get; }
    public List<Tab> Tabs { get; } = new();
    public Tab? Current { get; private set; }
    public TextBox AddressBox { get; } = new() { VerticalContentAlignment = VerticalAlignment.Center, Margin = new Thickness(6, 0, 6, 0) };
    readonly Stack<string> closedTabs = new();
    readonly ListBox strip = new() { BorderThickness = default, Background = Brushes.Transparent };
    readonly Grid pages = new();
    readonly StackPanel top = new();
    readonly Button back, forward, reload, shield, star;
    readonly TextBlock message = new() { Margin = new Thickness(12, 4, 12, 4), Visibility = Visibility.Collapsed };
    readonly ListBox suggestions = new();
    readonly Popup suggestionPopup;
    bool updatingAddress;
    (WindowStyle, WindowState) beforeFullScreen;
    bool fullScreen;

    public BrowserWindow(bool isPrivate)
    {
        IsPrivate = isPrivate;
        (Title, Width, Height, MinWidth, MinHeight) = ("Burro", 1200, 800, 420, 300);
        Icon = BitmapFrame.Create(new Uri("pack://application:,,,/burro.ico"));

        back = MakeButton("\uE72B", "Back (Alt+Left)", () => Current?.Core?.GoBack());
        forward = MakeButton("\uE72A", "Forward (Alt+Right)", () => Current?.Core?.GoForward());
        reload = MakeButton("\uE72C", "Reload (Ctrl+R)", Reload);
        shield = MakeButton("\uEA18", "", ToggleAds);
        star = MakeButton("\uE734", "Bookmark this page (Ctrl+D)", ToggleBookmark);
        var add = MakeButton("\uE710", "New tab (Ctrl+T)", NewTab);
        var menuButton = MakeButton("\uE700", "Menu", () => { });
        menuButton.Click += (_, _) => { var m = MakeMenu(); m.PlacementTarget = menuButton; m.Placement = PlacementMode.Bottom; m.IsOpen = true; };

        strip.ItemsPanel = new ItemsPanelTemplate(new FrameworkElementFactory(typeof(StackPanel)));
        strip.ItemsPanel.VisualTree.SetValue(StackPanel.OrientationProperty, Orientation.Horizontal);
        ScrollViewer.SetVerticalScrollBarVisibility(strip, ScrollBarVisibility.Disabled);
        ScrollViewer.SetHorizontalScrollBarVisibility(strip, ScrollBarVisibility.Hidden);
        strip.SelectionChanged += (_, _) => { if (strip.SelectedItem is ListBoxItem { Tag: Tab tab }) Select(tab); };

        var tabRow = new DockPanel { Margin = new Thickness(6, 4, 6, 0) };
        DockPanel.SetDock(add, Dock.Right);
        tabRow.Children.Add(add);
        tabRow.Children.Add(strip);

        var bar = new DockPanel { Margin = new Thickness(6) };
        foreach (var button in new[] { back, forward, reload }) bar.Children.Add(button);
        if (isPrivate)
            bar.Children.Add(new TextBlock { Text = "Private", FontWeight = FontWeights.Bold, Margin = new Thickness(8, 0, 4, 0), VerticalAlignment = VerticalAlignment.Center });
        foreach (var button in new[] { menuButton, star, shield }) { DockPanel.SetDock(button, Dock.Right); bar.Children.Add(button); }
        bar.Children.Add(AddressBox);

        top.Children.Add(tabRow);
        top.Children.Add(bar);
        top.Children.Add(message);
        if (isPrivate) top.Background = new SolidColorBrush(Color.FromArgb(70, 123, 92, 196));
        var root = new DockPanel();
        DockPanel.SetDock(top, Dock.Top);
        root.Children.Add(top);
        root.Children.Add(pages);
        Content = root;

        suggestionPopup = new Popup { PlacementTarget = AddressBox, StaysOpen = true, AllowsTransparency = true,
            Child = new Border { Background = SystemColors.WindowBrush, BorderBrush = Brushes.Gray, BorderThickness = new Thickness(1), Child = suggestions } };
        suggestions.PreviewMouseLeftButtonUp += (_, _) => { if (suggestions.SelectedItem is ListBoxItem { Tag: string url }) Open(url); };
        AddressBox.TextChanged += (_, _) => { if (!updatingAddress) ShowSuggestions(); };
        AddressBox.GotKeyboardFocus += (_, _) => Dispatcher.BeginInvoke(AddressBox.SelectAll);
        AddressBox.LostKeyboardFocus += (_, _) => suggestionPopup.IsOpen = false;
        AddressBox.PreviewKeyDown += OnAddressKey;
        Deactivated += (_, _) => suggestionPopup.IsOpen = false;

        PreviewKeyDown += OnShortcut;
        KeyDown += OnShortcut;
        Closing += (_, _) => App.Save(this);
        Closed += (_, _) => { foreach (var tab in Tabs) tab.View.Dispose(); };
    }

    static Button MakeButton(string glyph, string tip, Action action)
    {
        var button = new Button { Content = glyph, FontFamily = Symbols, FontSize = 15, ToolTip = tip, Padding = new Thickness(8),
            Margin = new Thickness(1, 0, 1, 0), Background = Brushes.Transparent, BorderThickness = default, Focusable = false };
        button.Click += (_, _) => action();
        return button;
    }

    ContextMenu MakeMenu()
    {
        var menu = new ContextMenu();
        void Item(string text, string keys, Action action)
        {
            var item = new MenuItem { Header = text, InputGestureText = keys };
            item.Click += (_, _) => action();
            menu.Items.Add(item);
        }
        Item("New window", "Ctrl+N", () => App.NewWindow());
        Item("New private window", "Ctrl+Shift+P", () => App.NewWindow(true));
        menu.Items.Add(new Separator());
        Item("History", "Ctrl+H", () => AddTab("burro:history"));
        Item("Downloads", "Ctrl+J", () => Current?.Core?.OpenDefaultDownloadDialog());
        Item("Reopen closed tab", "Ctrl+Shift+T", ReopenTab);
        Item("Clear browsing data…", "Ctrl+Shift+Del", ClearData);
        menu.Items.Add(new Separator());
        Item("Print…", "Ctrl+P", () => Current?.Core?.ShowPrintUI());
        Item("Full screen", "F11", () => SetFullScreen(!fullScreen));
        Item("Developer tools", "F12", () => Current?.Core?.OpenDevToolsWindow());
        return menu;
    }

    // ---- tabs ----
    public Tab AddTab(string? url, bool select = true, string title = "New Tab", bool lazy = false)
    {
        var tab = new Tab { Title = title, Pending = lazy ? url : null };
        tab.Close.Click += (_, _) => CloseTab(tab);
        tab.Header.PreviewMouseDown += (_, e) => { if (e.ChangedButton == MouseButton.Middle) { CloseTab(tab); e.Handled = true; } };
        Tabs.Add(tab);
        strip.Items.Add(tab.Header);
        if (!lazy) Start(tab, url);
        if (select) Select(tab);
        return tab;
    }

    void Start(Tab tab, string? url)
    {
        pages.Children.Add(tab.View);
        tab.Ready = InitializeAsync(tab, url);
    }

    async Task InitializeAsync(Tab tab, string? url)
    {
        var options = App.Environment.CreateCoreWebView2ControllerOptions();
        options.IsInPrivateModeEnabled = IsPrivate;
        try { await tab.View.EnsureCoreWebView2Async(App.Environment, options); }
        catch (Exception) when (!Tabs.Contains(tab)) { return; } // closed while starting
        var core = tab.Core!;
        core.Settings.IsGeneralAutofillEnabled = false;
        core.Settings.IsPasswordAutosaveEnabled = false;
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
        core.WebResourceRequested += (_, e) => OnRequest(tab, e);
        core.NavigationStarting += (_, e) => { tab.Requested = e.Uri; tab.Loading = true; message.Visibility = Visibility.Collapsed; Refresh(tab); };
        core.FrameNavigationStarting += (_, e) => { if (e.Uri.StartsWith("burro:", StringComparison.OrdinalIgnoreCase)) e.Cancel = true; };
        core.ContentLoading += (_, e) => { if (!e.IsErrorPage) HideAds(tab); };
        core.SourceChanged += (_, _) => Refresh(tab, true);
        core.HistoryChanged += (_, _) => Refresh(tab);
        core.DocumentTitleChanged += (_, _) =>
        {
            tab.Title = core.DocumentTitle;
            if (!IsPrivate) App.Store.SetTitle(core.Source, core.DocumentTitle);
            Refresh(tab);
        };
        core.NavigationCompleted += (_, e) =>
        {
            tab.Loading = false;
            if (e.IsSuccess && !IsPrivate)
            {
                App.Store.Visit(core.Source);
                App.Store.SetTitle(core.Source, core.DocumentTitle);
                App.QueueSave();
            }
            Refresh(tab);
        };
        core.FaviconChanged += async (_, _) => await UpdateIconAsync(tab);
        core.NewWindowRequested += (_, e) => OnNewWindow(e);
        core.WindowCloseRequested += (_, _) => CloseTab(tab);
        core.ContainsFullScreenElementChanged += (_, _) => SetFullScreen(core.ContainsFullScreenElement);
        core.ServerCertificateErrorDetected += (_, e) => e.Action = CoreWebView2ServerCertificateErrorAction.Cancel;
        core.ProcessFailed += (_, e) =>
        {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) ShowMessage("This page stopped working. Reload to try again.");
        };
        if (url != null) core.Navigate(url);
        Refresh(tab);
    }

    public void Select(Tab tab)
    {
        if (Current == tab || !Tabs.Contains(tab)) return;
        Current = tab;
        if (tab.Pending is { } url) { tab.Pending = null; Start(tab, url); }
        foreach (var other in Tabs) other.View.Visibility = other == tab ? Visibility.Visible : Visibility.Hidden;
        strip.SelectedItem = tab.Header;
        strip.ScrollIntoView(tab.Header);
        message.Visibility = Visibility.Collapsed;
        Refresh(tab, true);
    }

    public void CloseTab(Tab tab)
    {
        var index = Tabs.IndexOf(tab);
        if (index < 0) return;
        if (Address.IsWeb(tab.Url)) closedTabs.Push(tab.Url);
        if (Tabs.Count == 1) App.Save();
        Tabs.RemoveAt(index);
        if (Tabs.Count > 0 && Current == tab) Select(Tabs[Math.Min(index, Tabs.Count - 1)]);
        strip.Items.Remove(tab.Header);
        pages.Children.Remove(tab.View);
        tab.View.Dispose();
        if (Tabs.Count == 0) Close();
        else App.QueueSave();
    }

    public void ReopenTab() { if (closedTabs.TryPop(out var url)) AddTab(url); }

    public void NewTab()
    {
        AddTab(Pages.Home);
        AddressBox.Focus();
    }

    public void Open(string url)
    {
        suggestionPopup.IsOpen = false;
        if (Current?.Core == null) { AddTab(url); return; }
        try { Current.Core.Navigate(url); }
        catch (ArgumentException) { Current.Core.Navigate(Address.SearchUrl + Uri.EscapeDataString(url)); }
        Current.View.Focus();
    }

    async void OnNewWindow(CoreWebView2NewWindowRequestedEventArgs e)
    {
        e.Handled = true;
        if (!e.IsUserInitiated) return; // pop-ups nobody clicked for
        var background = Mouse.MiddleButton == MouseButtonState.Pressed || Keyboard.Modifiers.HasFlag(ModifierKeys.Control);
        using var deferral = e.GetDeferral();
        var tab = AddTab(null, !background);
        await tab.Ready;
        if (tab.Core != null) e.NewWindow = tab.Core;
    }

    static async Task UpdateIconAsync(Tab tab)
    {
        try
        {
            using var stream = await tab.Core!.GetFaviconAsync(CoreWebView2FaviconImageFormat.Png);
            using var copy = new MemoryStream();
            if (stream != null) await stream.CopyToAsync(copy);
            copy.Position = 0;
            tab.Icon.Source = copy.Length == 0 ? null : BitmapFrame.Create(copy, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
        }
        catch (Exception) { tab.Icon.Source = null; } // an unreadable icon is not worth reporting
    }

    // ---- requests: built-in pages and ad blocking ----
    void OnRequest(Tab tab, CoreWebView2WebResourceRequestedEventArgs e)
    {
        var url = e.Request.Uri;
        if (url.StartsWith("burro:", StringComparison.OrdinalIgnoreCase))
        {
            var html = Pages.Render(url[6..].Trim('/'), App.Store, IsPrivate);
            e.Response = App.Environment.CreateWebResourceResponse(new MemoryStream(Encoding.UTF8.GetBytes(html)), 200, "OK",
                "Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nContent-Security-Policy: frame-ancestors 'none'");
            return;
        }
        if (App.Blocker.Filters is not { } filters || !BlocksAds(tab)) return;
        var kind = e.ResourceContext switch
        {
            CoreWebView2WebResourceContext.Script => Kind.Script,
            CoreWebView2WebResourceContext.Image => Kind.Image,
            CoreWebView2WebResourceContext.Stylesheet => Kind.Style,
            CoreWebView2WebResourceContext.Font => Kind.Font,
            CoreWebView2WebResourceContext.Media => Kind.Media,
            CoreWebView2WebResourceContext.Fetch or CoreWebView2WebResourceContext.XmlHttpRequest => Kind.Fetch,
            CoreWebView2WebResourceContext.Websocket => Kind.WebSocket,
            CoreWebView2WebResourceContext.Ping => Kind.Ping,
            CoreWebView2WebResourceContext.Document => Kind.Frame,
            _ => Kind.Other,
        };
        if (kind == Kind.Frame && url == tab.Requested) return;
        if (filters.ShouldBlock(url, kind, Address.HostOf(tab.Url)))
            e.Response = App.Environment.CreateWebResourceResponse(null, 403, "Blocked", "Access-Control-Allow-Origin: *");
    }

    public bool BlocksAds(Tab tab)
    {
        var host = Address.HostOf(tab.Url);
        return !App.Store.Data.AdsAllowed.Contains(host) && !(IsPrivate && App.AdsAllowedPrivate.Contains(host));
    }

    void HideAds(Tab tab)
    {
        if (App.Blocker.Filters is not { } filters || !BlocksAds(tab) || !Address.IsWeb(tab.Url)) return;
        var css = filters.HidingCss(Address.HostOf(tab.Url));
        if (css != "")
            _ = tab.Core!.ExecuteScriptAsync("(()=>{const s=new CSSStyleSheet();s.replaceSync(" + JsonSerializer.Serialize(css) +
                ");document.adoptedStyleSheets=[...document.adoptedStyleSheets,s]})()");
    }

    public void ToggleAds()
    {
        if (Current is not { } tab || !Address.IsWeb(tab.Url)) return;
        var host = Address.HostOf(tab.Url);
        var allow = BlocksAds(tab);
        if (IsPrivate) { if (allow) App.AdsAllowedPrivate.Add(host); else App.AdsAllowedPrivate.Remove(host); }
        if (!IsPrivate && allow) App.Store.Data.AdsAllowed.Add(host);
        if (!allow) App.Store.Data.AdsAllowed.Remove(host);
        App.QueueSave();
        tab.Core?.Reload();
        Refresh(tab);
    }

    // ---- toolbar ----
    void Refresh(Tab tab, bool resetAddress = false)
    {
        if (tab != Current) return;
        var url = tab.Url;
        var web = Address.IsWeb(url);
        Title = $"{tab.Title} - Burro";
        back.IsEnabled = tab.Core?.CanGoBack ?? false;
        forward.IsEnabled = tab.Core?.CanGoForward ?? false;
        (reload.Content, reload.ToolTip) = tab.Loading ? ("\uE711", "Stop") : ("\uE72C", "Reload (Ctrl+R)");
        star.IsEnabled = shield.IsEnabled = web;
        star.Content = web && App.Store.IsBookmarked(url) ? "\uE735" : "\uE734";
        var blocking = BlocksAds(tab);
        shield.Opacity = blocking ? 1 : 0.4;
        shield.ToolTip = blocking ? "Ads and trackers are blocked. Click to allow them on this site" : "Ads are allowed on this site. Click to block them";
        if (resetAddress && !AddressBox.IsKeyboardFocused || !AddressBox.IsKeyboardFocused) SetAddress(tab);
    }

    void SetAddress(Tab tab)
    {
        updatingAddress = true;
        AddressBox.Text = Address.IsWeb(tab.Url) || tab.Url.StartsWith("file:") ? tab.Url : "";
        updatingAddress = false;
    }

    void ShowSuggestions()
    {
        suggestions.Items.Clear();
        foreach (var b in App.Store.Suggest(AddressBox.Text))
        {
            var text = new TextBlock { TextTrimming = TextTrimming.CharacterEllipsis };
            text.Inlines.Add(b.Title == "" ? b.Url : b.Title);
            text.Inlines.Add(new System.Windows.Documents.Run("  " + b.Url) { Foreground = Brushes.Gray });
            suggestions.Items.Add(new ListBoxItem { Content = text, Tag = b.Url, Focusable = false });
        }
        suggestions.Width = Math.Max(AddressBox.ActualWidth, 200);
        suggestionPopup.IsOpen = suggestions.Items.Count > 0 && AddressBox.IsKeyboardFocused;
    }

    void OnAddressKey(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter)
        {
            var url = suggestionPopup.IsOpen && suggestions.SelectedItem is ListBoxItem { Tag: string picked } ? picked : Address.ToUri(AddressBox.Text);
            if (url != null) Open(url);
        }
        else if (e.Key == Key.Escape)
        {
            if (suggestionPopup.IsOpen) suggestionPopup.IsOpen = false;
            else if (Current != null) { SetAddress(Current); Current.View.Focus(); }
        }
        else if (e.Key is Key.Down or Key.Up && suggestionPopup.IsOpen)
            suggestions.SelectedIndex = Math.Clamp(suggestions.SelectedIndex + (e.Key == Key.Down ? 1 : -1), -1, suggestions.Items.Count - 1);
        else return;
        e.Handled = true;
    }

    void ShowMessage(string text)
    {
        message.Text = text;
        message.Visibility = Visibility.Visible;
    }

    void Reload()
    {
        if (Current is not { Core: { } core } tab) return;
        if (tab.Loading) core.Stop();
        else core.Reload();
    }

    public void ToggleBookmark()
    {
        if (Current is not { } tab || !Address.IsWeb(tab.Url)) return;
        App.Store.ToggleBookmark(tab.Url, tab.Title);
        App.QueueSave();
        Refresh(tab);
    }

    async void ClearData()
    {
        if (Current?.Core == null || MessageBox.Show(this, "This deletes your history, cookies, cache and site data, and signs you out of " +
                "websites. Bookmarks and downloaded files are kept.", "Clear browsing data?", MessageBoxButton.OKCancel, MessageBoxImage.Warning)
            != MessageBoxResult.OK) return;
        App.Store.Data.History.Clear();
        App.Save();
        await Current.Core.Profile.ClearBrowsingDataAsync();
        ShowMessage("Browsing data cleared");
    }

    void SetFullScreen(bool on)
    {
        if (on == fullScreen) return;
        fullScreen = on;
        if (on)
        {
            beforeFullScreen = (WindowStyle, WindowState);
            top.Visibility = Visibility.Collapsed;
            WindowState = WindowState.Normal; // a maximized window must be restored first to cover the taskbar
            WindowStyle = WindowStyle.None;
            WindowState = WindowState.Maximized;
        }
        else
        {
            top.Visibility = Visibility.Visible;
            (WindowStyle, WindowState) = beforeFullScreen;
        }
    }

    // Find (Ctrl+F), print, zoom, reload, back/forward and F12 are handled by WebView2 itself when a page has focus.
    void OnShortcut(object sender, KeyEventArgs e)
    {
        if (e.Handled) return;
        var key = e.Key == Key.System ? e.SystemKey : e.Key;
        Action? action = (Keyboard.Modifiers, key) switch
        {
            (ModifierKeys.Control, Key.T) => NewTab,
            (ModifierKeys.Control, Key.W) => () => { if (Current != null) CloseTab(Current); },
            (ModifierKeys.Control | ModifierKeys.Shift, Key.T) => ReopenTab,
            (ModifierKeys.Control, Key.N) => () => App.NewWindow(),
            (ModifierKeys.Control | ModifierKeys.Shift, Key.P) => () => App.NewWindow(true),
            (ModifierKeys.Control, Key.L) or (ModifierKeys.Alt, Key.D) => () => { AddressBox.Focus(); AddressBox.SelectAll(); },
            (ModifierKeys.Control, Key.D) => ToggleBookmark,
            (ModifierKeys.Control, Key.H) => () => AddTab("burro:history"),
            (ModifierKeys.Control | ModifierKeys.Shift, Key.B) => ToggleAds,
            (ModifierKeys.Control | ModifierKeys.Shift, Key.Delete) => ClearData,
            (ModifierKeys.Control, Key.Tab) => () => Cycle(1),
            (ModifierKeys.Control | ModifierKeys.Shift, Key.Tab) => () => Cycle(-1),
            (ModifierKeys.None, Key.F11) => () => SetFullScreen(!fullScreen),
            _ => null,
        };
        if (action == null) return;
        e.Handled = true;
        Dispatcher.BeginInvoke(action); // not from inside WebView2's key event
    }

    void Cycle(int step)
    {
        if (Current != null) Select(Tabs[(Tabs.IndexOf(Current) + step + Tabs.Count) % Tabs.Count]);
    }
}
