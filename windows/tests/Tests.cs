using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using Burro;

var failed = 0;
void Check(string name, bool ok) { Console.WriteLine((ok ? "PASS " : "FAIL ") + name); if (!ok) failed++; }
Filters F(string text) => new(new[] { text });
bool Hit(string rules, string url, Kind kind = Kind.Script, string top = "site.org") => F(rules).ShouldBlock(url, kind, top);

// "--judge lists... < requests" prints one verdict per "kind top url" line, to compare with ../adblock.py
if (args.Length > 0)
{
    var watch = Stopwatch.StartNew();
    var filters = new Filters(args.Select(File.ReadAllText));
    Console.Error.WriteLine($"{filters.Count} rules in {watch.ElapsedMilliseconds} ms");
    watch.Restart();
    var n = 0;
    for (string? line; (line = Console.ReadLine()) != null; n++)
    {
        var p = line.Split(' ', 3);
        Console.WriteLine(filters.ShouldBlock(p[2], Enum.Parse<Kind>(p[0]), p[1]) ? 1 : 0);
    }
    Console.Error.WriteLine($"{n} requests, {watch.Elapsed.TotalMicroseconds / Math.Max(n, 1):F0} us each");
    return 0;
}

foreach (var (text, want) in new[] { ("example.com", "https://example.com"), ("localhost:8080/x", "http://localhost:8080/x"),
    ("192.168.1.1", "http://192.168.1.1"), ("[::1]:80", "http://[::1]:80"), ("http://a.b", "http://a.b"), ("burro:history", "burro:history") })
    Check("address " + text, Address.ToUri(text) == want);
foreach (var text in new[] { "donkey", "what is example.com", "3.14", "999.1.1.1", "javascript:alert(1)", "a@b.com" })
    Check("search " + text, Address.ToUri(text)!.StartsWith(Address.SearchUrl));
Check("empty address", Address.ToUri("  ") == null);

Check("host rule", Hit("||ads.com^", "https://x.ads.com/a") && !Hit("||ads.com^", "https://badads.com/") && !Hit("||ads.com^", "https://ads.com.au/"));
Check("third-party", Hit("||ads.com^$third-party", "https://ads.com/a") && !Hit("||ads.com^$third-party", "https://ads.com/a", top: "www.ads.com"));
Check("wildcard and end", Hit("/ban/*/ad.js^", "https://a.com/ban/1/ad.js") && !Hit("/ban/*/ad.js^", "https://a.com/ban/1/ad.json"));
Check("anchors", Hit("|https://a.com/x.gif|", "https://a.com/x.gif") && !Hit("|https://a.com/x.gif|", "https://a.com/x.gif?1"));
Check("types", Hit("/ad.$image", "https://a.com/ad.png", Kind.Image) && !Hit("/ad.$image", "https://a.com/ad.png"));
Check("pages are never blocked", !Hit("||ads.com^", "https://ads.com/", Kind.Frame) && Hit("||ads.com^$subdocument", "https://ads.com/", Kind.Frame));
Check("domains", Hit("/ad/*$domain=site.org", "https://a.com/ad/1") && !Hit("/ad/*$domain=~site.org", "https://a.com/ad/1"));
Check("exception", !Hit("||ads.com^\n@@||ads.com/ok", "https://ads.com/ok") && Hit("||ads.com^$important\n@@||ads.com/ok", "https://ads.com/ok"));
Check("page exception", !Hit("||ads.com^\n@@||site.org^$document", "https://ads.com/"));
var css = F("##.ad\na.com#@#.ad\nb.com##.promo\n##x{}\n@@||e.com^$generichide");
Check("hiding", css.HidingCss("z.com").Contains(".ad{") && !css.HidingCss("z.com").Contains("promo") && css.HidingCss("w.b.com").Contains(".promo{"));
Check("hiding exceptions", css.HidingCss("a.com") == "" && css.HidingCss("e.com") == "" && !css.HidingCss("z.com").Contains("x{}"));

var dir = Directory.CreateTempSubdirectory().FullName;
var store = new Store(dir);
store.Visit("https://a.com/"); store.Visit("https://b.com/"); store.Visit("https://b.com/"); store.Visit("burro:start");
store.SetTitle("https://b.com/", "<b>Bee</b>");
Check("suggest", store.Suggest("com")[0].Url == "https://b.com/" && store.Suggest("bee com").Count == 1 && store.Data.History.Count == 2);
Check("escaping", !Pages.Render("history", store, false).Contains("<b>Bee"));
Check("bookmark", store.ToggleBookmark("https://a.com/", "A") && !store.ToggleBookmark("https://a.com/", "A"));
store.Save();
Check("saved", new Store(dir).Data.History.Count == 2);
Directory.Delete(dir, true);
Console.WriteLine(failed == 0 ? "all passed" : $"{failed} failed");
return failed;
