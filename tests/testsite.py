"""The small website the end-to-end tests browse. Run directly to serve it: python3 testsite.py [port]"""
import http.server
import sys

PAGES = {
    "/": "<title>Page One</title><h1>Hello Burro</h1><p>burro burro</p><a href=/two>two</a>",
    "/two": "<title>Page Two</title><h1>Second</h1>",
    "/popup": "<title>Popup</title><button id=b onclick=\"window.open('/two')\">x</button>",
    "/frame": "<title>Frame</title><iframe src='burro:history' id=f></iframe>",
    "/ads": "<title>Ads</title><script src='/adtest/ad.js'></script><div class=promo id=p>ad</div><p id=q>text</p>",
    "/adtest/ad.js": "window.adLoaded = 1",
    "/cookie": "<title>Cookie</title>",
    "/lists/easylist.txt": "[Adblock]\n/adtest/*\n##.promo\n",
    "/lists/easyprivacy.txt": "[Adblock]\n/x-tracker/*\n",
}
TYPES = {"js": "text/javascript", "txt": "text/plain"}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"x" * 50000 if self.path == "/file" else PAGES.get(self.path, "").encode()
        self.send_response(200 if body else 404)
        if self.path == "/file":
            self.send_header("Content-Disposition", 'attachment; filename="../test.bin"')
            self.send_header("Content-Type", "application/octet-stream")
        else:
            self.send_header("Content-Type", TYPES.get(self.path.rpartition(".")[2], "text/html"))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def serve(port=0):
    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8777).serve_forever()
