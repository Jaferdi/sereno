"""Files and programs for Jarvis. Everything is confined to the user's own folders, because the orders come from a
voice transcription that can be wrong: nothing is overwritten and deleting only moves to the Recycle Bin."""
import ctypes
import glob
import json
import os
import re
import subprocess
import threading
import time
import unicodedata
from ctypes import wintypes

from sereno import rutas


KNOWN = {
    "escritorio": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documentos": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "descargas": "{374DE290-123F-4565-9164-39C4925E467B}",
    "imagenes": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "musica": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}
ALIASES = {"desktop": "escritorio", "documents": "documentos", "downloads": "descargas", "fotos": "imagenes",
           "pictures": "imagenes", "music": "musica", "video": "videos"}
# Opening these from a misheard order would run code; programs go through the Start menu instead.
RUNNABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".msi", ".scr", ".reg",
            ".hta", ".cpl", ".jar", ".py", ".pyw", ".lnk", ".url", ".pif", ".msc", ".wsh", ".psm1", ".psd1", ".scf",
            ".application", ".appref-ms", ".msp", ".gadget", ".inf", ".settingcontent-ms", ".library-ms"}
BAD_NAME = re.compile(r'[<>:"|?*\x00-\x1f]')
SPOKEN_NAMES = {"escritorio": "el Escritorio", "documentos": "Documentos", "descargas": "Descargas",
                "imagenes": "Imágenes", "musica": "Música", "videos": "Vídeos"}


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


def _plain(text):
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).strip()


def known_folder(key):
    guid = GUID()
    ctypes.windll.ole32.CLSIDFromString(KNOWN[key], ctypes.byref(guid))
    out = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)):
        raise ValueError("No encuentro la carpeta %s." % SPOKEN_NAMES[key])
    try:
        return out.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def resolve(ruta):
    """'Escritorio/Proyectos/x' -> (absolute path, root key). Refuses anything outside the user's folders."""
    parts = [p for p in re.split(r"[\\/]+", (ruta or "").strip()) if p]
    if not parts:
        raise ValueError("No me has dicho la carpeta.")
    key = _plain(parts[0])
    key = ALIASES.get(key, key)
    if key not in KNOWN:
        raise ValueError("Solo puedo tocar tus carpetas: Escritorio, Documentos, Descargas, Imágenes, Música o Vídeos.")
    # Windows drops trailing dots and spaces from names: "run.bat." is created as run.bat, which slipped past the
    # extension checks (splitext gave "."). Use the name Windows will actually use.
    rest = [p if p in (".", "..") else p.rstrip(" .") for p in parts[1:]]
    if any(not p or p in (".", "..") or BAD_NAME.search(p) for p in rest):
        raise ValueError("Ese nombre no vale para una carpeta o archivo.")
    base = os.path.normpath(known_folder(key))
    path = os.path.normpath(os.path.join(base, *rest))
    # realpath follows junctions and links, which normpath takes at face value.
    for root, target in ((base, path), (os.path.realpath(base), os.path.realpath(path))):
        if os.path.normcase(os.path.commonpath([root, target])) != os.path.normcase(root):
            raise ValueError("Esa ruta se sale de tus carpetas.")
    return path, key


def _say(path, key):
    base = os.path.normpath(known_folder(key))
    rel = os.path.relpath(path, base)
    return SPOKEN_NAMES[key] if rel == "." else "%s en %s" % (rel.replace(os.sep, " / "), SPOKEN_NAMES[key])


def create_folder(ruta):
    path, key = resolve(ruta)
    if os.path.isdir(path):
        return "La carpeta %s ya existía." % _say(path, key)
    os.makedirs(path)
    return "He creado la carpeta %s." % _say(path, key)


def create_file(ruta, texto):
    path, key = resolve(ruta)
    if not os.path.splitext(path)[1]:
        path += ".txt"
    if os.path.splitext(path)[1].lower() in RUNNABLE:
        raise ValueError("No creo archivos ejecutables.")
    if os.path.exists(path):
        raise ValueError("Ya hay un archivo %s; no lo sobrescribo." % _say(path, key))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write((texto or "").strip() + "\n")
    return "He creado %s." % _say(path, key)


def open_path(ruta):
    path, key = resolve(ruta)
    if not os.path.exists(path):
        raise ValueError("No existe %s." % _say(path, key))
    if os.path.isfile(path) and os.path.splitext(path)[1].lower() in RUNNABLE:
        raise ValueError("Eso es un programa: pídeme que lo abra por su nombre.")
    os.startfile(path)
    return "Abriendo %s." % _say(path, key)


def list_folder(ruta):
    path, key = resolve(ruta)
    if not os.path.isdir(path):
        raise ValueError("No existe la carpeta %s." % _say(path, key))
    names = sorted(os.listdir(path), key=lambda n: (not os.path.isdir(os.path.join(path, n)), n.lower()))
    names = [n for n in names if not n.startswith(".") and n.lower() != "desktop.ini"]
    if not names:
        return "%s está vacía." % _say(path, key).capitalize()
    shown = ", ".join(names[:12])
    more = " y %d más" % (len(names) - 12) if len(names) > 12 else ""
    return "En %s hay: %s%s." % (_say(path, key), shown, more)


def move(ruta, destino):
    src, key = resolve(ruta)
    if src == os.path.normpath(known_folder(key)):
        # Like recycle(): a misheard "mueve Música a..." must not carry the whole folder away.
        raise ValueError("No voy a mover la carpeta %s entera." % SPOKEN_NAMES[key].replace("el ", ""))
    if not os.path.exists(src):
        raise ValueError("No existe %s." % _say(src, key))
    dst, dkey = resolve(destino)
    if os.path.isdir(dst):
        dst = os.path.join(dst, os.path.basename(src))
    if os.path.exists(dst):
        raise ValueError("Ya hay algo llamado %s." % _say(dst, dkey))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(src, dst)
    return "Hecho: ahora está %s." % _say(dst, dkey)


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(ruta):
    path, key = resolve(ruta)
    if path == os.path.normpath(known_folder(key)):
        raise ValueError("No voy a tirar la carpeta %s entera." % SPOKEN_NAMES[key].replace("el ", ""))
    if not os.path.exists(path):
        raise ValueError("No existe %s." % _say(path, key))
    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, path + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.fAnyOperationsAborted:
        raise ValueError("No he podido mandar %s a la papelera." % _say(path, key))
    return "He mandado %s a la papelera." % _say(path, key)


def find(nombre, limit=5, max_dirs=4000):
    wanted = _plain(nombre or "")
    if len(wanted) < 2:
        raise ValueError("Dime qué nombre busco.")
    found, seen = [], 0
    for key in ("escritorio", "documentos", "descargas", "imagenes", "musica", "videos"):
        try:
            base = known_folder(key)
        except ValueError:
            continue
        for root, dirs, files in os.walk(base):
            seen += 1
            if seen > max_dirs or len(found) >= limit:
                break
            dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ("node_modules", "appdata")]
            if root[len(base):].count(os.sep) >= 4:
                dirs[:] = []
            for name in dirs + files:
                if wanted in _plain(name):
                    found.append(_say(os.path.join(root, name), key))
                    if len(found) >= limit:
                        break
    if not found:
        return "No encuentro nada que se llame %s en tus carpetas." % nombre
    return "He encontrado: %s." % "; ".join(found)


_APPS = {"at": 0.0, "list": {}}
_APPS_LOCK = threading.Lock()
# The Start menu has the Store apps too, which have no shortcut file; the desktop, what never asked for a place in it.
_LIST_APPS = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $s=New-Object -ComObject Shell.Application; "
              "$(foreach ($d in 'AppsFolder','Desktop','Common Desktop') { "
              "foreach ($i in $s.NameSpace('shell:' + $d).Items()) { @{From=$d; Name=$i.Name; AppID=$i.Path; "
              "Target=$i.ExtendedProperty('System.Link.TargetParsingPath')} } }) | ConvertTo-Json -Compress")


def _uninstall_list():
    """The programs Windows can uninstall, each as {value: data} of its registry key."""
    import winreg
    found = []
    for root, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\Uninstall", 0,
                                winreg.KEY_READ | view) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    with winreg.OpenKey(key, winreg.EnumKey(key, i), 0, winreg.KEY_READ | view) as sub:
                        found.append(dict(winreg.EnumValue(sub, j)[:2] for j in range(winreg.QueryInfoKey(sub)[1])))
        except OSError:
            pass
    return found


def _same_file(path):
    return os.path.normcase(os.path.normpath(path))


def _without_shortcut(targets):
    """{name: exe} of the installed programs that have no shortcut to any of `targets`: GTA V left none."""
    found = {}
    for entry in _uninstall_list():
        name, icon = entry.get("DisplayName"), re.sub(r",\s*-?\d+$", "", str(entry.get("DisplayIcon") or "")).strip(' "')
        if not name or entry.get("SystemComponent") or entry.get("ParentKeyName") or not icon.lower().endswith(".exe") \
                or re.search(r"(?i)\\package cache\\|\\installer\\|unins|setup|install|redist|update|crash", icon) \
                or _same_file(icon) in targets or not os.path.exists(icon):
            continue
        # Rockstar's games close at once unless its own "PlayGTAV.exe" starts them.
        starter = glob.glob(os.path.join(glob.escape(os.path.dirname(icon)), "Play*.exe"))
        found[name] = starter[0] if starter else icon
    return found


def _installed():
    out = subprocess.run(["powershell", "-NoProfile", "-Command", _LIST_APPS], capture_output=True, timeout=20,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    items = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
    apps, targets = {}, set()
    for i in [items] if isinstance(items, dict) else items:
        name, app, target = i.get("Name"), i.get("AppID"), i.get("Target") or ""
        if not name or not app or re.search(r"(?i)\buninstall|\bdesinstal|readme|léame", name):
            continue
        if i.get("From") != "AppsFolder":
            name, kind = re.sub(r"(?i)\.(exe|lnk|url)$", "", name), os.path.splitext(app)[1].lower()
            if kind not in (".exe", ".lnk", ".url") or os.path.dirname(_same_file(target)) == _same_file(rutas.ROOT):
                continue
        # The shortcut of a program that is gone: Windows answers it with a dialog that blocks the order. Other
        # targets are addresses ("steam://...") or folders of the system, with no file to look for.
        if re.match(r"[A-Za-z]:\\", target):
            if not os.path.exists(target):
                continue
            targets.add(_same_file(target))
        apps.setdefault(name, "shell:AppsFolder\\" + app if i.get("From") == "AppsFolder" else app)
    for name, exe in _without_shortcut(targets).items():
        apps.setdefault(name, exe)
    return apps


def _refresh():
    with _APPS_LOCK:
        if not _APPS["list"] or time.time() - _APPS["at"] > 30:
            _APPS.update(list=_installed(), at=time.time())


def programs(fresh=False):
    """{name: what os.startfile opens} for everything installed. Reading it takes 0.7 s: an old list is served as it
    is while another is read behind. fresh: wait for one of the last 30 s."""
    if fresh or not _APPS["list"]:
        _refresh()
    elif time.time() - _APPS["at"] > 600:
        threading.Thread(target=_refresh, daemon=True).start()
    return _APPS["list"]


def app_named(spoken, programs):
    """Installed app called exactly what the user said ("WhatsApp", "WhatsApp de escritorio"), or None. Only exact
    names: a site said by name opens its app when there is one, an address or a near miss stays in the browser."""
    if re.search(r"[./]", spoken or ""):
        return None

    def key(text):
        text = unicodedata.normalize("NFD", text.lower())
        text = "".join(c for c in text if unicodedata.category(c) != "Mn")
        text = re.sub(r"\b(de escritorio|la app de|app de|la aplicacion de|aplicacion de|app)\b", " ", text)
        return re.sub(r"[^a-z0-9]", "", text)
    wanted = key(spoken)
    return next((name for name in programs if wanted and key(name) == wanted), None)


def open_program(nombre, match):
    """match(name said, names) -> the name of the program, or None (asistente/nombres.find)."""
    # Read again before giving up: it may have been installed a moment ago.
    for fresh in (False, True):
        known = programs(fresh)
        name = match(nombre, known)
        if name:
            os.startfile(known[name])
            return "Abriendo %s." % name.rstrip(".")
    raise ValueError("No encuentro ningún programa llamado %s." % nombre)


def run(op, intent, match):
    if op == "crear_carpeta":
        return create_folder(intent.get("ruta"))
    if op == "crear_archivo":
        return create_file(intent.get("ruta"), intent.get("texto"))
    if op == "abrir_ruta":
        return open_path(intent.get("ruta"))
    if op == "listar_carpeta":
        return list_folder(intent.get("ruta"))
    if op == "mover":
        return move(intent.get("ruta"), intent.get("destino"))
    if op == "papelera":
        return recycle(intent.get("ruta"))
    if op == "buscar_archivo":
        return find(intent.get("nombre"))
    if op == "abrir_programa":
        return open_program(intent.get("nombre"), match)
    raise ValueError("Operación desconocida: %s" % op)
