// Matches requests against Adblock Plus filter lists. Mirrors the rule handling in ../adblock.py.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace Burro;

[Flags]
public enum Kind
{
    Script = 1, Image = 2, Style = 4, Font = 8, Media = 16, Fetch = 32, WebSocket = 64, Ping = 128, Other = 256,
    Frame = 512, AllButFrame = 511,
}

public class Rule
{
    public string Pattern = "";
    public bool HostAnchor, StartAnchor, EndAnchor, MatchCase;
    public Kind Kinds;
    public bool? ThirdParty;
    public List<string> Include = new(), Exclude = new();
}

/// <summary>A set of rules indexed so that only a handful need checking for each request.</summary>
class RuleSet
{
    readonly Dictionary<string, List<Rule>> byHost = new();
    readonly Dictionary<ulong, List<Rule>> byGram = new();
    readonly List<Rule> rest = new();

    static ulong Gram(string s, int i) =>
        ((ulong)char.ToLowerInvariant(s[i]) << 48) | ((ulong)char.ToLowerInvariant(s[i + 1]) << 32) |
        ((ulong)char.ToLowerInvariant(s[i + 2]) << 16) | char.ToLowerInvariant(s[i + 3]);

    static void Put<T>(Dictionary<T, List<Rule>> index, T key, Rule rule) where T : notnull
    {
        if (!index.TryGetValue(key, out var list)) index[key] = list = new();
        list.Add(rule);
    }

    public void Add(Rule rule)
    {
        if (rule.HostAnchor)
        {
            var end = rule.Pattern.IndexOfAny(new[] { '/', '^', ':', '?' });
            if (end > 0 && !rule.Pattern.AsSpan(0, end).Contains('*'))
            {
                Put(byHost, rule.Pattern[..end].ToLowerInvariant(), rule);
                return;
            }
        }
        // Index by the least crowded four-character run of literal text.
        ulong best = 0;
        var bestCount = int.MaxValue;
        for (var i = 0; i + 4 <= rule.Pattern.Length; i++)
        {
            if (rule.Pattern.AsSpan(i, 4).IndexOfAny('*', '^') >= 0) continue;
            var gram = Gram(rule.Pattern, i);
            var count = byGram.TryGetValue(gram, out var list) ? list.Count : 0;
            if (count < bestCount) (best, bestCount) = (gram, count);
        }
        if (bestCount == int.MaxValue) rest.Add(rule);
        else Put(byGram, best, rule);
    }

    public bool Matches(Request r)
    {
        foreach (var host in Hosts.Suffixes(r.Host))
            if (byHost.TryGetValue(host, out var list) && list.Any(r.Matches)) return true;
        for (var i = 0; i + 4 <= r.Url.Length; i++)
            if (byGram.TryGetValue(Gram(r.Url, i), out var list) && list.Any(r.Matches)) return true;
        return rest.Any(r.Matches);
    }
}

public static class Hosts
{
    /// <summary>a.b.com gives a.b.com, b.com, com.</summary>
    public static IEnumerable<string> Suffixes(string host)
    {
        while (true)
        {
            yield return host;
            var dot = host.IndexOf('.');
            if (dot < 0) yield break;
            host = host[(dot + 1)..];
        }
    }

    static readonly HashSet<string> SecondLevel = new() { "ac", "co", "com", "edu", "gov", "go", "ne", "net", "or", "org" };

    /// <summary>The registrable part of a host name, approximated without the full public suffix list.</summary>
    public static string Site(string host)
    {
        if (host.Contains(':') || char.IsDigit(host.LastOrDefault())) return host; // IP address
        var parts = host.Split('.');
        var take = parts.Length >= 3 && parts[^1].Length == 2 && SecondLevel.Contains(parts[^2]) ? 3 : 2;
        return parts.Length <= take ? host : string.Join('.', parts[^take..]);
    }
}

class Request
{
    public readonly string Url, Host;
    readonly string lower;
    readonly int hostStart, hostEnd;
    readonly Kind kind;
    readonly bool third;
    readonly HashSet<string> topHosts;

    public Request(string url, Kind kind, string topHost)
    {
        Url = url;
        lower = url.ToLowerInvariant();
        this.kind = kind;
        Host = Address.HostOf(url);
        hostStart = Math.Max(lower.IndexOf("://", StringComparison.Ordinal) + 3, 0);
        hostEnd = lower.IndexOfAny(new[] { '/', '?', '#' }, hostStart);
        if (hostEnd < 0) hostEnd = lower.Length;
        third = Hosts.Site(Host) != Hosts.Site(topHost);
        topHosts = Hosts.Suffixes(topHost).ToHashSet();
    }

    public bool Matches(Rule rule)
    {
        if ((rule.Kinds & kind) == 0 || rule.ThirdParty is { } t && t != third) return false;
        if (rule.Include.Count > 0 ? !rule.Include.Any(topHosts.Contains) : rule.Exclude.Any(topHosts.Contains)) return false;
        var text = rule.MatchCase ? Url : lower;
        if (rule.StartAnchor) return Glob(rule, 0, text, 0);
        if (rule.HostAnchor)
        {
            for (var i = hostStart; i < hostEnd; i++)
                if ((i == hostStart || text[i - 1] == '.') && Glob(rule, 0, text, i)) return true;
            return false;
        }
        for (var i = 0; i <= text.Length; i++)
            if (Glob(rule, 0, text, i)) return true;
        return false;
    }

    static bool IsSeparator(char c) => !(char.IsAsciiLetterOrDigit(c) || c is '_' or '.' or '%' or '-');

    static bool Glob(Rule rule, int p, string text, int i)
    {
        var pattern = rule.Pattern;
        for (; p < pattern.Length; p++)
        {
            var c = pattern[p];
            if (c == '*')
            {
                for (var j = i; j <= text.Length; j++)
                    if (Glob(rule, p + 1, text, j)) return true;
                return false;
            }
            if (c == '^')
            {
                if (i == text.Length) return p == pattern.Length - 1; // the end of the address counts as a separator
                if (!IsSeparator(text[i])) return false;
            }
            else if (i >= text.Length || text[i] != c) return false;
            i++;
        }
        return !rule.EndAnchor || i == text.Length;
    }
}

public class Filters
{
    static readonly Regex Cosmetic = new("#(@?)#", RegexOptions.Compiled);
    static readonly Regex UnsupportedCosmetic = new(@"#@?[?$%]@?\$?#", RegexOptions.Compiled);
    static readonly Regex Options = new(@"\$(~?[a-z][\w-]*(?:=[^,]*)?(?:,~?[a-z][\w-]*(?:=[^,]*)?)*)$", RegexOptions.Compiled);
    static readonly Regex PageHost = new(@"^\|\|([a-z0-9.-]+)\^?$", RegexOptions.Compiled);
    static readonly Dictionary<string, Kind> Kinds = new()
    {
        ["script"] = Kind.Script, ["image"] = Kind.Image, ["stylesheet"] = Kind.Style, ["font"] = Kind.Font,
        ["media"] = Kind.Media, ["xmlhttprequest"] = Kind.Fetch, ["websocket"] = Kind.WebSocket, ["ping"] = Kind.Ping,
        ["other"] = Kind.Other,
    };

    readonly RuleSet block = new(), allow = new(), important = new();
    readonly HashSet<string> allowPage = new(), allowHiding = new(), allowGeneric = new();
    readonly Dictionary<string, HashSet<string>> unhide = new();                      // selector -> hosts
    readonly List<(string Selector, List<string> Exclude)> generic = new();
    readonly Dictionary<string, List<(string Selector, List<string> Exclude)>> hide = new(); // host -> selectors
    readonly string genericCss;
    public int Count { get; private set; }

    public Filters(IEnumerable<string> lists)
    {
        foreach (var list in lists)
            foreach (var raw in list.Split('\n'))
            {
                var line = raw.Trim();
                if (line == "" || line[0] is '!' or '[' || UnsupportedCosmetic.IsMatch(line)) continue;
                if (Cosmetic.Match(line) is { Success: true } m ? AddCosmetic(line, m) : AddNetwork(line)) Count++;
            }
        genericCss = Css(generic.Where(g => g.Exclude.Count == 0 && !unhide.ContainsKey(g.Selector)).Select(g => g.Selector));
        generic.RemoveAll(g => g.Exclude.Count == 0 && !unhide.ContainsKey(g.Selector)); // the rest depend on the site
    }

    static (List<string> Include, List<string> Exclude)? Domains(string items, char separator)
    {
        List<string> include = new(), exclude = new();
        var dropped = false;
        foreach (var item in items.ToLowerInvariant().Split(separator, StringSplitOptions.RemoveEmptyEntries))
        {
            var target = item[0] == '~' ? exclude : include;
            var host = item.TrimStart('~');
            try { host = new IdnMapping().GetAscii(host); }
            catch (ArgumentException) { host = "*"; }
            if (Regex.IsMatch(host, @"^[a-z0-9.-]+$")) target.Add(host);
            else dropped |= target == include;
        }
        return dropped && include.Count == 0 ? null : (include, exclude);
    }

    bool AddCosmetic(string line, Match m)
    {
        var selector = line[(m.Index + m.Length)..];
        if (Domains(line[..m.Index], ',') is not { } domains || selector.Contains(":-abp-") || selector.Contains("+js(")
            || selector.IndexOfAny(new[] { '{', '}' }) >= 0) return false;
        if (m.Groups[1].Value != "")
        {
            if (!unhide.TryGetValue(selector, out var hosts)) unhide[selector] = hosts = new();
            hosts.UnionWith(domains.Include);
        }
        else if (domains.Include.Count == 0) generic.Add((selector, domains.Exclude));
        else
            foreach (var host in domains.Include)
            {
                if (!hide.TryGetValue(host, out var list)) hide[host] = list = new();
                list.Add((selector, domains.Exclude));
            }
        return true;
    }

    bool AddNetwork(string line)
    {
        var isAllow = line.StartsWith("@@");
        if (isAllow) line = line[2..];
        string pattern = line, options = "";
        if (Options.Match(line) is { Success: true } m) (pattern, options) = (line[..m.Index], m.Groups[1].Value);
        if (pattern.Length > 1 && pattern[0] == '/' && pattern[^1] == '/') return false; // raw regular expression

        var page = PageHost.Match(pattern.ToLowerInvariant());
        var rule = new Rule();
        if (pattern.StartsWith("||")) (rule.HostAnchor, pattern) = (true, pattern[2..]);
        else if (pattern.StartsWith('|')) (rule.StartAnchor, pattern) = (true, pattern[1..]);
        if (pattern.EndsWith('|')) (rule.EndAnchor, pattern) = (true, pattern[..^1]);
        if (!rule.EndAnchor) pattern = pattern.TrimEnd('*');
        if (!rule.HostAnchor && !rule.StartAnchor) pattern = pattern.TrimStart('*');
        if (!Ascii.IsValid(pattern) || !pattern.Any(char.IsAsciiLetterOrDigit)) return false;

        Kind kinds = 0, excluded = 0;
        bool isImportant = false, skippedType = false;
        HashSet<string>? pageLevel = null;
        foreach (var opt in options.Split(',', StringSplitOptions.RemoveEmptyEntries))
        {
            if (Kinds.TryGetValue(opt.TrimStart('~'), out var kind))
            {
                if (opt[0] == '~') excluded |= kind;
                else kinds |= kind;
            }
            else if (opt is "third-party" or "3p") rule.ThirdParty = true;
            else if (opt is "~third-party" or "1p" or "first-party") rule.ThirdParty = false;
            else if (opt.StartsWith("domain="))
            {
                if (Domains(opt[7..], '|') is not { } d) return false;
                (rule.Include, rule.Exclude) = d;
            }
            else if (opt == "match-case") rule.MatchCase = true;
            else if (opt == "important") isImportant = true;
            else if (opt == "subdocument") kinds |= Kind.Frame;
            else if (opt is "popup" or "object" || opt == "document" && !isAllow) skippedType = true;
            else if (opt == "document") pageLevel = allowPage;
            else if (opt == "elemhide") pageLevel = pageLevel == allowPage ? allowPage : allowHiding;
            else if (opt == "generichide") pageLevel ??= allowGeneric;
            else if (opt is not ("~subdocument" or "~object" or "~document" or "~popup")) return false;
        }
        if (pageLevel != null)
        {
            if (page.Success) pageLevel.Add(page.Groups[1].Value);
            return page.Success;
        }
        if (kinds == 0 && skippedType) return false;
        rule.Kinds = kinds != 0 ? kinds : Kind.AllButFrame & ~excluded; // never the page the user opened
        rule.Pattern = rule.MatchCase ? pattern : pattern.ToLowerInvariant();
        (isAllow ? allow : isImportant ? important : block).Add(rule);
        return true;
    }

    public bool ShouldBlock(string url, Kind kind, string topHost)
    {
        if (!Address.IsWeb(url) && !url.StartsWith("ws") || Hosts.Suffixes(topHost).Any(allowPage.Contains)) return false;
        var request = new Request(url, kind, topHost);
        return important.Matches(request) || block.Matches(request) && !allow.Matches(request);
    }

    static string Css(IEnumerable<string> selectors) => // one rule each, so an invalid selector only disables itself
        string.Concat(selectors.Select(s => s + "{display:none!important}\n"));

    /// <summary>The style sheet that hides ad boxes on a site.</summary>
    public string HidingCss(string host)
    {
        var hosts = Hosts.Suffixes(host).ToHashSet();
        if (hosts.Overlaps(allowPage) || hosts.Overlaps(allowHiding)) return "";
        bool Applies((string Selector, List<string> Exclude) x) => !hosts.Overlaps(x.Exclude)
            && !(unhide.TryGetValue(x.Selector, out var off) && hosts.Overlaps(off));
        var css = Css(hosts.SelectMany(h => hide.TryGetValue(h, out var l) ? l : new()).Where(Applies).Select(x => x.Selector));
        if (!hosts.Overlaps(allowGeneric)) css += genericCss + Css(generic.Where(Applies).Select(x => x.Selector));
        return css;
    }
}

/// <summary>Downloads the filter lists and keeps them fresh.</summary>
public class Blocker
{
    static readonly TimeSpan MaxAge = TimeSpan.FromDays(4);
    readonly string folder;
    readonly string[] urls;
    public Filters? Filters { get; private set; }

    public Blocker(string folder, string baseUrl = "https://easylist.to/easylist/")
    {
        Directory.CreateDirectory(this.folder = folder);
        urls = new[] { baseUrl + "easylist.txt", baseUrl + "easyprivacy.txt" };
    }

    public async Task RunAsync()
    {
        while (true)
        {
            try { await Task.Run(RefreshAsync); }
            catch (Exception e) when (e is HttpRequestException or IOException or TaskCanceledException or InvalidDataException) { }
            await Task.Delay(TimeSpan.FromHours(1)); // also the retry delay when offline
        }
    }

    public async Task RefreshAsync()
    {
        var files = urls.Select(u => Path.Combine(folder, Path.GetFileName(u))).ToArray();
        if (Filters == null && files.All(File.Exists)) Filters = new Filters(files.Select(File.ReadAllText));
        if (files.All(f => File.Exists(f) && DateTime.UtcNow - File.GetLastWriteTimeUtc(f) < MaxAge)) return;
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(60), MaxResponseContentBufferSize = 30_000_000 };
        var texts = await Task.WhenAll(urls.Select(u => http.GetStringAsync(u)));
        if (!texts.All(t => t.StartsWith("[Adblock"))) throw new InvalidDataException("not a filter list");
        for (var i = 0; i < files.Length; i++) File.WriteAllText(files[i], texts[i]);
        Filters = new Filters(texts);
    }
}
