import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core

class Address(unittest.TestCase):
    def test_uris(self):
        for text, want in {
            "example.com": "https://example.com", "example.com/a?b=c": "https://example.com/a?b=c",
            "http://example.com": "http://example.com", "localhost:8080/x": "http://localhost:8080/x",
            "192.168.1.1": "http://192.168.1.1", "[::1]:80": "http://[::1]:80", "münchen.de": "https://münchen.de",
            "burro:history": "burro:history",
        }.items():
            self.assertEqual(core.to_uri(text), want)
        self.assertIsNone(core.to_uri("  "))

    def test_searches(self):
        for text in ("donkey", "what is example.com", "3.14", "999.1.1.1", "javascript:alert(1)", "c++ & rust", "a@b.com"):
            self.assertTrue(core.to_uri(text).startswith("https://duckduckgo.com/?q="), text)
        self.assertTrue(core.to_uri("c++ & rust").endswith("c%2B%2B+%26+rust"))

class Files(unittest.TestCase):
    def test_unique_and_contained(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(core.unique_path(d, "../../etc/passwd"), Path(d) / "passwd")
            self.assertEqual(core.unique_path(d, ".."), Path(d) / "download")
            self.assertEqual(core.unique_path(d, ".bashrc"), Path(d) / "bashrc")
            (Path(d) / "a.txt").touch()
            self.assertEqual(core.unique_path(d, "a.txt"), Path(d) / "a (1).txt")

class Data(unittest.TestCase):
    def setUp(self):
        self.s = core.Store(":memory:")

    def test_history(self):
        for u in ("https://a.com/", "https://b.com/", "https://b.com/", "burro:start"):
            self.s.visit(u)
        self.s.set_title("https://b.com/", "Bee 100%")
        self.assertEqual({u for u, _ in self.s.suggest("com")}, {"https://a.com/", "https://b.com/"})
        self.assertEqual(self.s.suggest("com")[0][0], "https://b.com/")
        self.assertEqual(self.s.suggest("0%"), [("https://b.com/", "Bee 100%")])
        self.assertEqual(self.s.suggest("_"), [])
        self.s.clear_history()
        self.assertEqual(self.s.recent(), [])

    def test_bookmarks_and_escaping(self):
        self.assertTrue(self.s.toggle_bookmark("https://a.com/?\"><script>", "<script>x</script>"))
        self.assertNotIn("<script>", core.internal_page("start", self.s))
        self.assertNotIn("a.com", core.internal_page("start", self.s, private=True))
        self.assertFalse(self.s.toggle_bookmark("https://a.com/?\"><script>", ""))
        self.assertNotIn("<script>", core.error_page("x", "<script>", "https://<script>"))

if __name__ == "__main__":
    unittest.main()
