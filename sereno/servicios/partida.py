"""Game mode: knows which game is running, keeps the session's numbers and words a summary when it ends.

Detection is by process path (game libraries) so borderless games count too; it costs ~2 ms, cheap enough to poll."""
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes

from sereno import rutas


GAME_DIRS = (r"\steamapps\common", r"\epic games", r"\riot games", r"\xboxgames", r"\ea games")
NOT_GAMES = (r"\launcher", r"\epic online services", r"\riot client","crashhandler", "crashreport", "easyanticheat", r"\redist",
             r"\wallpaper_engine", r"\steamworks shared", r"\steamvr")
# Games installed outside any library folder, by executable name (Rocket League lives in J:\rocketleague).
GAME_EXES = {"rocketleague.exe": "Rocket League"}
GRACE = 6  # polls without the game before the session counts as over: a relaunch or loading screen is not an end
MIN_SUMMARY = 10 * 60
STALE = 5 * 60  # a saved session not seen for this long ended while the panel was closed
kernel32 = ctypes.windll.kernel32


def _game_name(path):
    low = path.lower()
    exe = GAME_EXES.get(low.rsplit("\\", 1)[-1])
    if exe:
        return exe
    for d in GAME_DIRS:
        i = low.find(d + "\\")
        if i >= 0 and not any(x in low for x in NOT_GAMES):
            return path[i + len(d) + 1:].split("\\")[0]
    return None


def running_game():
    """Name of the running game, '' for an unknown fullscreen Direct3D app, None when nothing is being played."""
    pids = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if ctypes.windll.psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        buf = ctypes.create_unicode_buffer(520)
        for pid in pids[:needed.value // ctypes.sizeof(wintypes.DWORD)]:
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                continue
            try:
                size = wintypes.DWORD(520)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    name = _game_name(buf.value)
                    if name:
                        return name
            finally:
                kernel32.CloseHandle(handle)
    state = ctypes.c_int()
    if not ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) and state.value == 3:
        return ""
    return None


class GameMode:
    """On as soon as a game shows up, off only after `grace` polls without it: fullscreen detection drops on every
    alt-tab, and each false end reloaded the local model into the VRAM the game was using."""

    def __init__(self, grace=GRACE):
        self.grace, self.on, self.missing = grace, False, 0

    def update(self, playing):
        """'start', 'end' or None."""
        if playing:
            self.missing = 0
            if not self.on:
                self.on = True
                return "start"
            return None
        if self.on:
            self.missing += 1
            if self.missing >= self.grace:
                self.on = False
                return "end"
        return None


def spoken_duration(secs):
    mins = int(secs // 60)
    if not mins:
        return "menos de un minuto"
    h, m = divmod(mins, 60)
    if h and m:
        return "%d hora%s y %d minuto%s" % (h, "" if h == 1 else "s", m, "" if m == 1 else "s")
    if h:
        return "%d hora%s" % (h, "" if h == 1 else "s")
    return "%d minuto%s" % (m, "" if m == 1 else "s")


class Sessions:
    def __init__(self, path):
        self.path, self.lock = path, threading.RLock()
        self.current, self.missing = None, 0
        self.open_path = path + ".actual"  # the session in progress, so a restart of the panel does not lose it
        try:
            with open(self.open_path, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and isinstance(saved.get("game"), str) and all(
                    isinstance(saved.get(k), (int, float))
                    for k in ("start", "seen", "clips", "gpu_max", "temp_max", "vram_max")):
                self.current = saved
        except (OSError, ValueError):
            pass
        self.restored = self.current is not None

    def _history(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def update(self, name, stats, now=None):
        """Feed one poll. Returns ("start", name), ("end", summary or None) or None."""
        now = now or time.time()
        with self.lock:
            ended = None
            if self.restored:
                self.restored = False
                if now - self.current["seen"] > STALE:
                    ended = self._close(self.current["seen"])
            cur = self.current
            if name:
                self.missing = 0
                if cur and cur["game"] != name:
                    cur["seen"] = now
                    ended = self._close(now)
                    self._open(name, now, stats)
                    return "end", ended
                if not cur:
                    self._open(name, now, stats)
                    return ("end", ended) if ended else ("start", name)
                cur["seen"] = now
                cur["gpu_max"] = max(cur["gpu_max"], stats.get("gpu") or 0)
                cur["temp_max"] = max(cur["temp_max"], stats.get("gpu_temp") or 0)
                cur["vram_max"] = max(cur["vram_max"], stats.get("vram_used") or 0)
                rutas.write_json(self.open_path, cur)
                return None
            if cur:
                self.missing += 1
                if self.missing >= GRACE:
                    return "end", self._close(now)
            return ("end", ended) if ended else None

    def _open(self, name, now, stats):
        self.current = {"game": name, "start": now, "seen": now, "clips": 0, "gpu_max": stats.get("gpu") or 0,
                        "temp_max": stats.get("gpu_temp") or 0, "vram_max": stats.get("vram_used") or 0}
        rutas.write_json(self.open_path, self.current)

    def _close(self, now):
        cur, self.current, self.missing = self.current, None, 0
        cur["end"] = cur.pop("seen")
        cur["secs"] = round(cur["end"] - cur["start"])
        history = self._history()
        history.append(cur)
        rutas.write_json(self.path, history[-500:])
        if os.path.exists(self.open_path):
            os.remove(self.open_path)
        return self.summary(cur) if cur["secs"] >= MIN_SUMMARY else None

    def clip(self):
        with self.lock:
            if self.current:
                self.current["clips"] += 1
                rutas.write_json(self.open_path, self.current)

    def played_today(self, now=None):
        now = now or time.time()
        try:
            midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        except (OverflowError, ValueError, OSError):  # a clock set outside what Windows can convert
            return 0
        with self.lock:
            total = sum(max(0, s["end"] - max(s["start"], midnight)) for s in self._history() if s["end"] > midnight)
            if self.current:
                until = self.current["seen"] if self.restored else now
                total += max(0, until - max(self.current["start"], midnight))
        return total

    def summary(self, s):
        parts = ["Fin de la partida: %s de %s" % (spoken_duration(s["secs"]), s["game"])]
        if s["clips"]:
            parts.append("%d clip%s guardado%s" % (s["clips"], "" if s["clips"] == 1 else "s",
                                                   "" if s["clips"] == 1 else "s"))
        if s["temp_max"]:
            parts.append("la gráfica llegó a %d grados" % s["temp_max"])
        text = ", ".join(parts) + "."
        today = self.played_today(s["end"])
        if today - s["secs"] > 60:
            text += " Hoy llevas %s jugando." % spoken_duration(today)
        return text

    def situation(self, now=None):
        """Short context line for the brain, so "¿cuánto llevo jugando?" needs no tool."""
        now = now or time.time()
        with self.lock:
            cur = dict(self.current) if self.current else None
        today = self.played_today(now)
        if cur:
            return "jugando a %s desde hace %s (hoy %s en total)" % (
                cur["game"], spoken_duration(now - cur["start"]), spoken_duration(today))
        if today >= 60:
            return "hoy ha jugado %s" % spoken_duration(today)
        return None
