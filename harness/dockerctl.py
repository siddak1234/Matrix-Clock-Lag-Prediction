"""Small wrappers around the docker CLI, plus stdlib HTTP helpers."""
import json
import subprocess
import urllib.request


def docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)} -> exit {r.returncode}: {r.stderr.strip()}")
    return r


# Every request here goes to this machine itself, so proxy settings in the
# environment (a hosted notebook may set them) are never used.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, timeout: float = 2.0) -> str:
    with _OPENER.open(url, timeout=timeout) as resp:
        return resp.read().decode()


def http_post_json(url: str, body: dict, timeout: float = 5.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with _OPENER.open(req, timeout=timeout) as resp:
        text = resp.read().decode()
    return json.loads(text) if text else {}


def parse_metrics(text: str, wanted: set) -> dict:
    """Read unlabelled Prometheus samples by name.

    Values are parsed as float, then the caller converts index gauges to int:
    etcd prints values of 1,000,000 and above in exponent form (e.g. 1.234567e+06).
    Labelled samples ('name{...} value') never match a bare name and are skipped.
    """
    out = {}
    for line in text.splitlines():
        if not line or line[0] == "#":
            continue
        name, _, rest = line.partition(" ")
        if name in wanted:
            out[name] = float(rest.split()[0])
    return out


class _UnixHTTPConnection:
    """Minimal HTTP/1.1 GET over the Docker engine's Unix socket (stdlib only)."""

    def __init__(self, path: str):
        import http.client
        import socket

        class Conn(http.client.HTTPConnection):
            def connect(self_inner):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect(path)
                self_inner.sock = s

        self.conn = Conn("localhost")

    def get_json(self, url_path: str):
        self.conn.request("GET", url_path)
        resp = self.conn.getresponse()
        body = resp.read()
        self.conn.close()
        return json.loads(body)


def docker_api_get(url_path: str):
    from .config import DOCKER_SOCK
    return _UnixHTTPConnection(str(DOCKER_SOCK)).get_json(url_path)
