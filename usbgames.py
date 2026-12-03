"""Games on the hakchi USB stick (mounted on the Mac): list, add, edit, remove."""
import glob
import os
import random
import re
import shutil
import string
import subprocess
import tempfile
import time

from console import BACKUP_ROOT

# system id -> (code prefix, Exec template, extensions)
SYSTEMS = {
    "FC": ("CLV-H-", "/bin/clover-kachikachi-wr {rom} --guest-overscan-dimensions 0,0,9,3 "
                     "--initial-fadein-durations 10,2 --volume 75 --enable-armet", (".nes",)),
    "SFC": ("CLV-U-", "/bin/snes {rom}", (".sfc", ".smc")),
    "GB": ("CLV-B-", "/bin/gb {rom}", (".gb", ".gbc")),
    "GBA": ("CLV-A-", "/bin/gba {rom}", (".gba",)),
}
EXEC_SYSTEM = {"/bin/clover-kachikachi-wr": "FC", "/bin/snes": "SFC", "/bin/gb": "GB", "/bin/gba": "GBA"}
GAME_PATH = "/usr/share/games/nes/kachikachi"
REMOVED_DIR = os.environ.get("CLOVERDESK_REMOVED_DIR") or os.path.join(BACKUP_ROOT, "removed_from_usb")


def find_sticks():
    out = []
    vols = glob.glob("/Volumes/*")
    if os.environ.get("CLOVERDESK_TEST_VOLUME"):
        vols.append(os.environ["CLOVERDESK_TEST_VOLUME"])
    for vol in vols:
        for region in glob.glob(os.path.join(vol, "hakchi", "games", "*")):
            if os.path.isdir(region):
                out.append({"volume": vol, "name": os.path.basename(vol), "games_dir": region,
                            "region": os.path.basename(region), "writable": os.access(region, os.W_OK)})
    return out


def _stick(games_dir):
    for s in find_sticks():
        if s["games_dir"] == games_dir:
            return s
    raise ValueError("USBメモリが見つかりません")


def read_desktop(path):
    d = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "=" in line and not line.startswith("["):
                k, v = line.rstrip("\n").split("=", 1)
                d.setdefault(k, v)
    return d


def write_desktop(path, d):
    keys1 = ["Type", "Exec", "Path", "Name", "Icon"]
    keys2 = ["Code", "TestID", "ID", "Players", "Simultaneous", "ReleaseDate", "SaveCount",
             "SortRawTitle", "SortRawPublisher", "Copyright"]
    lines = ["[Desktop Entry]"] + [f"{k}={d[k]}" for k in keys1 if k in d]
    lines += ["", "[X-CLOVER Game]"] + [f"{k}={d[k]}" for k in keys2 if k in d]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def listing(games_dir):
    s = _stick(games_dir)
    folders, games = {}, []
    for dsk in sorted(glob.glob(os.path.join(s["games_dir"], "*", "CLV-*", "CLV-*.desktop"))):
        gdir = os.path.dirname(dsk)
        folder = os.path.basename(os.path.dirname(gdir))
        d = read_desktop(dsk)
        ex = d.get("Exec", "").split(" ")[0]
        if ex == "/bin/chmenu":
            target = d.get("Exec").split()[1]
            if target != "000":
                folders[target] = d.get("Name")
            continue
        files = [f for f in os.listdir(gdir) if not f.endswith((".desktop", ".png")) and
                 f not in ("autoplay", "pixelart", "superplay")]
        rom = next((f for f in files if os.path.isfile(os.path.join(gdir, f))), None)
        games.append({
            "code": os.path.basename(gdir), "folder": folder, "name": d.get("Name", ""),
            "system": EXEC_SYSTEM.get(ex, "?"), "exec": ex, "rom": rom,
            "rom_size": os.path.getsize(os.path.join(gdir, rom)) if rom else 0,
            "players": d.get("Players", "1"), "simultaneous": d.get("Simultaneous", "0"),
            "release": d.get("ReleaseDate", ""), "publisher": d.get("SortRawPublisher", ""),
            "builtin": os.path.basename(gdir).startswith("CLV-P-"),
            "image": os.path.exists(os.path.join(gdir, os.path.basename(gdir) + ".png")),
        })
    for f in sorted(os.listdir(s["games_dir"])):
        if f not in folders and os.path.isdir(os.path.join(s["games_dir"], f)):
            folders[f] = "トップ" if f == "000" else f
    du = shutil.disk_usage(s["volume"])
    return {"stick": s, "folders": folders, "games": games,
            "disk": {"total": du.total, "free": du.free}}


def _game_dir(games_dir, code):
    if not re.fullmatch(r"CLV-[A-Z]-[A-Z0-9]{5}", code):
        raise ValueError("不正なコード")
    hits = glob.glob(os.path.join(_stick(games_dir)["games_dir"], "*", code))
    if len(hits) != 1:
        raise ValueError("ゲームが見つかりません")
    return hits[0]


def _new_code(games_dir, prefix):
    existing = {os.path.basename(p) for p in glob.glob(os.path.join(games_dir, "*", "CLV-*"))}
    while True:
        c = prefix + "".join(random.choice(string.ascii_uppercase) for _ in range(5))
        if c not in existing:
            return c


def system_for(filename):
    low = filename.lower()
    base = low[:-3] if low.endswith(".7z") else low
    for sid, (_, _, exts) in SYSTEMS.items():
        if base.endswith(exts):
            return sid
    return None


def default_folder(games_dir, sid):
    """The folder where games of this system already live (most common), else 000."""
    counts = {}
    for g in listing(games_dir)["games"]:
        if g["system"] == sid and not g["builtin"]:
            counts[g["folder"]] = counts.get(g["folder"], 0) + 1
    return max(counts, key=counts.get) if counts else "000"


def _safe_rom_name(filename):
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(filename)).strip("_")
    return name or "game.bin"


def _make_images(gdir, code, image_path):
    big, small = os.path.join(gdir, code + ".png"), os.path.join(gdir, code + "_small.png")
    if image_path:
        subprocess.run(["sips", "-s", "format", "png", "-Z", "204", image_path, "--out", big],
                       check=True, capture_output=True)
        subprocess.run(["sips", "-s", "format", "png", "-Z", "40", image_path, "--out", small],
                       check=True, capture_output=True)
    else:
        here = os.path.dirname(os.path.abspath(__file__))
        shutil.copy(os.path.join(here, "static", "noimage.png"), big)
        shutil.copy(os.path.join(here, "static", "noimage_small.png"), small)


def add_game(games_dir, filename, data, name=None, folder=None, players="1", release="1900-01-01",
             publisher="UNKNOWN", image=None):
    s = _stick(games_dir)
    if not s["writable"]:
        raise ValueError("USBメモリが読み取り専用でマウントされています")
    sid = system_for(filename)
    if not sid:
        raise ValueError("対応していない拡張子です（.nes .sfc .smc .gb .gbc .gba と .7z 圧縮）")
    prefix, tmpl, _ = SYSTEMS[sid]
    folder = folder or default_folder(games_dir, sid)
    if not re.fullmatch(r"\d{3}", folder) or not os.path.isdir(os.path.join(games_dir, folder)):
        raise ValueError("フォルダが見つかりません")
    code = _new_code(games_dir, prefix)
    gdir = os.path.join(games_dir, folder, code)
    os.makedirs(gdir)
    try:
        rom = _safe_rom_name(filename)
        with open(os.path.join(gdir, rom), "wb") as f:
            f.write(data)
        title = name or re.sub(r"\.(7z)$", "", os.path.splitext(os.path.basename(filename))[0], flags=re.I)
        title = re.sub(r"\.(nes|sfc|smc|gbc?|gba)$", "", title, flags=re.I).replace("_", " ").strip()
        write_desktop(os.path.join(gdir, code + ".desktop"), {
            "Type": "Application", "Exec": tmpl.format(rom=f"{GAME_PATH}/{code}/{rom}"),
            "Path": f"/var/lib/clover/profiles/0/{code}", "Name": title,
            "Icon": f"{GAME_PATH}/{code}/{code}.png", "Code": code, "TestID": "777", "ID": "0",
            "Players": str(players), "Simultaneous": "1" if str(players) == "2" else "0",
            "ReleaseDate": release, "SaveCount": "0", "SortRawTitle": title.lower(),
            "SortRawPublisher": publisher.upper(), "Copyright": "hakchi2 ©2017 Alexey 'Cluster' Avdyukhin",
        })
        _make_images(gdir, code, image)
    except Exception:
        shutil.rmtree(gdir, ignore_errors=True)
        raise
    return code


def edit_game(games_dir, code, fields):
    gdir = _game_dir(games_dir, code)
    p = os.path.join(gdir, code + ".desktop")
    d = read_desktop(p)
    if "name" in fields:
        d["Name"] = fields["name"].strip() or d["Name"]
        d["SortRawTitle"] = d["Name"].lower()
    if "players" in fields:
        d["Players"] = str(int(fields["players"]))
        d["Simultaneous"] = "1" if d["Players"] == "2" else "0"
    if "release" in fields and re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["release"]):
        d["ReleaseDate"] = fields["release"]
    if "publisher" in fields:
        d["SortRawPublisher"] = fields["publisher"].strip().upper() or "UNKNOWN"
    write_desktop(p, d)


def set_image(games_dir, code, image_path):
    _make_images(_game_dir(games_dir, code), code, image_path)


def move_game(games_dir, code, folder):
    gdir = _game_dir(games_dir, code)
    if not re.fullmatch(r"\d{3}", folder) or not os.path.isdir(os.path.join(games_dir, folder)):
        raise ValueError("フォルダが見つかりません")
    shutil.move(gdir, os.path.join(games_dir, folder, code))


def remove_game(games_dir, code):
    """Copy the game to the Mac first, then delete it from the stick."""
    gdir = _game_dir(games_dir, code)
    if code.startswith(("CLV-P-", "CLV-S-")):
        raise ValueError("内蔵ゲームとフォルダは削除できません")
    dest = os.path.join(REMOVED_DIR, time.strftime("%Y%m%d-%H%M%S") + "_" + code)
    os.makedirs(REMOVED_DIR, exist_ok=True)
    shutil.copytree(gdir, dest)
    shutil.rmtree(gdir)
    return dest


def image_path(games_dir, code):
    return os.path.join(_game_dir(games_dir, code), code + ".png")
