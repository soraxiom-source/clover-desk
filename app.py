#!/usr/bin/env python3
"""CloverDesk: Mac manager for hakchi-modded Famicom / NES Classic Mini.  http://localhost:8790"""
import json
import os
import subprocess
import tempfile
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import console
import device
import usbgames

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("CLOVERDESK_PORT", "8790"))
JOBS = {}


def start_job(kind, fn):
    jid = uuid.uuid4().hex[:8]
    job = {"id": jid, "kind": kind, "state": "running", "message": "", "started": time.time()}
    JOBS[jid] = job

    def run():
        try:
            job["result"] = fn(job)
            job["state"] = "done"
        except Exception as e:
            traceback.print_exc()
            job["state"] = "error"
            job["message"] = str(e)
    threading.Thread(target=run, daemon=True).start()
    return job


def job_memboot(job):
    def say(s):
        job["message"] = s
    device.shell.close()
    device.memboot(say)
    console._info_cache.clear()
    return "ok"


def job_backup(kinds):
    def fn(job):
        dest = console.backup_dir()
        out = {"dir": dest, "files": []}
        if "kernel" in kinds:
            job["message"] = "カーネルを読み出し中"
            p, k = console.backup_kernel(dest)
            out["files"].append(os.path.basename(p))
            out["kernel"] = {x: k.get(x) for x in ("md5", "stock", "linux", "hakchi_version")}
        if "saves" in kinds:
            job["message"] = "セーブデータを読み出し中"
            job["done"] = 0
            out["files"].append(os.path.basename(console.backup_saves(dest, job)))
        if "nandc" in kinds:
            job["message"] = "保存領域を丸ごと読み出し中"
            job["done"] = 0
            out["files"].append(os.path.basename(console.backup_nandc(dest, job)))
        job["message"] = "完了"
        return out
    return fn


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _json(self):
        b = self._body()
        return json.loads(b) if b else {}

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def _route(self, method):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            r = self._dispatch(method, u.path, q)
            if r is not None:
                self._send(200, r)
        except (ValueError, device.DeviceError, RuntimeError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def _dispatch(self, m, path, q):
        if m == "GET" and path in ("/", "/index.html"):
            with open(os.path.join(HERE, "static", "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
            return None
        if m == "GET" and path == "/api/status":
            mode = device.probe()
            return {"mode": mode, "sticks": usbgames.find_sticks(),
                    "busy": [j for j in JOBS.values() if j["state"] == "running"]}
        if m == "POST" and path == "/api/memboot":
            return start_job("memboot", job_memboot)
        if m == "GET" and path.startswith("/api/jobs/"):
            j = JOBS.get(path.rsplit("/", 1)[1])
            if not j:
                raise ValueError("ジョブがありません")
            return j
        if m == "GET" and path == "/api/console/info":
            return console.info(refresh=q.get("refresh") == "1")
        if m == "GET" and path == "/api/console/games":
            return {"games": console.internal_games()}
        if m == "POST" and path == "/api/console/reboot":
            device.shell.exec("(sleep 1; reboot -f) >/dev/null 2>&1 &", idle_timeout=5)
            device.shell.close()
            console._info_cache.clear()
            return {"ok": True}
        if m == "POST" and path == "/api/backup":
            kinds = self._json().get("kinds") or ["kernel", "saves"]
            return start_job("backup", job_backup(set(kinds)))
        if m == "POST" and path == "/api/open-backups":
            os.makedirs(console.BACKUP_ROOT, exist_ok=True)
            subprocess.run(["open", console.BACKUP_ROOT])
            return {"ok": True}
        # --- USB stick ---
        if m == "GET" and path == "/api/usb":
            return usbgames.listing(q["dir"])
        if m == "GET" and path == "/api/usb/image":
            p = usbgames.image_path(q["dir"], q["code"])
            if not os.path.exists(p):
                p = os.path.join(HERE, "static", "noimage.png")
            with open(p, "rb") as f:
                self._send(200, f.read(), "image/png")
            return None
        if m == "POST" and path == "/api/usb/add":
            data = self._body()
            code = usbgames.add_game(q["dir"], q["filename"], data, name=q.get("name"),
                                     folder=q.get("folder") or None, players=q.get("players", "1"))
            return {"code": code}
        if m == "POST" and path == "/api/usb/edit":
            b = self._json()
            usbgames.edit_game(b["dir"], b["code"], b.get("fields", {}))
            return {"ok": True}
        if m == "POST" and path == "/api/usb/setimage":
            data = self._body()
            with tempfile.NamedTemporaryFile(suffix=os.path.splitext(q.get("filename", "x.png"))[1]) as t:
                t.write(data)
                t.flush()
                usbgames.set_image(q["dir"], q["code"], t.name)
            return {"ok": True}
        if m == "POST" and path == "/api/usb/move":
            b = self._json()
            usbgames.move_game(b["dir"], b["code"], b["folder"])
            return {"ok": True}
        if m == "POST" and path == "/api/usb/remove":
            b = self._json()
            return {"saved_to": usbgames.remove_game(b["dir"], b["code"])}
        if m == "POST" and path == "/api/usb/eject":
            vol = usbgames._stick(self._json()["dir"])["volume"]
            r = subprocess.run(["diskutil", "eject", vol], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip() or r.stdout.strip())
            return {"ok": True}
        self._send(404, {"error": "not found"})
        return None


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"CloverDesk http://localhost:{PORT}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
