"""Read-only views of the console (over clovershell) and read-only backups."""
import hashlib
import lzma
import os
import re
import struct
import time

from device import shell

MNT = "/tmp/cd_nandc"

# hakchi2 CE's list of known stock kernels (Shared.cs CorrectKernels)
STOCK_KERNELS = {
    "5cfdca351484e7025648abc3b20032ff": "NES Classic v1.0.2",
    "07bfb800beba6ef619c29990d14b5158": "NES Classic v1.0.3",
    "90eec1e2b4f00e53dc2dd53a9e7334c1": "NES Classic v1.0.7",
    "ac8144c3ea4ab32e017648ee80bdc230": "ファミコンミニ v1.0.5",
    "cf5fd8e5ad0835bbf9dbd9bdc198a369": "ファミコンミニ v1.0.8",
    "d76c2a091ebe7b4614589fc6954653a5": "SNES Classic EUR v2.0.7",
    "c2b57b550f35d64d1c6ce66f9b5180ce": "SNES Classic EUR v2.0.13",
    "0f890bc78cbd9ede43b83b015ba4c022": "SNES Classic EUR v2.0.14",
    "5296e64818bf2d1dbdc6b594f3eefd17": "SNES Classic USA v2.0.7",
    "449b711238575763c6701f5958323d48": "SNES Classic USA v2.0.13",
    "228967ab1035a347caa9c880419df487": "SNES Classic USA v2.0.14",
    "632e179db63d9bcd42281f776a030c14": "スーファミミニ v2.0.12",
    "c3378edfc1b96a5268a066d5fbe12d89": "スーファミミニ v2.0.14",
    "8a6731a5aebea36293f076fad9afa600": "ジャンプミニ v3.0.1",
}

BACKUP_ROOT = os.path.expanduser(os.environ.get("CLOVERDESK_BACKUP", "~/CloverDesk-backup"))


def mount_ro():
    shell.text(f"mkdir -p {MNT}; grep -q ' {MNT} ' /proc/mounts || mount -o ro,noload -t ext4 /dev/nandc {MNT}")
    if f" {MNT} " not in shell.text("cat /proc/mounts"):
        raise RuntimeError("保存領域をマウントできませんでした")


def boot_img_info(img):
    """Parse an Android boot image (hakchi or stock)."""
    if img[:8] != b"ANDROID!":
        return {"valid": False}
    ks, ka, rs, ra, ss, sa, ta, ps = struct.unpack("<8I", img[8:40])
    size = ps * (1 + (ks + ps - 1) // ps + (rs + ps - 1) // ps + (ss + ps - 1) // ps)
    body = img[:size]
    md5 = hashlib.md5(body).hexdigest()
    info = {"valid": True, "size": size, "md5": md5,
            "cmdline": img[64:576].split(b"\0")[0].decode(errors="replace").strip(),
            "stock": STOCK_KERNELS.get(md5)}
    k = img[ps:ps + ks]
    i = k.find(b"\xfd7zXZ\x00\x00")
    if i >= 0:
        try:
            raw = lzma.LZMADecompressor().decompress(k[i:], 12 * 1024 * 1024)
            j = raw.find(b"Linux version ")
            if j >= 0:
                info["linux"] = raw[j + 14:raw.find(b" ", j + 14)].decode(errors="replace")
        except lzma.LZMAError:
            pass
    ro = ps * (1 + (ks + ps - 1) // ps)
    rd = img[ro:ro + rs]
    if rd[:6] == b"\xfd7zXZ\x00":
        try:
            cp = lzma.decompress(rd)
            info["hakchi"] = cp.count(b"hakchi/") > 0
            m = re.search(rb'hakchiVersion="([^"]+)"', cp)
            if m:
                info["hakchi_version"] = m.group(1).decode()
        except lzma.LZMAError:
            pass
    elif rd[:4] == b"\x89LZO":
        info["hakchi"] = False  # stock kernels ship an LZO ramdisk
    return info


def read_kernel():
    rc, img, _ = shell.exec("sunxi-flash read_boot2 30 2>/dev/null", idle_timeout=60)
    return img


_info_cache = {}


def info(refresh=False):
    if _info_cache and not refresh:
        return _info_cache
    mount_ro()
    sh = shell.text(f"""
C={MNT}; R=$C/hakchi/rootfs
echo "fw=$(cat /newroot/etc/clover/VERSION 2>/dev/null)"
echo "region=$(cat /newroot/etc/clover/REGION 2>/dev/null)"
echo "board=$(cat /newroot/etc/clover/boardtype 2>/dev/null)"
df -k $C | tail -1 | awk '{{print "df="$2","$3","$4}}'
echo "cores=$(ls $R/etc/libretro/core 2>/dev/null | sed 's/_libretro.so//' | tr '\\n' ' ')"
echo "hmods=$(ls $C/hakchi/hmod 2>/dev/null | sed 's/^uninstall-//' | tr '\\n' ' ')"
echo "ra=$(strings $R/bin/retroarch 2>/dev/null | grep -m1 -E '^1\\.[0-9]+\\.[0-9]+$')"
echo "saves=$(ls -d $C/clover/profiles/0/CLV-* 2>/dev/null | wc -l)"
echo "savekb=$(du -sk $C/clover/profiles/0 2>/dev/null | cut -f1)"
echo "usbhost=$(grep -h cfg_usb_host $R/etc/preinit.d/p0000_config 2>/dev/null | cut -d= -f2 | tr -d \\')"
""")
    kv = dict(l.split("=", 1) for l in sh.splitlines() if "=" in l)
    total, used, free = (int(x) for x in kv.get("df", "0,0,0").split(","))
    kimg = read_kernel()
    k = boot_img_info(kimg)
    rc, b68, _ = shell.exec("sunxi-flash read_boot2 68 2>/dev/null | head -c 8")
    _info_cache.clear()
    _info_cache.update({
        "firmware": kv.get("fw"), "region": kv.get("region"), "board": kv.get("board"),
        "storage": {"total_kb": total, "used_kb": used, "free_kb": free},
        "cores": kv.get("cores", "").split(), "hmods": kv.get("hmods", "").split(),
        "retroarch": kv.get("ra") or None,
        "saves": int(kv.get("saves") or 0), "save_kb": int(kv.get("savekb") or 0),
        "usb_host": kv.get("usbhost") or None,
        "kernel": {k2: v for k2, v in k.items() if k2 != "valid"},
        "kernel_backup_on_console": b68 == b"ANDROID!",
        "time": time.time(),
    })
    return _info_cache


def internal_games():
    mount_ro()
    out = shell.text(f"""
cd {MNT}/hakchi/games 2>/dev/null || exit 0
for f in */*/CLV-*/*.desktop */CLV-*/*.desktop; do
  [ -f "$f" ] || continue
  n=$(grep -m1 '^Name=' "$f" | cut -d= -f2-); e=$(grep -m1 '^Exec=' "$f" | cut -d= -f2- | cut -d' ' -f1)
  echo "$f|$n|$e"
done""", idle_timeout=60)
    games = []
    for line in out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            path, name, ex = parts
            games.append({"path": path, "code": path.split("/")[-2], "name": name, "exec": ex})
    return games


def backup_dir():
    d = os.path.join(BACKUP_ROOT, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(d, exist_ok=True)
    return d


def backup_kernel(dest):
    img = read_kernel()
    k = boot_img_info(img)
    p = os.path.join(dest, "kernel_current.img")
    with open(p, "wb") as f:
        f.write(img[:k.get("size", len(img))])
    return p, k


def backup_saves(dest, job):
    mount_ro()
    p = os.path.join(dest, "saves.tar")
    with open(p, "wb") as f:
        counter = _Counter(f, job)
        rc, _, err = shell.exec(f"tar -C {MNT}/clover -cf - profiles", out=counter, idle_timeout=60)
    if rc != 0:
        raise RuntimeError(err.decode(errors="replace"))
    return p


def backup_nandc(dest, job):
    shell.text(f"umount {MNT} 2>/dev/null; true")
    _info_cache.clear()
    total = int(shell.text("cat /sys/class/block/nandc/size").strip() or 0) * 512
    job["total"] = total
    p = os.path.join(dest, "nandc.img")
    with open(p, "wb") as f:
        rc, _, err = shell.exec("dd if=/dev/nandc bs=128k 2>/dev/null", out=_Counter(f, job), idle_timeout=60)
    if rc != 0 or (total and os.path.getsize(p) != total):
        raise RuntimeError(f"ダンプが途中で終わりました ({os.path.getsize(p)}/{total})")
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    job["message"] = "本体側のチェックサムと照合中"
    remote = shell.text("md5sum /dev/nandc", idle_timeout=120).split()[0]
    if remote != h.hexdigest():
        raise RuntimeError(f"チェックサムが一致しません（本体 {remote} / Mac {h.hexdigest()}）")
    with open(p + ".md5", "w") as f:
        f.write(f"{h.hexdigest()}  nandc.img\n")
    return p


class _Counter:
    def __init__(self, f, job):
        self.f, self.job = f, job
        job.setdefault("done", 0)

    def write(self, b):
        self.f.write(b)
        self.job["done"] += len(b)
