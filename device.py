"""Famicom/NES Classic Mini connection: FEL detection, RAM boot (memboot), clovershell exec.

Nothing here writes the console's NAND. Memboot only loads hakchi into RAM.
"""
import os
import struct
import subprocess
import threading
import time

import usb.core
import libusb_package

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
VID, PID = 0x1F3A, 0xEFE8

# clovershell commands
CMD_SHELL_KILL_ALL = 8
CMD_EXEC_NEW_REQ = 9
CMD_EXEC_NEW_RESP = 10
CMD_EXEC_STDIN = 12
CMD_EXEC_STDOUT = 13
CMD_EXEC_STDERR = 14
CMD_EXEC_RESULT = 15
CMD_EXEC_KILL_ALL = 17


class DeviceError(Exception):
    pass


def _backend():
    return libusb_package.get_libusb1_backend()


def _find():
    return usb.core.find(idVendor=VID, idProduct=PID, backend=_backend())


def probe():
    """Return 'none', 'fel' or 'shell' (clovershell running from RAM)."""
    d = _find()
    if d is None:
        return "none"
    try:
        eps = [e.bEndpointAddress for e in d.get_active_configuration()[(0, 0)]]
    except usb.core.USBError:
        try:
            cfg = next(iter(d))
            eps = [e.bEndpointAddress for e in cfg[(0, 0)]]
        except Exception:
            return "fel"
    # FEL: 0x01 OUT / 0x82 IN.  clovershell: 0x01 OUT / 0x81 IN.
    return "shell" if 0x81 in eps else "fel"


def _fel(*args, timeout=120):
    env = dict(os.environ, DYLD_LIBRARY_PATH=BIN)
    r = subprocess.run([os.path.join(BIN, "sunxi-fel"), *args], env=env,
                       capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise DeviceError(f"sunxi-fel {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout.decode(errors="replace")


def fel_info():
    return _fel("ver").strip()


def memboot(progress=None):
    """Load hakchi (clovershell mode) into RAM and start it. NAND is untouched."""
    say = progress or (lambda s: None)
    if probe() != "fel":
        raise DeviceError("FELモードの本体が見つかりません")
    say("DRAMを初期化中")
    _fel("write", "0x2000", os.path.join(BIN, "fes1.bin"))
    _fel("exe", "0x2000")
    time.sleep(2)
    say("カーネルをRAMに転送中（約25秒）")
    _fel("write", "0x47400000", os.path.join(BIN, "kernel.img"))
    _fel("write", "0x47000000", os.path.join(BIN, "uboot.bin"))
    say("起動中")
    _fel("exe", "0x47000000")
    for _ in range(60):
        time.sleep(1)
        if probe() == "shell":
            say("接続しました")
            return True
    raise DeviceError("RAM起動後に本体が見えません")


def _pkt(cmd, arg=0, data=b""):
    return bytes([cmd, arg]) + struct.pack("<H", len(data)) + data


class Shell:
    """One clovershell connection; exec() is serialized."""

    def __init__(self):
        self.lock = threading.Lock()
        self.dev = None
        self.buf = b""

    def _open(self):
        d = _find()
        if d is None or probe() != "shell":
            raise DeviceError("本体がRAM起動されていません")
        try:
            d.set_configuration()
        except usb.core.USBError:
            pass
        self.dev = d
        self.buf = b""
        d.write(0x01, _pkt(CMD_SHELL_KILL_ALL), 1000)
        d.write(0x01, _pkt(CMD_EXEC_KILL_ALL), 1000)
        while True:
            try:
                d.read(0x81, 65536, 200)
            except usb.core.USBTimeoutError:
                break

    def close(self):
        if self.dev is not None:
            try:
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass
        self.dev = None

    def _packets(self, timeout_ms):
        try:
            self.buf += bytes(self.dev.read(0x81, 65536, timeout_ms))
        except usb.core.USBTimeoutError:
            return
        while len(self.buf) >= 4:
            ln = struct.unpack("<H", self.buf[2:4])[0]
            if len(self.buf) < 4 + ln:
                break
            c, a, data = self.buf[0], self.buf[1], self.buf[4:4 + ln]
            self.buf = self.buf[4 + ln:]
            yield c, a, data

    def exec(self, command, out=None, idle_timeout=30):
        """Run a shell command. Returns (rc, stdout bytes or None if streamed to out, stderr)."""
        with self.lock:
            if self.dev is None:
                self._open()
            try:
                return self._exec(command, out, idle_timeout)
            except usb.core.USBError as e:
                self.close()
                raise DeviceError(f"USB通信エラー: {e}")

    def _exec(self, command, out, idle_timeout):
        self.dev.write(0x01, _pkt(CMD_EXEC_NEW_REQ, 0, command.encode()), 2000)
        cid, rc, err = None, None, b""
        chunks = [] if out is None else None
        last = time.time()
        while rc is None:
            if time.time() - last > idle_timeout:
                raise DeviceError(f"応答がありません: {command[:60]}")
            for c, a, data in self._packets(500):
                last = time.time()
                if c == CMD_EXEC_NEW_RESP and cid is None and data.decode(errors="replace") == command:
                    cid = a
                    self.dev.write(0x01, _pkt(CMD_EXEC_STDIN, cid), 2000)  # stdin EOF
                elif a != cid:
                    continue
                elif c == CMD_EXEC_STDOUT:
                    if out is None:
                        chunks.append(data)
                    else:
                        out.write(data)
                elif c == CMD_EXEC_STDERR:
                    err += data
                elif c == CMD_EXEC_RESULT:
                    rc = data[0]
        return rc, (b"".join(chunks) if chunks is not None else None), err

    def text(self, command, idle_timeout=30):
        rc, so, _ = self.exec(command, idle_timeout=idle_timeout)
        return so.decode("utf-8", errors="replace")


shell = Shell()
