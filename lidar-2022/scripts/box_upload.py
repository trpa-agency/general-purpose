"""Check a finished delivery, send it to a Box folder, and confirm that every file arrived intact.

    python scripts\\box_upload.py sig                                   check only: lists the files and any problem. Nothing is sent
    python scripts\\box_upload.py sig --open                            the same, then shows the files in File Explorer, to drag into Box by hand
    python scripts\\box_upload.py sig --folder "ADDRESS" --upload --limit 1      send the first raster and its metadata, as a trial
    python scripts\\box_upload.py sig --folder "ADDRESS" --upload                send the rest

ADDRESS is what the browser shows with the Box folder open, such as https://trpa.app.box.com/folder/123456789.
Deliveries (sig, trpa, dri, hydro, report) are listed under `box` in config.yaml.

A script cannot use the browser's sign-in, so it asks for a Box developer token. Once: open https://app.box.com/developers/console, New App,
User, Create, then on the Configuration tab allow it to write files and save. Each time: press Generate Developer Token on that tab.
The token lasts an hour. It is typed out of sight, never saved, and never logged. If it runs out the script asks for another and carries on.
Paste it with a right-click: in the old Windows console Ctrl+V does not paste at a hidden prompt.

It only adds files. A file already in the folder with the same content is skipped, so rerun the same command after any failure. A file with
the same name and different content is left alone and named at the end, unless --new-version is given; Box then keeps the old one as a version.
"""
import argparse
import base64
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import sys
import time
from fnmatch import fnmatch
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.io import load_config, get_logger

API = "https://api.box.com/2.0"
UPLOAD = "https://upload.box.com/api/2.0"
SMALL = 25_000_000                    # bytes. Box takes up to 50 MB in one piece, and files of 20 MB or more in parts
WAITS = [5, 15, 30, 60, 120]          # seconds between tries when Box is busy or the line drops


def folder_id(text: str) -> str:
    """The folder number in a Box address, or the number itself."""
    m = re.fullmatch(r"\s*(\d+)\s*", text) or re.search(r"box\.com/folder/(\d+)", text)
    if not m:
        raise SystemExit(f"No folder number in {text!r}. Open the folder in Box and copy the address, which looks like https://trpa.app.box.com/folder/123456789. A share link (/s/...) will not work.")
    return m[1]


def delivery_files(cfg: dict, name: str) -> tuple:
    """{file: its size and date}, each raster followed by its metadata; notes; and problems that must be fixed before sending."""
    B = cfg["box"]; D = B["deliveries"][name]; root = ROOT if D.get("from") == "repo" else Path(cfg["server"]["out_root"])
    files, notes, problems, bare = {}, [], [], []
    if not root.exists():
        return {}, [], [f"cannot see {root}"]
    for pattern, expected in D["files"].items():
        found = sorted(root.glob(pattern))
        if not found:
            notes.append(f"not made yet: {pattern}"); continue
        if len(found) != expected:
            problems.append(f"{pattern}: expected {expected} files, found {len(found)}")
        for p in found:
            files[p] = p.stat(); xml = p.with_name(p.name + ".xml")
            if p.suffix.lower() == ".tif":
                try:
                    files[xml] = xml.stat()
                except FileNotFoundError:
                    bare.append(p)
    if not files:
        problems.append("nothing to send")
    names = [p.name.lower() for p in files]
    for why, bad in ((f"older than {B['not_before']:%b %d}, so not from the last run", [p for p, s in files.items() if dt.date.fromtimestamp(s.st_mtime) < B["not_before"]]),
                     ("without metadata; run write_metadata.py first", bare),
                     ("empty", [p for p, s in files.items() if s.st_size == 0]),
                     ("on the list that never goes out", [p for p in files if any(fnmatch(p.name.lower(), n) for n in B["never"])]),
                     ("with a name used twice", [p for p in files if names.count(p.name.lower()) > 1])):
        if bad:
            problems.append(f"{len(bad)} {why}: {', '.join(p.name for p in bad[:3])}{' and others' if len(bad) > 3 else ''}")
    return files, notes, problems


def careful(ask_token):
    """ask_token, passing on only text that could be a token. The hidden prompt reads one key at a time, so the old Windows console hands it Ctrl+V as a character
    instead of pasting, and Box answers an empty or garbled token with a bare 400."""
    def ask(why: str) -> str:
        for _ in range(3):
            t = ask_token(why).strip()
            if re.fullmatch(r"[A-Za-z0-9._~+/=-]+", t):
                return t
            why = f"That was {'empty' if not t else 'not a token'}. In this window paste with a right-click, not Ctrl+V. Paste a Box developer token"
        raise SystemExit("No token was given, so nothing was sent. Press Generate Developer Token again, copy it, then paste with a right-click and press Enter")
    return ask


def call(box: dict, method: str, url: str, ok=(200, 201), again=(), headers=None, **kw):
    """One request to Box. Tries again when Box is busy or the line drops, and asks for a new token when the hour is up."""
    waits = list(WAITS); refused = 0
    while True:
        why = pause = None
        try:
            r = box["web"].request(method, url, headers={**(headers or {}), "Authorization": f"Bearer {box['token']}"}, timeout=(30, 600), **kw)
            if r.status_code in ok:
                return r
            if r.status_code == 401 and refused < 3:
                refused += 1; box["token"] = box["ask_token"]("Box did not accept that token, or its hour is up"); continue
            if r.status_code in again:                                  # Box is still putting the parts together
                time.sleep(int(r.headers.get("Retry-After") or 5)); continue
            if r.status_code != 429 and r.status_code < 500:
                return r                                                # the caller explains it
            why = f"Box answered {r.status_code}"; pause = r.headers.get("Retry-After")
        except (requests.ConnectionError, requests.Timeout) as e:
            why = type(e).__name__
        if not waits:
            raise IOError(f"{why}, and trying again did not help")
        wait = waits.pop(0); time.sleep(int(pause) if pause else wait)


def must(r, ok=(200, 201)):
    """The answer as a dictionary, or an error in Box's own words."""
    if r.status_code in ok:
        return r.json()
    try:
        d = r.json(); said = " ".join(str(d.get(k)) for k in ("code", "message") if d.get(k))
    except ValueError:
        said = ""
    hint = {403: "This token cannot add files there. Check that the app may write files, and that you can upload to the folder in the browser", 404: "Box cannot find that, or this account cannot see it"}.get(r.status_code, "")
    raise IOError(f"Box answered {r.status_code} {said}. {hint}".strip())


def in_folder(box: dict, folder: str) -> dict:
    """{file name in lower case: file} for a Box folder."""
    got, start = {}, 0
    while True:
        d = must(call(box, "GET", f"{API}/folders/{folder}/items", params={"fields": "id,name,type,size,sha1", "limit": 1000, "offset": start}))
        got.update({e["name"].lower(): e for e in d["entries"] if e["type"] == "file"}); start += 1000
        if start >= d["total_count"]:
            return got


def sha1_of(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while block := f.read(1 << 24):
            h.update(block)
    return h.hexdigest()


def digest(h) -> dict:
    return {"Digest": "sha=" + base64.b64encode(h.digest()).decode()}


def send(box: dict, folder: str, path: Path, old: str | None, log) -> None:
    """Upload one file, as a new version of file `old` if that is given, and compare the fingerprint Box reports with the file on disk."""
    size = path.stat().st_size; when = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"); spot = f"{old}/" if old else ""
    if size < SMALL:
        data = path.read_bytes(); mine = hashlib.sha1(data).hexdigest(); about = {"name": path.name, "content_modified_at": when, **({} if old else {"parent": {"id": folder}})}
        r = call(box, "POST", f"{UPLOAD}/files/{spot}content", headers={"Content-MD5": mine}, files={"attributes": (None, json.dumps(about)), "file": (path.name, data, "application/octet-stream")})      # Box puts a SHA-1 in this header
        if r.status_code == 409 and in_folder(box, folder).get(path.name.lower(), {}).get("sha1") == mine:
            return                                                      # an earlier try got through although its answer was lost
    else:
        s = must(call(box, "POST", f"{UPLOAD}/files/{spot}upload_sessions", json={"file_size": size, "file_name": path.name, **({} if old else {"folder_id": folder})})); at = s["session_endpoints"]
        whole = hashlib.sha1(); parts = []; done = 0; told = time.time()
        with open(path, "rb") as f:
            while block := f.read(s["part_size"]):
                whole.update(block); span = f"bytes {done}-{done + len(block) - 1}/{size}"
                r = call(box, "PUT", at["upload_part"], data=block, headers={"Content-Type": "application/octet-stream", "Content-Range": span, **digest(hashlib.sha1(block))})
                if r.status_code == 409:                                # this part got through although its answer was lost
                    known = must(call(box, "GET", at["list_parts"], params={"limit": 1000, "offset": len(parts)}))["entries"]; part = next(p for p in known if p["offset"] == done)
                else:
                    part = must(r)["part"]
                parts.append(part); done += len(block)
                if time.time() - told > 30:
                    told = time.time(); log.info(f"    {path.name}: {done / size:.0%} of {size / 1e9:.1f} GB")
        mine = whole.hexdigest(); r = call(box, "POST", at["commit"], again=(202,), json={"parts": parts, "attributes": {"content_modified_at": when}}, headers=digest(whole))
    got = must(r)["entries"][0]
    if got["sha1"] != mine or got["size"] != size:
        raise IOError("the copy in Box does not match the file on disk")


def run(cfg: dict, argv, log, ask_token, ask) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("delivery", choices=list(cfg["box"]["deliveries"])); ap.add_argument("--folder", help="address of the Box folder, copied from the browser")
    ap.add_argument("--upload", action="store_true", help="send the files; without it nothing is sent"); ap.add_argument("--limit", type=int, help="only the first few files, each with its metadata")
    ap.add_argument("--new-version", action="store_true", help="add a new version where Box has a different file of the same name"); ap.add_argument("--open", action="store_true", help="show the files in File Explorer")
    a = ap.parse_args(argv); files, notes, problems = delivery_files(cfg, a.delivery); stat = files; GB = lambda ps: sum(stat[p].st_size for p in ps) / 1e9
    for p, s in files.items():
        log.info(f"  {p.name}  {s.st_size / 1e6:,.1f} MB  {dt.datetime.fromtimestamp(s.st_mtime):%b %d %H:%M}")
    log.info(f"{a.delivery}: {len(files)} files, {GB(files):,.1f} GB, in {', '.join(sorted({str(p.parent) for p in files})) or 'no folder'}")
    for n in notes:
        log.warning(n)
    if problems:
        raise SystemExit("Not ready to send:\n  " + "\n  ".join(problems))
    log.info("Ready to send: every file is from the last run, and every raster has its metadata")
    if a.open:
        for d in sorted({p.parent for p in files}):
            os.startfile(d)
    if not a.upload:
        log.info("Nothing was sent. Add --folder and --upload to send them"); return
    if not a.folder:
        raise SystemExit("Give the Box folder: --folder followed by the address in the browser, in quotes")
    folder = folder_id(a.folder)
    if a.limit:
        tops = [p for p in files if p.suffix.lower() != ".xml"][:a.limit]; keep = {p.name for p in tops}; files = [p for p in files if p.name in keep or p.name.removesuffix(".xml") in keep]

    ask_token = careful(ask_token); box = {"web": requests.Session(), "token": ask_token("Paste a Box developer token"), "ask_token": ask_token}
    me = must(call(box, "GET", f"{API}/users/me", params={"fields": "login,max_upload_size"})); where = must(call(box, "GET", f"{API}/folders/{folder}", params={"fields": "name"}))["name"]
    big = [p.name for p in files if stat[p].st_size > (me.get("max_upload_size") or 1e18)]
    if big:
        log.warning(f"Over this account's limit of {me['max_upload_size'] / 1e9:.0f} GB a file, so Box may refuse: {', '.join(big)}")
    there = in_folder(box, folder); todo, same, differ = [], [], []
    for p in files:
        e = there.get(p.name.lower())
        (todo if e is None else same if e["size"] == stat[p].st_size and e["sha1"] == sha1_of(p) else differ).append(p)
    if a.new_version:
        todo += differ; differ = []
    log.info(f"Box folder: {where}. Already there: {len(same)}. To send: {len(todo)}, {GB(todo):,.1f} GB. Same name, different content: {len(differ)}")
    if todo and ask(f"Send {len(todo)} files to the Box folder '{where}' as {me['login']}? y or n: ").strip().lower() not in ("y", "yes"):
        raise SystemExit("Stopped. Nothing was sent")
    failed, t0 = [], time.time()
    for i, p in enumerate(todo, 1):
        t = time.time()
        try:
            send(box, folder, p, there.get(p.name.lower(), {}).get("id"), log); s = max(time.time() - t, 0.1)
            log.info(f"[{i}/{len(todo)}] {p.name}: arrived and matches, {stat[p].st_size / 1e6:,.1f} MB at {stat[p].st_size / 1e6 / s:,.1f} MB/s")
        except (IOError, requests.RequestException) as e:
            failed.append(p.name); log.error(f"[{i}/{len(todo)}] {p.name}: {e}")
    log.info(f"Sent {len(todo) - len(failed)} of {len(todo)} in {(time.time() - t0) / 60:.1f} min")
    ends = ([f"These did not go through; rerun the same command: {', '.join(failed)}"] if failed else []) + ([f"Left alone because Box has a different file of the same name (use --new-version to add these as new versions): {', '.join(p.name for p in differ)}"] if differ else [])
    if ends:
        raise SystemExit("\n".join(ends))
    log.info(f"All {len(files)} files are in '{where}' and match the ones on disk")


if __name__ == "__main__":
    os.chdir(ROOT)
    run(load_config(), None, get_logger("box_upload"), lambda why: getpass.getpass(f"{why} (it will not show): ").strip(), input)
