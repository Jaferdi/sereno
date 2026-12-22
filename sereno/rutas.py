"""Where things live. The code is in sereno/; what the user installs or keeps (config, data, models) stays at the root
of the project, next to Iniciar panel.bat, as before the code moved into the package."""
import json
import os
import threading


PACKAGE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PACKAGE)
MODELS = os.path.join(ROOT, "models")
WEB = os.path.join(PACKAGE, "panel", "web")
MEDIA_PS1 = os.path.join(PACKAGE, "windows", "media.ps1")

# data/ and panel-config.json are the user's: git-ignored, at the root. SERENO_DATA / SERENO_CONFIG point them
# elsewhere; the tests use a temporary folder through use(), so they never touch the real ones.
DATA = os.environ.get("SERENO_DATA") or os.path.join(ROOT, "data")
CONFIG = os.environ.get("SERENO_CONFIG") or os.path.join(ROOT, "panel-config.json")


def data(*parts):
    """A path inside data/."""
    return os.path.join(DATA, *parts)


def write_json(path, value, **kw):
    """Through a temporary file, so a crash never leaves half a file. One per thread: two writers never share it."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, **kw)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def use(data_dir=None, config=None):
    """Points data/ and the config file somewhere else (the tests); called by app.setup(). Without an argument it goes
    back to the default, so one setup() never inherits the folders of the one before."""
    global DATA, CONFIG
    DATA = data_dir or os.environ.get("SERENO_DATA") or os.path.join(ROOT, "data")
    CONFIG = config or os.environ.get("SERENO_CONFIG") or os.path.join(ROOT, "panel-config.json")
