"""Una sola instancia del panel por configuración.

Dos paneles abiertos a la vez se pelearían por el micrófono, por los ficheros de data/ y por el puerto. Windows has
named mutexes: the name is derived from the config file, so two panels with different SERENO_CONFIG can still run
side by side (the tests start their own panel while the user's may be running)."""
import hashlib
import os

_HANDLES = []


def mutex_name(config_path):
    digest = hashlib.sha1(os.path.abspath(config_path).lower().encode("utf-8")).hexdigest()[:12]
    return "Local\\SerenoPanel-" + digest


def acquire(config_path):
    """True when this process is the only panel for that config; False when another one already holds it."""
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateMutexW(None, False, mutex_name(config_path))
    if not handle:
        return True  # no se pudo comprobar: mejor dejar arrancar que impedirlo sin motivo
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _HANDLES.append(handle)  # held until the process ends; closing it would let a second panel in
    return True
