"""Start Sereno with Windows: a shortcut in the user's Startup folder that launches server.py without a console.

The toggles in the panel's settings page and the installer both go through here. The shortcut is a .lnk made with
WScript.Shell (the same thing Windows' own "create shortcut" does), pointing at pythonw.exe when it exists."""
import os
import subprocess
import sys

from sereno import rutas


NAME = "Sereno.lnk"


def startup_dir():
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def shortcut_path(startup=None):
    return os.path.join(startup or startup_dir(), NAME)


def pythonw():
    """pythonw.exe beside the interpreter running the panel, so no console window opens at login; plain python
    when there is none (some stores, embeddable distributions)."""
    candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return candidate if os.path.exists(candidate) else sys.executable


def command():
    return '"%s" "%s"' % (pythonw(), os.path.join(rutas.ROOT, "server.py"))


def enabled(startup=None):
    return os.path.exists(shortcut_path(startup))


def set_autostart(on, startup=None):
    """Creates or removes the Startup shortcut; returns whether it is now enabled. Raises OSError when Windows'
    PowerShell cannot make the shortcut."""
    path = shortcut_path(startup)
    if not on:
        if os.path.exists(path):
            os.remove(path)
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    script = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:SERENO_LNK);"
              "$s.TargetPath=$env:SERENO_TARGET;$s.Arguments=$env:SERENO_ARGS;"
              "$s.WorkingDirectory=$env:SERENO_DIR;$s.Description='Sereno, tu asistente';$s.Save()")
    env = dict(os.environ, SERENO_LNK=path, SERENO_TARGET=pythonw(),
               SERENO_ARGS='"%s"' % os.path.join(rutas.ROOT, "server.py"), SERENO_DIR=rutas.ROOT)
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                              capture_output=True, timeout=25,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OSError("No he podido crear el acceso directo: %s" % exc)
    if done.returncode != 0 or not os.path.exists(path):
        detail = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise OSError("No he podido crear el acceso directo%s" % (": " + detail[-1] if detail else "."))
    return True
