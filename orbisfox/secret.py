"""Keeps secrets (the Cloudflare API and tunnel tokens) encrypted in settings.json.

On Windows this uses DPAPI, the same protection Windows uses for saved passwords: only this Windows
user on this PC can decrypt it, so a copied settings file is useless. Elsewhere the value is stored
as-is (protect the data folder's permissions instead).
"""
import base64
import ctypes
import os

PREFIX = "dpapi:"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(fn, data):
    from ctypes import wintypes  # noqa: F401  (Windows only)
    inp, keep = _blob(data)
    out = _Blob()
    if not fn(ctypes.byref(inp), None, None, None, None, 0x01, ctypes.byref(out)):   # UI_FORBIDDEN
        raise OSError("Windows couldn't protect the secret.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def protect(text):
    if not text:
        return ""
    if os.name != "nt":
        return text
    data = _crypt(ctypes.windll.crypt32.CryptProtectData, text.encode("utf-8"))
    return PREFIX + base64.b64encode(data).decode()


def reveal(stored):
    if not stored:
        return ""
    if not stored.startswith(PREFIX):
        return stored
    if os.name != "nt":
        raise OSError("This secret was saved on Windows and can't be read here.")
    return _crypt(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(stored[len(PREFIX):])).decode("utf-8")
