"""Буфер обмена компьютера: текст и скопированные файлы. Mac — через AppKit, Windows — через системные вызовы."""
import sys

if sys.platform == "darwin":
    import AppKit

    def _board():
        return AppKit.NSPasteboard.generalPasteboard()

    def state():
        """Число, которое меняется при каждом копировании."""
        return _board().changeCount()

    def text():
        return _board().stringForType_(AppKit.NSPasteboardTypeString)

    def files():
        """Пути файлов, скопированных в Finder."""
        urls = _board().readObjectsForClasses_options_([AppKit.NSURL], {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True})
        return [url.path() for url in urls or []]

    def write(value):
        board = _board()
        board.clearContents()
        board.setString_forType_(value, AppKit.NSPasteboardTypeString)

else:
    import ctypes
    import time
    from ctypes import wintypes

    user32, kernel32, shell32 = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.shell32
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    kernel32.GlobalAlloc.restype = wintypes.HANDLE
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    TEXT, FILES, MOVEABLE = 13, 15, 2  # CF_UNICODETEXT, CF_HDROP, GMEM_MOVEABLE

    def _opened():
        """Буфер обмена на миг бывает занят другой программой, поэтому несколько попыток."""
        for _ in range(5):
            if user32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def state():
        return user32.GetClipboardSequenceNumber()

    def text():
        if not _opened():
            return None
        try:
            handle = user32.GetClipboardData(TEXT)
            pointer = handle and kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def files():
        """Пути файлов, скопированных в Проводнике."""
        if not _opened():
            return []
        try:
            handle = user32.GetClipboardData(FILES)
            if not handle:
                return []
            found = []
            for index in range(shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)):
                path = ctypes.create_unicode_buffer(shell32.DragQueryFileW(handle, index, None, 0) + 1)
                shell32.DragQueryFileW(handle, index, path, len(path))
                found.append(path.value)
            return found
        finally:
            user32.CloseClipboard()

    def write(value):
        data = ctypes.create_unicode_buffer(value)
        handle = kernel32.GlobalAlloc(MOVEABLE, ctypes.sizeof(data))
        ctypes.memmove(kernel32.GlobalLock(handle), data, ctypes.sizeof(data))
        kernel32.GlobalUnlock(handle)
        if _opened():
            try:
                user32.EmptyClipboard()
                user32.SetClipboardData(TEXT, handle)  # после этого памятью владеет система
            finally:
                user32.CloseClipboard()
