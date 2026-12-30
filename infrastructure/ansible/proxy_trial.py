"""Проверка HTTPS внутри сети loopback одноразового контейнера с Nginx."""
import http.server
import ssl
import subprocess
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_application import render

marker = "fixture-private-139"
headers = {"Cookie": "session=" + marker, "X-Expected-User-Id": "42",
           "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"}


class Probe(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if all(self.headers.get(k) == v for k, v in headers.items()) else 400)
        self.end_headers()

    def log_message(self, *args):
        pass


def drain(tls):
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch
    import time
    from roles.application.files import route

    entered, finish = threading.Event(), threading.Event()

    class Upstream(Probe):
        def do_GET(self):
            if self.path == "/long":
                entered.set()
                if not finish.wait(20):
                    raise TimeoutError
            self.send_response(404 if self.path.startswith("/_next/static/") else 200)
            self.end_headers()
            self.wfile.write(str(self.server.server_port).encode())

    def request(path):
        with urlopen("https://127.0.0.1" + path, context=tls, timeout=25) as response:
            return response.headers.get("X-ImageBoard-Slot"), response.read()

    run = subprocess.run

    def reload(args, **kwargs):
        # В контейнере нет systemd. Сигнал получает реальный master Nginx.
        if args == ["/usr/bin/systemctl", "reload", "nginx"]:
            args = ["/usr/sbin/nginx", "-s", "reload"]
        return run(args, **kwargs)

    route.DIRECTORY.mkdir(exist_ok=True)
    route.execute("init")
    old = Path("/var/cache/imageboard/_next/static/old.js")
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"old")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 13000), Upstream) as a, \
            http.server.ThreadingHTTPServer(("127.0.0.1", 14000), Upstream) as b, \
            ThreadPoolExecutor(max_workers=2) as pool, patch.object(subprocess, "run", reload):
        for server in (a, b):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            long = pool.submit(request, "/long")
            assert entered.wait(5)
            change = pool.submit(route.execute, "temporary")
            deadline = time.monotonic() + 10
            while request("/") != ("temporary", b"14000"):
                if time.monotonic() >= deadline:
                    raise TimeoutError("nginx_new_workers")
                time.sleep(.05)
            assert not change.done() and not long.done()
            finish.set()
            assert long.result(timeout=5) == ("primary", b"13000")
            assert change.result(timeout=10) == "temporary"
            assert request("/_next/static/old.js")[1] == b"old"
            assert route.execute("primary") == "primary"
            assert request("/") == ("primary", b"13000")
            assert route.sample()["failed"] == 0
        finally:
            finish.set()
            for server in (a, b):
                server.shutdown()
    print("OK Nginx, завершение прежнего запроса, смена пары, старая статика, возврат")


def check():
    cert = Path("/tmp/proxy")
    cert.mkdir()
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
                    "-keyout", "privkey.pem", "-out", "fullchain.pem", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], cwd=cert, check=True, stderr=subprocess.PIPE)
    config = render("site.conf", "demo").replace("/etc/letsencrypt/live/demo.example.org", str(cert))
    config = config.replace("10.10.0.10:", "127.0.0.1:")
    page = Path("/var/www/imageboard/cat.html")
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_bytes("<title>Кот</title>".encode())
    Path("/etc/nginx/sites-enabled/default").unlink(missing_ok=True)
    Path("/etc/nginx/conf.d/trial.conf").write_text(config)
    subprocess.run(["nginx", "-t"], check=True)
    subprocess.run(["nginx"], check=True)
    tls = ssl.create_default_context(cafile=str(cert / "fullchain.pem"))
    # Без upstream только точный путь должен возвращать файл.
    with urlopen("https://127.0.0.1/static/cat", context=tls, timeout=5) as response:
        assert response.status == 200 and response.read() == page.read_bytes()
        assert response.headers.get_content_type() == "text/html"
        assert response.headers.get_content_charset() == "utf-8"
        assert "sandbox allow-scripts;" in response.headers["Content-Security-Policy"]
    for path in ("/static/cat/", "/static/cat.html"):
        try:
            urlopen("https://127.0.0.1" + path, context=tls, timeout=5)
            raise AssertionError("Соседний путь должен остаться у Web")
        except HTTPError as error:
            assert error.code == 502
    request = Request("https://127.0.0.1/api/posts/by-tag?key=" + marker, headers=headers)
    with http.server.HTTPServer(("127.0.0.1", 13000), Probe) as server:
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        with urlopen(request, context=tls, timeout=5) as response:
            assert response.status == 200 and "no-store" in response.headers["Cache-Control"]
        thread.join(timeout=5)
    try:
        urlopen(request, context=tls, timeout=5)
        raise AssertionError("Ожидался отказ upstream")
    except HTTPError as error:
        assert error.code == 502 and "no-store" in error.headers["Cache-Control"]
    drain(tls)
    for log in Path("/var/log/nginx").glob("*.log"):
        assert marker not in log.read_text()
    print("OK: TLS, /static/cat, headers, private cache, 200/502, marker absent")


if __name__ == "__main__":
    check()
