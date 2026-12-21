"""Window handling by voice ("minimiza todo", "cierra Chrome") and spoken site names to web addresses.

Windows are closed with WM_CLOSE, like clicking the X: the app can still ask to save, nothing is killed."""
import ctypes
import os
import re
import unicodedata
from ctypes import wintypes
from urllib.parse import quote_plus


SITES = {
    "netflix": "https://www.netflix.com", "youtube": "https://www.youtube.com", "twitch": "https://www.twitch.tv",
    "correo": "https://mail.google.com", "mi correo": "https://mail.google.com", "gmail": "https://mail.google.com",
    "outlook": "https://outlook.live.com", "hotmail": "https://outlook.live.com",
    "calendario": "https://calendar.google.com", "drive": "https://drive.google.com",
    "prime video": "https://www.primevideo.com", "amazon prime": "https://www.primevideo.com",
    "disney": "https://www.disneyplus.com", "disney plus": "https://www.disneyplus.com",
    "hbo": "https://www.max.com", "max": "https://www.max.com", "amazon": "https://www.amazon.es",
    "whatsapp": "https://web.whatsapp.com", "twitter": "https://x.com", "x": "https://x.com",
    "instagram": "https://www.instagram.com", "reddit": "https://www.reddit.com", "github": "https://github.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai", "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com", "wikipedia": "https://es.wikipedia.org",
}
# Spoken name -> process name, for apps whose .exe is not called what people say.
PROCESS_ALIASES = {
    "edge": "msedge", "word": "winword", "powerpoint": "powerpnt", "bloc de notas": "notepad", "notas": "notepad",
    "explorador": "explorer", "explorador de archivos": "explorer", "archivos": "explorer", "carpetas": "explorer",
    "administrador de tareas": "taskmgr", "calculadora": "calculatorapp", "ajustes": "systemsettings",
    "configuracion": "systemsettings", "obs": "obs64", "vs code": "code", "visual studio code": "code",
}
NEVER_CLOSE = {"python", "pythonw", "dwm", "shellexperiencehost", "startmenuexperiencehost", "searchhost",
               "textinputhost", "lockapp"}
NEVER_TITLES = {"program manager"}  # explorer's desktop window: closing it opens the shutdown dialog

WM_CLOSE, WM_COMMAND = 0x0010, 0x0111
SW = {"minimizar": 6, "maximizar": 3, "restaurar": 9}
GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80


def norm(text):
    text = unicodedata.normalize("NFD", (text or "").lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 .]", " ", text)).strip()


def web_url(spoken, known=None):
    """Address to open for a spoken site: known name, an address as said ("marca.com"), or the first search hit.
    known: {name: address} of the sites the user visits (browser_sites())."""
    raw = (spoken or "").strip()
    if re.match(r"^https?://[^\s/]+\.[^\s]+$", raw):
        return raw
    if re.match(r"^[\w-]+(\.[\w-]+)*\.[a-z]{2,}/\S*$", raw, re.I):
        return "https://" + raw
    q = re.sub(r"^(la web de|la pagina de|la página de|web de|pagina de|página de)\s+", "", norm(raw))
    q = re.sub(r"^(el|la|los|las|mi|mis)\s+", "", q) if q not in SITES else q
    if not q:
        raise ValueError("No sé qué web abrir.")
    if q in SITES:
        return SITES[q]
    mine = {norm(name): url for name, url in (known or {}).items()}
    if q in mine:
        return mine[q]
    compact = q.replace(" punto ", ".").replace(" ", "")
    if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(/\S*)?$", compact):
        return "https://" + compact
    # DuckDuckGo's "!ducky" jumps straight to the first result, so "abre la web del Real Madrid" lands on the site.
    return "https://duckduckgo.com/?q=" + quote_plus("!ducky " + q)


# Chromium browsers' default profiles: their history says which sites the user visits and what they are called.
PROFILES = [os.path.join(os.environ.get("LOCALAPPDATA", ""), *p, "User Data", "Default") for p in (
    ("imput", "Helium"), ("Google", "Chrome"), ("Microsoft", "Edge"), ("BraveSoftware", "Brave-Browser"),
    ("Vivaldi",))]
# Page names shared by many sites, not a site's name: learnt, they would rename everyday talk.
GENERIC = re.compile(r"^(inicio|inicia sesion|iniciar sesion|login|log in|sign in|home|search|buscar|free|panel"
                     r"|nueva pestana|new tab)$")
TITLE_PARTS = re.compile(r"\s+[|·•–—/-]\s+|:\s+")


def browser_sites(profiles=None, top=60):
    """{name: address} of the most visited sites and the bookmarks: "OCINE Serrallo" -> tickets.ocineserrallo.es.
    A site's name is the part of the title most of its pages share ("... - Gmail"), so what a page says (a post, an
    address in the inbox's title) never becomes a name. Read from a copy: the browser keeps its history locked."""
    import json
    import shutil
    import sqlite3
    import tempfile
    titles, visited, marked = {}, [], []
    for prof in profiles if profiles is not None else PROFILES:
        rows = []
        if os.path.exists(os.path.join(prof, "History")):
            with tempfile.TemporaryDirectory() as tmp:
                copy = os.path.join(tmp, "History")
                shutil.copyfile(os.path.join(prof, "History"), copy)
                db = sqlite3.connect(copy)
                try:
                    rows = db.execute("select url, title from urls where title != '' "
                                      "order by visit_count desc limit 3000").fetchall()
                finally:
                    db.close()
        marks = []
        try:
            with open(os.path.join(prof, "Bookmarks"), encoding="utf-8") as f:
                stack = [r for r in json.load(f).get("roots", {}).values() if isinstance(r, dict)]
        except (OSError, ValueError):
            stack = []
        while stack:
            node = stack.pop()
            if node.get("type") == "url":
                marks.append((node.get("url", ""), node.get("name", "")))
            stack += node.get("children", [])
        for seen, pages in ((visited, rows), (marked, marks)):
            for url, title in pages:
                m = re.match(r"^https?://([^/:]+)", url or "")
                if not m:
                    continue
                host = m.group(1).lower()
                if host not in seen:
                    seen.append(host)
                titles.setdefault(host, [])
                if len(titles[host]) < 50:
                    titles[host].append(title)
    found = {}
    for host in dict.fromkeys(visited[:top] + marked):
        counts = {}
        for title in titles[host]:
            parts = {p.strip() for p in TITLE_PARTS.split(re.sub(r"^\(\d+\)\s*", "", title))}
            for part in parts:
                if 3 <= len(part) <= 30 and len(part.split()) <= 4 and not re.search(r"[\d@\"“”]", part):
                    counts[part] = counts.get(part, 0) + 1
        need = len(titles[host]) // 2 + 1
        best = sorted((p for p, c in counts.items() if c >= need), key=lambda p: (-counts[p], len(p)))
        best = [p for p in best if not GENERIC.match(norm(p))]
        if best and best[0] not in found:
            found[best[0]] = "https://" + host
    return found


def site_names(address):
    """SITES names of an address ("web.whatsapp.com" -> ["whatsapp"]): the brain sends a site it knows as its address,
    and the installed app should still win over the browser."""
    host = re.sub(r"^(https?://)?(www\.)?", "", (address or "").strip().lower()).split("/")[0]
    return [name for name, url in SITES.items() if host and re.sub(r"^https://(www\.)?", "", url).split("/")[0] == host]


def match_windows(name, windows, closing=False):
    """windows: [(hwnd, title, process)] -> the hwnds that belong to the spoken app. Process name wins over title.
    closing: only sure matches, since a title guess could close the terminal or browser running something else."""
    spoken = re.sub(r"^(el|la|los|las)\s+", "", norm(name))
    q = PROCESS_ALIASES.get(spoken, spoken)
    if not q:
        return []
    compact = q.replace(" ", "")
    by_process = [w for w in windows if norm(w[2]).replace(" ", "") in (compact, compact + ".exe")]
    if by_process:
        return [w[0] for w in by_process]
    if closing:
        word = re.compile(r"\b%s\b" % re.escape(spoken))
        return [w[0] for w in windows if norm(w[2]).split(".")[0] == compact
                or norm(w[2]) == "applicationframehost" and word.search(norm(w[1]))]
    # Store apps all live in ApplicationFrameHost, so only their title says which app they are.
    return [w[0] for w in windows if len(compact) >= 3 and (compact in norm(w[2]).replace(" ", "")
                                                           or q in norm(w[1]) or spoken in norm(w[1]))]


user32 = ctypes.windll.user32 if os.name == "nt" else None


def process_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.splitext(os.path.basename(buf.value))[0]
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    return ""


def list_windows():
    """Visible top-level app windows (the ones in the taskbar): [(hwnd, title, process)]."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4) or \
                user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        process = process_name(hwnd)
        if buf.value.lower() not in NEVER_TITLES and process.lower() not in NEVER_CLOSE:
            found.append((hwnd, buf.value, process))
        return True
    user32.EnumWindows(visit, 0)
    return found


def minimize_all():
    # The taskbar's own "show desktop" command: same as Win+M, without faking keys while a game has focus.
    user32.PostMessageW(user32.FindWindowW("Shell_TrayWnd", None), WM_COMMAND, 419, 0)


def restore_all():
    user32.PostMessageW(user32.FindWindowW("Shell_TrayWnd", None), WM_COMMAND, 416, 0)


def act(action, name):
    """action: cerrar | minimizar | maximizar | restaurar | enfocar. Returns how many windows it touched."""
    hwnds = match_windows(name, list_windows(), closing=action == "cerrar")
    for hwnd in hwnds:
        if action == "cerrar":
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        elif action == "enfocar":
            user32.ShowWindow(hwnd, SW["restaurar"] if user32.IsIconic(hwnd) else 5)
            user32.SetForegroundWindow(hwnd)
        else:
            user32.ShowWindow(hwnd, SW[action])
    return len(hwnds)


def run(action, name=None):
    """Spoken reply for a window order."""
    if action == "minimizar_todo":
        minimize_all()
        return "Ventanas minimizadas."
    if action == "restaurar_todo":
        restore_all()
        return "Ventanas restauradas."
    if not name:
        raise ValueError("¿Qué ventana?")
    n = act(action, name)
    if not n:
        return "No veo ninguna ventana de %s abierta." % name
    verb = {"cerrar": "Cierro", "minimizar": "Minimizo", "maximizar": "Maximizo", "restaurar": "Restauro",
            "enfocar": "Te pongo"}[action]
    return "%s %s." % (verb, name)


# Keys for the short moves ("baja", "atrás"), sent to the window in front as the user would press them. None of them
# can lose anything: no Ctrl+W, Alt+F4 or Supr.
NAV_KEYS = {"pagina_abajo": [(0x22,)], "pagina_arriba": [(0x21,)], "abajo": [(0x28,)] * 3, "arriba": [(0x26,)] * 3,
            "final": [(0x11, 0x23)], "principio": [(0x11, 0x24)], "atras": [(0x12, 0x25)], "adelante": [(0x12, 0x27)],
            "recargar": [(0x74,)], "nueva_pestana": [(0x11, 0x54)], "pestana_siguiente": [(0x11, 0x09)],
            "pestana_anterior": [(0x11, 0x10, 0x09)]}


# Windows where "baja" means the page: browsers, documents, PDFs and folders.
READING = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "helium", "zen", "librewolf", "winword",
           "powerpnt", "excel", "acrord32", "acrobat", "sumatrapdf", "explorer", "notepad", "onenote", "obsidian"}


def front_is_reading():
    hwnd = user32.GetForegroundWindow()
    return bool(hwnd) and process_name(hwnd).lower() in READING


def press(*vks):
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)


def navigate(key, count=1):
    for _ in range(count):
        for keys in NAV_KEYS[key]:
            press(*keys)
