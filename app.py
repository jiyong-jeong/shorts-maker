#!/usr/bin/env python3
"""
쇼츠 만들기 대시보드 (내 컴퓨터에서만 동작하는 로컬 웹 화면)

실행: python3 app.py  (또는 '쇼츠만들기.command' 더블클릭)
브라우저에서 http://127.0.0.1:8765 이 자동으로 열림.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import make_shorts
import settings

HOST, PORT = "127.0.0.1", 8765
BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "결과물")
os.makedirs(OUT_DIR, exist_ok=True)

job = {"running": False, "percent": 0, "message": "", "output": None, "error": None}
job_lock = threading.Lock()


def safe_name(s, default="쇼츠"):
    s = re.sub(r"[\\/:*?\"<>|\n\r\t]", "", s or "").strip()
    return (s or default)[:40]


def save_data_url(data_url, folder, name):
    header, b64 = data_url.split(",", 1)
    ext = os.path.splitext(name)[1].lower()
    if not ext:
        m = re.search(r"data:\w+/(\w+)", header)
        ext = "." + (m.group(1) if m else "bin")
    path = os.path.join(folder, f"{len(os.listdir(folder)):03d}{ext}")
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64))
    return path


def build_worker(payload):
    tmp = tempfile.mkdtemp(prefix="shorts_up_")
    try:
        scenes = []
        for sc in payload["scenes"]:
            img = save_data_url(sc["data"], tmp, sc.get("name", "img.jpg"))
            scenes.append({"image": img, "text": sc.get("text", "").strip()})
        bgm = None
        if payload.get("bgm"):
            bgm = save_data_url(payload["bgm"]["data"], tmp, payload["bgm"].get("name", "bgm.mp3"))

        title = payload.get("title", "").strip()
        fname = f"{safe_name(title)}_{datetime.now():%Y%m%d_%H%M%S}.mp4"
        out = os.path.join(OUT_DIR, fname)

        def progress(pct, msg):
            with job_lock:
                job["percent"], job["message"] = pct, msg

        secs = make_shorts.build_video(
            scenes, out, title=title,
            voice=payload.get("voice") or "Yuna",
            rate=int(payload.get("rate") or 190),
            bgm=bgm, bgm_volume=float(payload.get("bgmVolume") or 0.12),
            no_tts=bool(payload.get("noTts")), progress=progress)
        with job_lock:
            job.update(running=False, percent=100,
                       message=f"완료 ({secs:.1f}초)", output=fname)
    except Exception as e:  # 화면에 오류를 그대로 보여 줌
        with job_lock:
            job.update(running=False, error=str(e), message="오류가 발생했습니다")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def allowed(self):
        """다른 웹사이트가 이 서버를 몰래 호출하지 못하게 막음."""
        ok_hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        if self.headers.get("Host") not in ok_hosts:
            self.send_error(403)
            return False
        origin = self.headers.get("Origin")
        if self.command == "POST":
            if origin and origin.replace("http://", "") not in ok_hosts:
                self.send_error(403)
                return False
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self.send_error(415)
                return False
        return True

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def send_file(self, path, ctype):
        size = os.path.getsize(path)
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                elif m.group(2):
                    start = size - int(m.group(2))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        length = end - start + 1
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1 << 16, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)

    def video_path(self, name):
        name = os.path.basename(unquote(name))
        path = os.path.join(OUT_DIR, name)
        return path if os.path.isfile(path) else None

    def do_GET(self):
        if not self.allowed():
            return
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            self.send_file(os.path.join(BASE, "dashboard.html"), "text/html; charset=utf-8")
        elif p == "/api/settings":
            self.send_json({"fields": settings.public_view()})
        elif p == "/api/voices":
            self.send_json({"voices": make_shorts.korean_voices()})
        elif p == "/api/status":
            with job_lock:
                self.send_json(dict(job))
        elif p == "/api/videos":
            items = []
            for f in sorted(os.listdir(OUT_DIR), reverse=True):
                fp = os.path.join(OUT_DIR, f)
                if f.lower().endswith(".mp4") and os.path.isfile(fp):
                    st = os.stat(fp)
                    items.append({"name": f, "size": st.st_size,
                                  "time": datetime.fromtimestamp(st.st_mtime).strftime("%Y. %m. %d. %H:%M")})
            items.sort(key=lambda x: os.path.getmtime(os.path.join(OUT_DIR, x["name"])), reverse=True)
            self.send_json({"videos": items})
        elif p.startswith("/video/"):
            path = self.video_path(p[len("/video/"):])
            if path:
                self.send_file(path, "video/mp4")
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def do_POST(self):
        if not self.allowed():
            return
        p = self.path
        if p == "/api/build":
            data = self.read_json()
            if not data.get("scenes"):
                return self.send_json({"ok": False, "error": "사진을 한 장 이상 넣어 주세요."}, 400)
            with job_lock:
                if job["running"]:
                    return self.send_json({"ok": False, "error": "이미 영상을 만들고 있습니다."}, 409)
                job.update(running=True, percent=0, message="준비 중", output=None, error=None)
            threading.Thread(target=build_worker, args=(data,), daemon=True).start()
            self.send_json({"ok": True})
        elif p == "/api/preview-voice":
            data = self.read_json()
            tmp = tempfile.mkdtemp(prefix="voice_")
            try:
                aiff = os.path.join(tmp, "v.aiff")
                m4a = os.path.join(tmp, "v.m4a")
                text = (data.get("text") or "안녕하세요. 이 목소리로 읽어 드립니다.")[:200]
                make_shorts.run(["say", "-v", data.get("voice") or "Yuna",
                                 "-r", str(int(data.get("rate") or 190)), "-o", aiff, text])
                make_shorts.run(["ffmpeg", "-y", "-i", aiff, "-c:a", "aac", m4a])
                self.send_file(m4a, "audio/mp4")
            except Exception as e:
                self.send_json({"error": str(e)}, 500)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        elif p == "/api/reveal":
            data = self.read_json()
            path = self.video_path(data.get("name", "")) if data.get("name") else None
            subprocess.run(["open", "-R", path] if path else ["open", OUT_DIR])
            self.send_json({"ok": True})
        elif p == "/api/settings":
            data = self.read_json()
            settings.update(values=data.get("values"), clear=data.get("clear"))
            self.send_json({"ok": True, "fields": settings.public_view()})
        elif p == "/api/settings/test":
            ok, msg = settings.test(self.read_json().get("name", ""))
            self.send_json({"ok": ok, "message": msg})
        elif p == "/api/delete":
            data = self.read_json()
            path = self.video_path(data.get("name", ""))
            if path:
                # 휴지통으로 이동 (복구 가능)
                subprocess.run(["osascript", "-e",
                                f'tell application "Finder" to delete POSIX file "{path}"'],
                               capture_output=True)
            self.send_json({"ok": True})
        else:
            self.send_error(404)


def main():
    if not shutil.which("ffmpeg"):
        print("ffmpeg가 설치되어 있지 않습니다. 터미널에서 'brew install ffmpeg' 실행 후 다시 시도해 주세요.")
        return
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        print("이미 실행 중입니다. 브라우저를 엽니다.")
        webbrowser.open(f"http://{HOST}:{PORT}")
        return
    url = f"http://{HOST}:{PORT}"
    print(f"쇼츠 만들기 대시보드: {url}")
    print("이 창을 닫으면 대시보드가 종료됩니다.")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
