"""Sending a delivery to Box, against a stand-in Box server that checks what it is sent the way Box does."""
import base64
import datetime as dt
import hashlib
import json
import logging
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import box_upload as bu

sha = lambda b: hashlib.sha1(b).hexdigest()
PART = 1000


class FakeBox(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def reply(self, code, body=None, **headers):
        data = json.dumps(body or {}).encode(); self.send_response(code)
        for k, v in headers.items(): self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def handle_any(self):
        S = self.server.state; body = self.rfile.read(int(self.headers.get("Content-Length") or 0)); S["calls"].append(f"{self.command} {self.path}")
        if self.headers["Authorization"] != f"Bearer {S['token']}": return self.reply(401)
        if S["trouble"]: code = S["trouble"].pop(0); return self.reply(code, Retry_After="0")
        if S["expire_after"] and len(S["calls"]) == S["expire_after"]: S["token"] = "second"; return self.reply(401)
        path = self.path.split("?")[0]; base = f"http://127.0.0.1:{self.server.server_port}"
        if path == "/users/me": return self.reply(200, {"login": "someone@example.com", "max_upload_size": S["max"]})
        if path == "/folders/42": return self.reply(200, {"id": "42", "name": "SIG Data Delivery"})
        if path == "/folders/42/items": return self.reply(200, {"total_count": len(S["files"]), "entries": [{"type": "file", "id": i, "name": n, "sha1": sha(b), "size": len(b)} for i, (n, b) in S["files"].items()]})
        m = re.fullmatch(r"/files/(?:(\d+)/)?content", path)
        if m:
            edge = self.headers["Content-Type"].split("boundary=")[1].encode(); parts = [p.split(b"\r\n\r\n", 1) for p in body.split(b"--" + edge)[1:-1]]
            about = json.loads(parts[0][1][:-2]); data = parts[1][1][:-2]
            if self.headers["Content-MD5"] != sha(data): return self.reply(412)
            return self.store(m[1], about["name"], data)
        m = re.fullmatch(r"/files/(?:(\d+)/)?upload_sessions", path)
        if m:
            d = json.loads(body); S["session"] = {"old": m[1], "name": d["file_name"], "size": d["file_size"], "got": {}}
            return self.reply(201, {"id": "s", "part_size": PART, "session_endpoints": {"upload_part": f"{base}/up/s", "commit": f"{base}/up/s/commit", "list_parts": f"{base}/up/s/parts"}})
        if path == "/up/s" and self.command == "PUT":
            a, b, n = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", self.headers["Content-Range"]).groups())
            assert n == S["session"]["size"] and b - a + 1 == len(body) and (len(body) == PART or b == n - 1)
            if self.headers["Digest"] != "sha=" + base64.b64encode(hashlib.sha1(body).digest()).decode(): return self.reply(412)
            if a in S["session"]["got"]: return self.reply(409, {"code": "part_already_uploaded"})
            S["session"]["got"][a] = body
            if S["lose_part"]: S["lose_part"] = False; return self.reply(503, Retry_After="0")
            return self.reply(200, {"part": {"part_id": str(a), "offset": a, "size": len(body), "sha1": sha(body)}})
        if path == "/up/s/parts":
            k = int(re.search(r"offset=(\d+)", self.path)[1]); return self.reply(200, {"entries": [{"part_id": str(a), "offset": a, "size": len(b), "sha1": sha(b)} for a, b in sorted(S["session"]["got"].items())][k:]})
        if path == "/up/s/commit":
            if S["commit_waits"]: S["commit_waits"] -= 1; return self.reply(202, Retry_After="0")
            s = S["session"]; data = b"".join(s["got"][p["offset"]] for p in json.loads(body)["parts"])
            if self.headers["Digest"] != "sha=" + base64.b64encode(hashlib.sha1(data).digest()).decode(): return self.reply(412)
            return self.store(s["old"], s["name"], data)
        self.reply(404)

    def store(self, old, name, data):
        S = self.server.state
        if old is None and any(n == name for n, _ in S["files"].values()): return self.reply(409, {"code": "item_name_in_use"})
        i = old or str(100 + len(S["files"])); S["files"][i] = (name, data)
        if S["lose_file"]: S["lose_file"] = False; return self.reply(503, Retry_After="0")
        self.reply(201, {"entries": [{"id": i, "name": name, "sha1": "0" * 40 if S["damage"] else sha(data), "size": len(data)}]})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


@pytest.fixture
def world(tmp_path, monkeypatch, caplog):
    pub = tmp_path / "pub"; (pub / "sig_package").mkdir(parents=True)
    for name, n in (("a", 300), ("b", 3500)):          # b is over SMALL, so it goes in four parts
        (pub / "sig_package" / f"{name}.tif").write_bytes(os.urandom(n)); (pub / "sig_package" / f"{name}.tif.xml").write_text(f"<m>{name}</m>")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeBox)
    srv.state = {"token": "first", "calls": [], "files": {}, "trouble": [], "expire_after": 0, "commit_waits": 0, "max": 10**12, "damage": False, "lose_part": False, "lose_file": False, "session": None}
    threading.Thread(target=srv.serve_forever, daemon=True).start(); base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(bu, "API", base); monkeypatch.setattr(bu, "UPLOAD", base); monkeypatch.setattr(bu, "SMALL", 1000); monkeypatch.setattr(bu, "WAITS", [0, 0, 0])
    cfg = {"server": {"out_root": str(pub)}, "box": {"not_before": dt.date(2000, 1, 1), "never": ["*cbh*"], "deliveries": {"sig": {"files": {"sig_package/*.tif": 2}}}}}
    log = logging.getLogger("box"); log.setLevel(logging.INFO); caplog.set_level(logging.INFO); tokens = iter(["first", "second"])

    def go(*args, answer="y"):
        return bu.run(cfg, ["sig", "--folder", "https://x.app.box.com/folder/42?s=1", *args], log, ask_token=lambda why: next(tokens), ask=lambda q: answer)
    yield type("W", (), {"pub": pub / "sig_package", "box": srv.state, "cfg": cfg, "go": staticmethod(go), "caplog": caplog, "log": log})
    srv.shutdown()


def arrived(w): return {n: b for n, b in w.box["files"].values()}
def local(w): return {p.name: p.read_bytes() for p in w.pub.iterdir()}


def test_folder_number_from_the_address():
    assert bu.folder_id("https://trpa.app.box.com/folder/438284176663") == bu.folder_id("438284176663") == bu.folder_id(" https://trpa.app.box.com/folder/438284176663?page=2 ") == "438284176663"
    with pytest.raises(SystemExit): bu.folder_id("https://trpa.app.box.com/s/abc123")          # a share link has no folder number


def test_a_check_sends_nothing_and_needs_no_token(world):
    world.go(); assert world.box["calls"] == []


def test_every_file_arrives_whole_with_its_metadata(world):
    world.go("--upload"); assert arrived(world) == local(world) and len(arrived(world)) == 4


def test_nothing_is_sent_without_a_yes(world):
    with pytest.raises(SystemExit): world.go("--upload", answer="n")
    assert not world.box["files"]


def test_limit_sends_whole_pairs(world):
    world.go("--upload", "--limit", "1"); assert sorted(arrived(world)) == ["a.tif", "a.tif.xml"]


def test_a_second_run_sends_only_what_is_missing(world):
    world.go("--upload", "--limit", "1"); world.box["calls"].clear(); world.box["token"] = "second"; world.go("--upload")
    assert arrived(world) == local(world) and not any("content" in c for c in world.box["calls"] if "a.tif" in c) and sum("POST /files/content" in c for c in world.box["calls"]) == 1


def test_a_different_file_of_the_same_name_is_left_alone(world):
    world.box["files"]["7"] = ("a.tif", b"someone else's")
    with pytest.raises(SystemExit) as e: world.go("--upload")
    assert arrived(world)["a.tif"] == b"someone else's" and "a.tif" in str(e.value) and arrived(world)["b.tif"] == local(world)["b.tif"]


def test_new_version_replaces_it_when_asked(world):
    world.box["files"].update({"7": ("a.tif", b"old"), "8": ("b.tif", b"old")}); world.go("--upload", "--new-version"); assert arrived(world) == local(world) and len(world.box["files"]) == 4


def test_the_hour_running_out_asks_for_a_new_token(world):
    world.box["expire_after"] = 7; world.go("--upload"); assert arrived(world) == local(world)
    assert "first" not in world.caplog.text and "second" not in world.caplog.text          # tokens never reach the log


@pytest.mark.parametrize("pasted", ["", "\x16", "fir st"])          # nothing, Ctrl+V taken as a character by the old Windows console, and a broken paste
def test_a_paste_that_is_not_a_token_is_asked_for_again_before_box_sees_it(world, pasted):
    asked = []; tokens = iter([pasted, "first"])
    bu.run(world.cfg, ["sig", "--folder", "42", "--upload"], world.log, ask_token=lambda why: (asked.append(why), next(tokens))[1], ask=lambda q: "y")
    assert arrived(world) == local(world) and len(asked) == 2 and "right-click" in asked[1] and sum("/users/me" in c for c in world.box["calls"]) == 1
    assert not pasted or pasted not in asked[1]                         # what was pasted is never shown back


def test_three_bad_pastes_stop_with_plain_words(world):
    with pytest.raises(SystemExit) as e: bu.run(world.cfg, ["sig", "--folder", "42", "--upload"], world.log, ask_token=lambda why: "", ask=lambda q: "y")
    assert "token" in str(e.value) and world.box["calls"] == []


def test_busy_box_is_tried_again(world):
    world.box["trouble"] = [429, 503]; world.box["commit_waits"] = 2; world.go("--upload"); assert arrived(world) == local(world)


@pytest.mark.parametrize("lost", ["lose_part", "lose_file"])
def test_an_answer_lost_after_the_data_arrived(world, lost):
    world.box[lost] = True; world.go("--upload"); assert arrived(world) == local(world)


def test_a_damaged_upload_is_reported(world):
    world.box["damage"] = True
    with pytest.raises(SystemExit) as e: world.go("--upload")
    assert "a.tif" in str(e.value)


@pytest.mark.parametrize("spoil, says", [
    (lambda w: (w.pub / "a.tif.xml").unlink(), "metadata"),
    (lambda w: (w.pub / "a.tif").unlink(), "expected 2"),
    (lambda w: (w.pub / "a.tif").rename(w.pub / "cbh.tif"), "cbh"),
    (lambda w: w.cfg["box"].update(not_before=dt.date(2100, 1, 1)), "older"),
    (lambda w: (w.pub / "a.tif").write_bytes(b""), "empty")])
def test_a_bad_delivery_is_stopped_before_box(world, spoil, says):
    spoil(world)
    with pytest.raises(SystemExit) as e: world.go("--upload")
    assert says in str(e.value) and world.box["calls"] == []


def test_the_real_settings_name_real_deliveries():
    from src.io import load_config
    B = load_config()["box"]; assert {"sig", "trpa", "dri", "report"} <= set(B["deliveries"]) and "*cbh*" in B["never"] and isinstance(B["not_before"], dt.date)
