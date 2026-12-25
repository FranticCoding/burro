// Address parsing, saved data and built-in pages. No UI here, so it can be tested anywhere.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Burro;

public static class Address
{
    public const string SearchUrl = "https://duckduckgo.com/?q=";
    static readonly Regex Full = new(@"^((https?|file)://\S+|(burro|about):\S*)$", RegexOptions.IgnoreCase);
    static readonly Regex Domain = new(@"^([^\W_]([\w-]*[^\W_])?\.)+[^\W\d_][\w-]*\.?(:\d+)?$");
    static readonly Regex Local = new(@"^(localhost|\[[0-9a-fA-F:.]+\]|\d+\.\d+\.\d+\.\d+)(:\d+)?$");

    /// <summary>Turn address-bar text into an address to load, or null if it is empty.</summary>
    public static string? ToUri(string text)
    {
        text = text.Trim();
        if (text == "") return null;
        if (Full.IsMatch(text)) return text;
        if (Regex.IsMatch(text, @"^[A-Za-z]:[\\/]") && File.Exists(text)) return new Uri(text).AbsoluteUri;
        if (!Regex.IsMatch(text, @"\s"))
        {
            var host = text.Split('/', '?', '#')[0];
            var local = Local.Match(host);
            if (local.Success && (local.Groups[1].Value == "localhost" || IPAddress.TryParse(local.Groups[1].Value, out _)))
                return "http://" + text;
            if (Domain.IsMatch(host)) return "https://" + text;
        }
        return SearchUrl + Uri.EscapeDataString(text);
    }

    public static bool IsWeb(string? uri) =>
        uri != null && (uri.StartsWith("http://") || uri.StartsWith("https://"));

    public static string HostOf(string? uri) =>
        Uri.TryCreate(uri, UriKind.Absolute, out var u) && u.Host != "" ? u.IdnHost.ToLowerInvariant() : uri ?? "";
}

public record Entry(string Url, string Title, int Visits, DateTime Last);
public record Bookmark(string Url, string Title);
public record SavedTab(string Url, string Title);

public class SavedData
{
    public Dictionary<string, Entry> History { get; set; } = new();
    public List<Bookmark> Bookmarks { get; set; } = new();
    public HashSet<string> AdsAllowed { get; set; } = new();
    public List<SavedTab> Session { get; set; } = new();
}

/// <summary>History, bookmarks, settings and open tabs, kept in one JSON file.</summary>
public class Store
{
    const int MaxHistory = 5000;
    readonly string path;
    public SavedData Data { get; private set; } = new();

    public Store(string folder)
    {
        Directory.CreateDirectory(folder);
        path = Path.Combine(folder, "burro.json");
        try { Data = JsonSerializer.Deserialize<SavedData>(File.ReadAllText(path)) ?? new(); }
        catch (FileNotFoundException) { }
        catch (JsonException) { File.Copy(path, path + ".damaged", true); }
    }

    public void Save()
    {
        if (Data.History.Count > MaxHistory)
            Data.History = Data.History.Values.OrderByDescending(e => e.Last).Take(MaxHistory).ToDictionary(e => e.Url);
        File.WriteAllText(path + ".tmp", JsonSerializer.Serialize(Data));
        File.Move(path + ".tmp", path, true);
    }

    public void Visit(string url)
    {
        if (!Address.IsWeb(url)) return;
        Data.History.TryGetValue(url, out var old);
        Data.History[url] = new Entry(url, old?.Title ?? "", (old?.Visits ?? 0) + 1, DateTime.Now);
    }

    public void SetTitle(string url, string title)
    {
        if (Data.History.TryGetValue(url, out var e)) Data.History[url] = e with { Title = title };
    }

    public bool IsBookmarked(string url) => Data.Bookmarks.Any(b => b.Url == url);

    public bool ToggleBookmark(string url, string title)
    {
        if (Data.Bookmarks.RemoveAll(b => b.Url == url) > 0) return false;
        Data.Bookmarks.Add(new Bookmark(url, title == "" ? url : title));
        return true;
    }

    /// <summary>Bookmarks, then history, matching every word typed.</summary>
    public List<Bookmark> Suggest(string text, int limit = 6)
    {
        var words = text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
        if (words.Length == 0) return new();
        bool Hit(string url, string title) => words.All(w =>
            url.Contains(w, StringComparison.OrdinalIgnoreCase) || title.Contains(w, StringComparison.OrdinalIgnoreCase));
        return Data.Bookmarks.Where(b => Hit(b.Url, b.Title))
            .Concat(Data.History.Values.Where(e => Hit(e.Url, e.Title))
                .OrderByDescending(e => e.Visits).ThenByDescending(e => e.Last).Select(e => new Bookmark(e.Url, e.Title)))
            .DistinctBy(b => b.Url).Take(limit).ToList();
    }
}

public static class Pages
{
    public const string Home = "burro:start";
    const string Css = """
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
        """;

    static string Esc(string s) => WebUtility.HtmlEncode(s);

    static string Page(string title, string body) =>
        $"<!DOCTYPE html><meta charset=utf-8><title>{Esc(title)}</title><style>{Css}</style>{body}";

    public static string Render(string name, Store store, bool isPrivate)
    {
        if (isPrivate)
            return Page("Private window", "<h1>Private window</h1><p>History, cookies and site data from this window are " +
                "forgotten when you close it. Downloads and bookmarks are kept.</p>");
        if (name == "history")
        {
            var rows = string.Concat(store.Data.History.Values.OrderByDescending(e => e.Last).Take(500).Select(e =>
                $"<li><a href=\"{Esc(e.Url)}\">{Esc(e.Title == "" ? e.Url : e.Title)}</a>" +
                $"<small>{Esc(e.Last.ToString("g"))} · {Esc(Address.HostOf(e.Url))}</small></li>"));
            return Page("History", $"<h1>History</h1><ul>{(rows == "" ? "<p>Nothing here yet.</p>" : rows)}</ul>");
        }
        var tiles = string.Concat(store.Data.Bookmarks.Select(b =>
            $"<a href=\"{Esc(b.Url)}\"><b>{Esc(b.Title)}</b><small>{Esc(Address.HostOf(b.Url))}</small></a>"));
        var hint = tiles == "" ? "<p>Press Ctrl+D on any page to bookmark it, and it will show up here.</p>" : "";
        return Page("New Tab", $"<h1>Burro</h1><p>Type an address or search above.</p>{hint}<div class=grid>{tiles}</div>");
    }
}
