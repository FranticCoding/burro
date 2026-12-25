import re, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import adblock

def one(text):
    return adblock.convert({"x": text})["x"]

def hits(rule, url):
    return bool(re.search(rule["trigger"]["url-filter"], url, re.I))

class Convert(unittest.TestCase):
    def test_host_rule(self):
        r, = one("||ads.com^$third-party")
        self.assertTrue(hits(r, "https://ads.com/x") and hits(r, "https://a.b.ads.com:8080/"))
        self.assertFalse(hits(r, "https://badads.com/") or hits(r, "https://ads.com.au/") or hits(r, "https://x.com/?u=ads.com/"))
        self.assertEqual(r["trigger"]["load-type"], ["third-party"])
        self.assertNotIn("document", r["trigger"]["resource-type"])

    def test_patterns(self):
        r, = one("/banner/*/ad.js^")
        self.assertTrue(hits(r, "https://a.com/banner/1/ad.js") and hits(r, "https://a.com/banner/1/ad.js?x"))
        self.assertFalse(hits(r, "https://a.com/banner/1/ad.json"))
        r, = one("|https://a.com/x.gif|")
        self.assertTrue(hits(r, "https://a.com/x.gif"))
        self.assertFalse(hits(r, "https://a.com/x.gif?1"))

    def test_options(self):
        r, = one("/ad.$script,image,domain=a.com|~b.a.com")
        self.assertEqual(r["trigger"]["resource-type"], ["image", "script"])
        self.assertEqual(r["trigger"]["if-domain"], ["*a.com"])
        r, = one("/ad/*$~script")
        self.assertNotIn("script", r["trigger"]["resource-type"])
        for skipped in ("||a.com^$popup", "||a.com^$document", "/a[0-9]{3}/", "||a.com^$csp=x", "/ad/*$domain=google.*", "! c", "||a.com^$removeparam=x"):
            self.assertEqual(one(skipped), [], skipped)

    def test_order_and_sharing(self):
        out = adblock.convert({"a": "@@||ok.com^\n||x.com^\n||y.com^$important", "b": "||z.com^"})
        self.assertEqual([r["action"]["type"] for r in out["a"]], ["block", "ignore-previous-rules", "block"])
        self.assertEqual([r["action"]["type"] for r in out["b"]], ["block", "ignore-previous-rules"])

    def test_hiding(self):
        r = one("##.ad\na.com#@#.ad\nb.com,c.com##.promo\nc.com#@#.promo\nd.com#?#x:-abp-has(y)\n@@||e.com^$generichide")
        self.assertEqual(r[0]["trigger"]["unless-domain"], ["*a.com"])
        self.assertEqual(r[1]["trigger"]["if-domain"], ["*e.com"])
        self.assertEqual(r[2]["trigger"]["if-domain"], ["*b.com"])
        self.assertEqual(len(r), 3)

if __name__ == "__main__":
    unittest.main()
