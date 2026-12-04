"""Store the optional CH3+ login in the current user's Windows Credential Manager."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os


TARGET = 'SubtitleWorkbench/CH3Plus'
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class Credential(ctypes.Structure):
    _fields_ = [
        ('Flags', wintypes.DWORD),
        ('Type', wintypes.DWORD),
        ('TargetName', wintypes.LPWSTR),
        ('Comment', wintypes.LPWSTR),
        ('LastWritten', wintypes.FILETIME),
        ('CredentialBlobSize', wintypes.DWORD),
        ('CredentialBlob', ctypes.c_void_p),
        ('Persist', wintypes.DWORD),
        ('AttributeCount', wintypes.DWORD),
        ('Attributes', ctypes.c_void_p),
        ('TargetAlias', wintypes.LPWSTR),
        ('UserName', wintypes.LPWSTR),
    ]


def read_login():
    if os.name != 'nt':
        return None
    api = ctypes.WinDLL('Advapi32.dll', use_last_error=True)
    read = api.CredReadW
    read.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                     ctypes.POINTER(ctypes.POINTER(Credential)))
    read.restype = wintypes.BOOL
    free = api.CredFree
    free.argtypes = (ctypes.c_void_p,)
    free.restype = None
    result = ctypes.POINTER(Credential)()
    if not read(TARGET, CRED_TYPE_GENERIC, 0, ctypes.byref(result)):
        error = ctypes.get_last_error()
        if error == ERROR_NOT_FOUND:
            return None
        raise ctypes.WinError(error)
    try:
        entry = result.contents
        password = ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode('utf-16-le')
        return (entry.UserName, password) if entry.UserName and password else None
    finally:
        free(result)


def save_login(username, password):
    if os.name != 'nt':
        raise OSError('此登录保存选项需要 Windows 凭据管理器。')
    if not username or not password:
        raise ValueError('请填写 CH3+ 账号和密码。')
    write = ctypes.WinDLL('Advapi32.dll', use_last_error=True).CredWriteW
    write.argtypes = (ctypes.POINTER(Credential), wintypes.DWORD)
    write.restype = wintypes.BOOL
    blob = ctypes.create_string_buffer(password.encode('utf-16-le'))
    entry = Credential(Type=CRED_TYPE_GENERIC, TargetName=TARGET, CredentialBlobSize=ctypes.sizeof(blob) - 1,
                       CredentialBlob=ctypes.addressof(blob), Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=username)
    try:
        if not write(ctypes.byref(entry), 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        ctypes.memset(blob, 0, ctypes.sizeof(blob))
