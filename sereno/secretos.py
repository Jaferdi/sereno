"""Cifrado con DPAPI de Windows de las credenciales guardadas en data/.

data/correo.json, icloud.json, google.json and spotify.json hold app passwords and refresh tokens. On Windows,
CryptProtectData ties a value to the user account of this PC: a file copied to another PC or read by another user
does not decrypt. Values are stored as "dpapi:<base64>"; plain values already in a file keep working (opened
leaves them as they are) and migrate() encrypts them in place on start-up. Outside Windows, or if DPAPI fails, the
value is stored as it was: the user's files are never broken for the sake of encryption."""
import base64
import ctypes
import json
import os
from ctypes import wintypes

PREFIX = "dpapi:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


if os.name == "nt":
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                                            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


def _call(raw, protect):
    """DPAPI's CryptProtectData / CryptUnprotectData on bytes; None on failure."""
    if os.name != "nt" or not raw:
        return None
    buf = ctypes.create_string_buffer(raw, len(raw))
    data_in = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    data_out = _Blob()
    ok = (_crypt32.CryptProtectData(ctypes.byref(data_in), None, None, None, None, 0, ctypes.byref(data_out))
          if protect else
          _crypt32.CryptUnprotectData(ctypes.byref(data_in), None, None, None, None, 0, ctypes.byref(data_out)))
    if not ok:
        return None
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        _kernel32.LocalFree(data_out.pbData)


def protect(text):
    """«dpapi:<base64>» for a secret, or the value unchanged when it cannot be protected (non-Windows, empty...)."""
    if not isinstance(text, str) or not text or text.startswith(PREFIX):
        return text
    blob = _call(text.encode("utf-8"), True)
    return PREFIX + base64.b64encode(blob).decode("ascii") if blob else text


def unprotect(value):
    """The secret inside «dpapi:...», or "" when this user/PC cannot decrypt it. Plain values come back as they are."""
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    try:
        raw = _call(base64.b64decode(value[len(PREFIX):]), False)
    except (ValueError, OSError):
        return ""
    return raw.decode("utf-8") if raw is not None else ""


def protected(data, fields):
    """A copy of data with the named string fields protected, as it is saved."""
    out = dict(data)
    for key in fields:
        if isinstance(out.get(key), str) and out[key]:
            out[key] = protect(out[key])
    return out


def opened(data, fields):
    """A copy of data with the named protected fields decrypted; plain values stay as they are."""
    out = dict(data or {})
    for key in fields:
        if isinstance(out.get(key), str) and out[key].startswith(PREFIX):
            out[key] = unprotect(out[key])
    return out


def migrate(path, fields):
    """Encrypts in place the plaintext secret fields of an existing JSON file. Returns whether it changed the file.
    Never raises: a broken or unwritable file just stays as it was."""
    if os.name != "nt":
        return False
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not any(isinstance(data.get(k), str) and data[k] and
                                              not data[k].startswith(PREFIX) for k in fields):
        return False
    out = protected(data, fields)
    if out == data:
        return False
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        return False
    return True
