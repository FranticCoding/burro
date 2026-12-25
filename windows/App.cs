using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;

namespace Burro;

public class App : Application
{
    const string InstanceName = "Burro.Browser.4f1c";
    public Store Store { get; }
    public Blocker Blocker { get; }
    public CoreWebView2Environment Environment { get; private set; } = null!;
    public HashSet<string> AdsAllowedPrivate { get; } = new(); // choices made in private windows are never saved
    readonly string folder;
    readonly DispatcherTimer saveTimer = new() { Interval = TimeSpan.FromSeconds(3) };

    public static new App Current => (App)Application.Current;
    public IEnumerable<BrowserWindow> Browsers => Windows.OfType<BrowserWindow>();

    App(string folder, string? lists)
    {
        this.folder = folder;
        Store = new Store(folder);
        Blocker = lists == null ? new Blocker(Path.Combine(folder, "adblock")) : new Blocker(Path.Combine(folder, "adblock"), lists);
        ThemeMode = ThemeMode.System;
        saveTimer.Tick += (_, _) => Save();
    }

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 3 && args[0] == "--selftest") // --selftest <test site> <output folder>
        {
            var data = Directory.CreateTempSubdirectory("burro-test").FullName;
            var test = new App(data, args[1] + "/lists/");
            test.Startup += async (_, _) => await test.StartAsync(async () => await SelfTest.RunAsync(args[1], args[2]));
            return test.Run();
        }

        var links = args.Select(a => Address.ToUri(a)).OfType<string>().ToArray();
        using var mutex = new Mutex(true, InstanceName, out var first);
        if (!first) { SendToRunning(links); return 0; }
        var app = new App(Path.Combine(System.Environment.GetFolderPath(System.Environment.SpecialFolder.LocalApplicationData), "Burro"), null);
        app.Startup += async (_, _) => await app.StartAsync(() =>
        {
            app.NewWindow(restore: true, links: links);
            _ = app.ListenAsync();
            return Task.CompletedTask;
        });
        return app.Run();
    }

    async Task StartAsync(Func<Task> then)
    {
        ShutdownMode = ShutdownMode.OnExplicitShutdown;
        try
        {
            var options = new CoreWebView2EnvironmentOptions(customSchemeRegistrations: new List<CoreWebView2CustomSchemeRegistration>
            {
                new("burro") { TreatAsSecure = true, HasAuthorityComponent = false },
            });
            Environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(folder, "WebView2"), options);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            if (MessageBox.Show("Burro needs Microsoft's WebView2 component, which is missing on this PC.\n\nOpen Microsoft's download page?",
                    "Burro", MessageBoxButton.YesNo, MessageBoxImage.Information) == MessageBoxResult.Yes)
                Process.Start(new ProcessStartInfo("https://developer.microsoft.com/microsoft-edge/webview2/") { UseShellExecute = true });
            Shutdown(1);
            return;
        }
        _ = Blocker.RunAsync();
        await then();
        ShutdownMode = ShutdownMode.OnLastWindowClose;
    }

    public BrowserWindow NewWindow(bool isPrivate = false, bool restore = false, string[]? links = null)
    {
        var window = new BrowserWindow(isPrivate);
        window.Show();
        if (restore)
            foreach (var tab in Store.Data.Session.Where(t => Address.IsWeb(t.Url))) window.AddTab(tab.Url, false, tab.Title, lazy: true);
        foreach (var link in links ?? Array.Empty<string>()) window.AddTab(link);
        if (window.Tabs.Count == 0) window.AddTab(Pages.Home);
        else if (window.Current == null) window.Select(window.Tabs[0]);
        return window;
    }

    public void QueueSave() { if (!saveTimer.IsEnabled) saveTimer.Start(); }

    public void Save(BrowserWindow? closing = null)
    {
        saveTimer.Stop();
        var windows = Browsers.Where(w => !w.IsPrivate && (w != closing || Browsers.Count(x => !x.IsPrivate) == 1)).ToList();
        if (windows.Count > 0)
            Store.Data.Session = windows.SelectMany(w => w.Tabs).Where(t => Address.IsWeb(t.Url)).Select(t => new SavedTab(t.Url, t.Title)).ToList();
        try { Store.Save(); }
        catch (IOException) { QueueSave(); }
    }

    // ---- one running copy: later launches hand their links to the first ----
    static void SendToRunning(string[] links)
    {
        try
        {
            using var pipe = new NamedPipeClientStream(".", InstanceName, PipeDirection.Out, PipeOptions.CurrentUserOnly);
            pipe.Connect(3000);
            using var writer = new StreamWriter(pipe);
            foreach (var link in links) writer.WriteLine(link);
        }
        catch (Exception e) when (e is TimeoutException or IOException) { }
    }

    async Task ListenAsync()
    {
        while (true)
        {
            using var pipe = new NamedPipeServerStream(InstanceName, PipeDirection.In, 1, PipeTransmissionMode.Byte,
                PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            await pipe.WaitForConnectionAsync();
            using var reader = new StreamReader(pipe);
            var links = (await reader.ReadToEndAsync()).Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
            var window = Browsers.FirstOrDefault(w => !w.IsPrivate);
            if (window == null || links.Length == 0) window = NewWindow(links: links);
            else foreach (var link in links) window.AddTab(link);
            if (window.WindowState == WindowState.Minimized) window.WindowState = WindowState.Normal;
            window.Activate();
        }
    }
}
