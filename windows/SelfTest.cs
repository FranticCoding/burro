// "Burro.exe --selftest <test site> <output folder>" drives the real app against ../tests/site.py. Used by the build.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

namespace Burro;

static class SelfTest
{
    [DllImport("user32.dll")] static extern void keybd_event(byte key, byte scan, uint flags, nuint extra);
    static readonly List<string> log = new();
    static int failed;

    static void Check(string name, bool ok, object? info = null)
    {
        log.Add((ok ? "PASS " : "FAIL ") + name + (ok ? "" : $" [{info}]"));
        if (!ok) failed++;
    }

    static async Task<bool> Until(Func<bool> condition, double seconds = 10)
    {
        for (var end = DateTime.UtcNow.AddSeconds(seconds); DateTime.UtcNow < end; await Task.Delay(50))
            if (condition()) return true;
        return false;
    }

    static void Press(params byte[] keys)
    {
        foreach (var k in keys) keybd_event(k, 0, 0, 0);
        foreach (var k in keys.Reverse()) keybd_event(k, 0, 2, 0);
    }

    public static async Task RunAsync(string site, string output)
    {
        Directory.CreateDirectory(output);
        try { await Steps(site, output); }
        catch (Exception e) { Check("no exception", false, e); }
        log.Add(failed == 0 ? "all passed" : $"{failed} failed");
        File.WriteAllLines(Path.Combine(output, "result.txt"), log);
        App.Current.Shutdown(failed);
    }

    static async Task Steps(string site, string output)
    {
        var app = App.Current;
        var w = app.NewWindow();
        Task<bool> Loaded(string title) => Until(() => w.Current is { Core: not null, Loading: false } t && t.Title == title);
        async Task<string> Js(string code) => await w.Current!.Core!.ExecuteScriptAsync(code);
        async Task Shot(string name)
        {
            await using var file = File.Create(Path.Combine(output, name + ".png"));
            await w.Current!.Core!.CapturePreviewAsync(Microsoft.Web.WebView2.Core.CoreWebView2CapturePreviewImageFormat.Png, file);
        }

        Check("start page", await Loaded("New Tab"), w.Current?.Title);
        w.Open(site + "/");
        Check("open page", await Loaded("Page One") && w.AddressBox.Text == site + "/", w.AddressBox.Text);
        Check("history", app.Store.Suggest("Page One").Count == 1);
        await Js("document.querySelector('a').click()");
        Check("link", await Loaded("Page Two"));
        w.Current!.Core!.GoBack();
        Check("back", await Loaded("Page One"));
        w.ToggleBookmark();
        Check("bookmark", app.Store.IsBookmarked(site + "/"));

        w.Activate();
        w.Current.View.Focus();
        await Task.Delay(700);
        Press(0x11, 0x54); // Ctrl+T while the page has keyboard focus
        Check("Ctrl+T inside a page", await Until(() => w.Tabs.Count == 2) && await Loaded("New Tab"), w.Tabs.Count);
        await Shot("start");
        w.Open(site + "/two");
        await Loaded("Page Two");
        w.CloseTab(w.Current!);
        Check("close tab", w.Tabs.Count == 1 && w.Current!.Title == "Page One");
        w.ReopenTab();
        Check("reopen tab", await Loaded("Page Two"));

        Check("filters", await Until(() => app.Blocker.Filters != null, 20));
        const string probe = "[!!window.adLoaded, getComputedStyle(p).display, getComputedStyle(q).display].join()";
        w.Open(site + "/ads");
        await Loaded("Ads"); await Task.Delay(300);
        var got = await Js(probe);
        Check("ads blocked and hidden", got == "\"false,none,block\"", got);
        w.ToggleAds();
        await Task.Delay(1500);
        got = await Js(probe);
        Check("ads allowed per site", got == "\"true,block,block\"", got);
        w.NewTab(); await Loaded("New Tab");
        w.Open(site + "/ads"); await Loaded("Ads"); await Task.Delay(300);
        got = await Js(probe);
        Check("still allowed in a new tab", got == "\"true,block,block\"", got);
        w.ToggleAds();
        await Task.Delay(1500);
        got = await Js(probe);
        Check("blocking back on", got == "\"false,none,block\"", got);

        w.Open(site + "/frame"); await Loaded("Frame"); await Task.Delay(500);
        got = await Js("(()=>{try{return document.getElementById('f').contentDocument.body.innerText}catch(e){return ''}})()");
        Check("sites cannot read built-in pages", !got.Contains("History"), got);
        w.Open("http://127.0.0.1:1/"); await Until(() => !w.Current!.Loading); await Task.Delay(500);
        Check("failed page not in history", app.Store.Suggest("127.0.0.1:1/").Count == 0);

        w.Open(site + "/"); await Loaded("Page One");
        await Js("document.cookie='a=b; max-age=9999'");
        var visits = app.Store.Data.History.Values.Sum(e => e.Visits);
        var normal = w;
        w = app.NewWindow(true);
        Check("private window", await Loaded("Private window"), w.Current?.Title);
        w.Open(site + "/cookie"); await Loaded("Cookie");
        got = await Js("document.cookie");
        Check("private cookies are separate", got == "\"\"", got);
        Check("private pages not in history", app.Store.Data.History.Values.Sum(e => e.Visits) == visits);
        w.Close();
        w = normal;

        app.Save();
        var saved = new Store(Path.GetDirectoryName(Path.GetDirectoryName(app.Environment.UserDataFolder + "\\")!)!).Data.Session;
        Check("session saved", saved.Count == w.Tabs.Count(t => Address.IsWeb(t.Url)) && !saved.Any(t => t.Url.EndsWith("/cookie")), saved.Count);
        var again = app.NewWindow(restore: true);
        Check("session restored lazily", again.Tabs.Count == saved.Count && again.Tabs.Skip(1).All(t => t.Pending != null), again.Tabs.Count);
        again.Close();
    }
}
