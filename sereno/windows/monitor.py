"""PC stats for the panel: CPU, RAM, disk, network, GPU (performance counters) and temperatures
(LibreHardwareMonitor)."""
import ctypes
import json
import os
import re
import shutil
import socket
import threading
import time
from ctypes import wintypes

from sereno import app, rutas
from sereno.windows import audio, multimedia, procesos, win32


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def cpu_times():
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    win32.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return procesos.filetime_to_int(idle), procesos.filetime_to_int(kernel) + procesos.filetime_to_int(user)


class MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_ulonglong), ("InterfaceIndex", wintypes.ULONG),
        ("InterfaceGuid", ctypes.c_byte * 16), ("Alias", wintypes.WCHAR * 257), ("Description", wintypes.WCHAR * 257),
        ("PhysicalAddressLength", wintypes.ULONG), ("PhysicalAddress", ctypes.c_byte * 32),
        ("PermanentPhysicalAddress", ctypes.c_byte * 32), ("MtuToDirectionType", wintypes.ULONG * 7),
        ("Flags", ctypes.c_ubyte), ("OperStatusToMediaConnectState", wintypes.ULONG * 3),
        ("NetworkGuid", ctypes.c_byte * 16), ("ConnectionType", wintypes.ULONG), ("LinkSpeeds", ctypes.c_ulonglong * 2),
        ("InOctets", ctypes.c_ulonglong), ("InDetail", ctypes.c_ulonglong * 8),
        ("OutOctets", ctypes.c_ulonglong), ("OutDetail", ctypes.c_ulonglong * 8),
    ]


def net_bytes():
    """(received, sent) since the PC started, by the real network cards only: Windows lists each card again for every
    filter on top of it, with the same bytes, and "netstat -e" added them all up (4 times the real traffic)."""
    table = ctypes.c_void_p()
    if win32.iphlpapi.GetIfTable2(ctypes.byref(table)):
        return None
    try:
        count = wintypes.ULONG.from_address(table.value).value
        rows = (MIB_IF_ROW2 * count).from_address(table.value + 8)
        cards = [(row.InOctets, row.OutOctets) for row in rows if row.Flags & 1]  # HardwareInterface
    finally:
        win32.iphlpapi.FreeMibTable(table)
    return sum(received for received, _ in cards), sum(sent for _, sent in cards)


class PDH_FMT(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("pad", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class PDH_ITEM(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", PDH_FMT)]


def vram_total():
    import winreg
    best = 0
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}")
    except OSError:
        return 0
    for i in range(16):
        try:
            sub = winreg.OpenKey(key, "%04d" % i)
            value, _ = winreg.QueryValueEx(sub, "HardwareInformation.qwMemorySize")
            best = max(best, value if isinstance(value, int) else int.from_bytes(value, "little"))
        except OSError:
            continue
    return best


class GpuMonitor:
    """GPU load and VRAM from Windows performance counters (the same source as Task Manager), no drivers' tools needed."""

    def __init__(self):
        self.pdh = ctypes.windll.pdh
        self.query, self.engine, self.memory = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        self.ok = (self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) == 0 and
                   self.pdh.PdhAddEnglishCounterW(self.query, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(self.engine)) == 0 and
                   self.pdh.PdhAddEnglishCounterW(self.query, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(self.memory)) == 0)
        self.total = vram_total()
        if self.ok:
            self.pdh.PdhCollectQueryData(self.query)

    def _values(self, counter):
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        self.pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return []
        # The instance list can grow between the size probe and the read (PDH_MORE_DATA): retry with the new size.
        for _ in range(3):
            buf = (ctypes.c_byte * size.value)()
            status = self.pdh.PdhGetFormattedCounterArrayW(counter, 0x200, ctypes.byref(size), ctypes.byref(count), buf)
            if status & 0xFFFFFFFF != 0x800007D2:  # PDH_MORE_DATA
                break
        if status != 0:
            return None
        items = ctypes.cast(buf, ctypes.POINTER(PDH_ITEM))
        # Skip items whose own status is not valid (a new instance with no previous sample).
        return [(items[i].szName, items[i].FmtValue.doubleValue) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]

    def sample(self):
        if not self.ok or self.pdh.PdhCollectQueryData(self.query) != 0:
            return None
        # Task Manager shows the busiest engine type (3D, Copy, Video...) summed over all processes.
        engines, memory = self._values(self.engine), self._values(self.memory)
        if engines is None or memory is None:
            return None  # unknown, not "0 %": status_reply said "Todo tranquilo" on a failed read
        sums = {}
        for name, value in engines:
            m = re.search(r"luid_(\w+?)_phys_\d+_eng_\d+_engtype_(\w+)", name)
            if m:
                key = (m.group(1), m.group(2))
                sums[key] = sums.get(key, 0.0) + value
        vram = max([v for _, v in memory] or [0])
        return {"gpu": round(min(100.0, max(sums.values() or [0.0])), 1), "vram_used": int(vram), "vram_total": self.total}


def _sensor_value(text):
    m = re.search(r"-?\d+(?:[.,]\d+)?", text or "")
    return float(m.group(0).replace(",", ".")) if m else None


def lhm_temps():
    """CPU/GPU temperature from LibreHardwareMonitor's web server, only if the user has it running."""
    import urllib.request
    with urllib.request.urlopen("http://127.0.0.1:8085/data.json", timeout=0.5) as r:
        tree = json.loads(r.read().decode("utf-8", "replace"))
    found = {"cpu": [], "gpu": []}

    def walk(node, hw):
        text = node.get("Text", "")
        img = (node.get("ImageURL") or "").lower()
        if re.search(r"cpu\.png|ryzen|intel core|core\(tm\)|xeon", img + " " + text.lower()):
            hw = "cpu"
        elif re.search(r"ati\.png|nvidia\.png|amd\.png|radeon|geforce|rtx|gtx|arc a", img + " " + text.lower()):
            hw = "gpu"
        value = node.get("Value", "")
        if hw and (node.get("Type") == "Temperature" or "°C" in value) and not node.get("Children"):
            v = _sensor_value(value)
            if v is not None and 0 < v < 130:
                found[hw].append((text.lower(), v))
        for child in node.get("Children", []):
            walk(child, hw)
    walk(tree, None)

    def pick(items, prefer):
        for p in prefer:
            for name, v in items:
                if p in name:
                    return round(v)
        return round(max(v for _, v in items)) if items else None
    return {"cpu_temp": pick(found["cpu"], ["tctl/tdie", "tdie", "package", "tctl", "core max", "core average"]),
            "gpu_temp": pick(found["gpu"], ["gpu core", "edge", "gpu hot spot"])}


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.cpu = 0.0
        self.down = 0.0
        self.up = 0.0
        self.audio = {"volume": None, "muted": None, "mic_muted": None}
        self.playing = None
        self.gpu = None
        self.temps = {"cpu_temp": None, "gpu_temp": None}
        self.gpu_monitor = GpuMonitor()
        threading.Thread(target=self._loop, daemon=True).start()

    def _slow_sensors(self, tick):
        if tick % 2 == 0:
            try:
                gpu = self.gpu_monitor.sample()
            except Exception:
                gpu = None
            with self.lock:
                self.gpu = gpu
        # LibreHardwareMonitor is optional: probe it rarely while it is not running.
        if tick % (3 if self.temps.get("cpu_temp") is not None or self.temps.get("gpu_temp") is not None else 30) == 0:
            try:
                temps = lhm_temps()
            except Exception:
                temps = {"cpu_temp": None, "gpu_temp": None}
            with self.lock:
                self.temps = temps

    def refresh_audio(self):
        try:
            estado = audio.audio_state()
        except Exception:
            return
        with self.lock:
            self.audio = estado

    def _loop(self):
        prev_cpu = cpu_times()
        prev_net = net_bytes()
        prev_t = time.time()
        tick = 0
        while True:
            time.sleep(1)
            tick += 1
            self._slow_sensors(tick)
            now_cpu = cpu_times()
            now_net = net_bytes()
            now_t = time.time()
            total = now_cpu[1] - prev_cpu[1]
            cpu = 100.0 * (1 - (now_cpu[0] - prev_cpu[0]) / total) if total > 0 else 0.0
            down = up = 0.0
            if prev_net and now_net:
                dt = max(now_t - prev_t, 0.001)
                down = max(now_net[0] - prev_net[0], 0) / dt
                up = max(now_net[1] - prev_net[1], 0) / dt
            try:
                playing = multimedia.playing_info()
            except Exception:
                playing = None
            self.refresh_audio()
            with self.lock:
                self.cpu, self.down, self.up = max(0.0, min(100.0, cpu)), down, up
                self.playing = playing
            prev_cpu, prev_net, prev_t = now_cpu, now_net, now_t

    def snapshot(self):
        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        win32.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
        disk = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        with self.lock:
            data = {
                "cpu": round(self.cpu, 1), "net_down": round(self.down), "net_up": round(self.up),
                "playing": self.playing,
            }
            data.update(self.audio)
            data.update(self.gpu or {"gpu": None, "vram_used": None, "vram_total": None})
            data.update(self.temps)
        data.update(app.REMINDERS.snapshot())
        data.update(app.VOICE.snapshot())
        try:
            data["ui"] = int(os.path.getmtime(os.path.join(rutas.WEB, "index.html")))
        except OSError:
            pass
        data.update({
            "host": socket.gethostname(),
            "time": int(time.time() * 1000),
            "ram_used": mem.ullTotalPhys - mem.ullAvailPhys,
            "ram_total": mem.ullTotalPhys,
            "disk_used": disk.used,
            "disk_total": disk.total,
            "uptime": win32.kernel32.GetTickCount64() // 1000,
        })
        return data

def status_reply(s):
    """How the PC is doing, said aloud, from a Stats.snapshot()."""
    parts = ["Procesador al %d%%" % round(s["cpu"])]
    if s.get("ram_total") and s.get("ram_used") is not None:
        parts.append("memoria al %d%%" % round(s["ram_used"] * 100 / s["ram_total"]))
    if s.get("gpu") is not None:
        parts.append("gráfica al %d%%" % round(s["gpu"]))
    temps = [("procesador", s.get("cpu_temp")), ("gráfica", s.get("gpu_temp"))]
    temp_txt = ", ".join("%s a %d grados" % (k, v) for k, v in temps if v is not None)
    reply = ", ".join(parts) + "."
    if temp_txt:
        reply += " Temperaturas: " + temp_txt + "."
    if s["cpu"] < 50 and (s.get("gpu") or 0) < 70:
        reply += " Todo tranquilo."
    return reply
