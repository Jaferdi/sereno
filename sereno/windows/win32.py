"""Windows DLL handles shared by the modules that call the Win32 API through ctypes."""
import ctypes
from ctypes import wintypes


CREATE_NO_WINDOW = 0x08000000


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
ole32 = ctypes.windll.ole32
iphlpapi = ctypes.windll.iphlpapi
kernel32.GetTickCount64.restype = ctypes.c_ulonglong


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def last_input():
    """Tick of the last key, click or mouse move. Keys sent by code count; the pointer moved by code does not."""
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    user32.GetLastInputInfo(ctypes.byref(info))
    return info.dwTime
