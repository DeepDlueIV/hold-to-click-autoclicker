"""Локальное Tk-окно-приёмник для Windows SendInput integration test."""

import ctypes
import os
import time
import tkinter as tk
from ctypes import wintypes

from auto_clicker import kernel32, user32


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.BOOL,
]
user32.AttachThreadInput.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

GA_ROOT = 2


class InputReceiver:
    """Получает только четыре события, нужные integration test."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Auto Clicker integration receiver")
        self.root.geometry("520x320+120+120")
        self.root.resizable(False, False)
        self.events = []

        tk.Label(
            self.root,
            text="Изолированный приёмник автоматического теста",
            font=("Segoe UI", 11),
        ).pack(pady=(16, 8))
        self.target = tk.Canvas(
            self.root,
            width=440,
            height=210,
            background="#f4f6f8",
            highlightbackground="#68707a",
            highlightthickness=1,
            takefocus=True,
        )
        self.target.pack(padx=24, pady=(0, 18))
        self.target.create_text(
            220,
            105,
            text="Q и LMB принимаются только здесь",
            fill="#30363d",
        )
        self.root.bind("<KeyPress>", self._key_down, add="+")
        self.root.bind("<KeyRelease>", self._key_up, add="+")
        self.target.bind("<ButtonPress-1>", self._lmb_down, add="+")
        self.target.bind("<ButtonRelease-1>", self._lmb_up, add="+")
        self.root.update_idletasks()
        self.root.update()

    def _key_down(self, event):
        if event.keycode == 0x51:
            self.events.append("Q DOWN")

    def _key_up(self, event):
        if event.keycode == 0x51:
            self.events.append("Q UP")

    def _lmb_down(self, _event):
        self.events.append("LMB DOWN")

    def _lmb_up(self, _event):
        self.events.append("LMB UP")

    def _foreground_belongs_to_receiver_process(self):
        foreground = user32.GetForegroundWindow()
        if not foreground:
            return False
        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(foreground, ctypes.byref(process_id))
        return process_id.value == os.getpid()

    def acquire_focus(self, timeout=2.0):
        deadline = time.monotonic() + timeout
        try:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            top_level = user32.GetAncestor(self.root.winfo_id(), GA_ROOT)
            current_thread = kernel32.GetCurrentThreadId()
            while time.monotonic() < deadline:
                foreground = user32.GetForegroundWindow()
                foreground_thread = (
                    user32.GetWindowThreadProcessId(foreground, None)
                    if foreground
                    else 0
                )
                attached = False
                if foreground_thread and foreground_thread != current_thread:
                    attached = bool(
                        user32.AttachThreadInput(
                            current_thread,
                            foreground_thread,
                            True,
                        )
                    )
                try:
                    self.root.lift()
                    user32.BringWindowToTop(top_level)
                    user32.SetForegroundWindow(top_level)
                    self.target.focus_force()
                    self.root.update()
                finally:
                    if attached:
                        user32.AttachThreadInput(
                            current_thread,
                            foreground_thread,
                            False,
                        )
                if (
                    self.root.focus_get() == self.target
                    and self._foreground_belongs_to_receiver_process()
                ):
                    self.root.attributes("-topmost", False)
                    return True
                time.sleep(0.01)
        except tk.TclError:
            return False
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass
        return False

    def focus_diagnostics(self):
        foreground = user32.GetForegroundWindow()
        process_id = wintypes.DWORD()
        if foreground:
            user32.GetWindowThreadProcessId(foreground, ctypes.byref(process_id))
        try:
            focus_widget = str(self.root.focus_get())
            receiver_hwnd = int(user32.GetAncestor(self.root.winfo_id(), GA_ROOT))
        except tk.TclError as error:
            focus_widget = f"TclError:{error}"
            receiver_hwnd = 0
        return (
            f"foreground_hwnd={int(foreground or 0)}, "
            f"foreground_pid={process_id.value}, own_pid={os.getpid()}, "
            f"receiver_hwnd={receiver_hwnd}, focus_widget={focus_widget}"
        )

    def clear(self):
        self.root.update()
        self.events.clear()

    def pump_until(self, predicate, timeout=1.5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return True
            time.sleep(0.005)
        self.root.update()
        return bool(predicate())

    def pump_for(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.root.update()

    @staticmethod
    def cursor_position():
        point = POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())
        return point.x, point.y

    def move_cursor_to_target(self, timeout=1.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update_idletasks()
            left = self.target.winfo_rootx()
            top = self.target.winfo_rooty()
            width = self.target.winfo_width()
            height = self.target.winfo_height()
            x = left + width // 2
            y = top + height // 2
            if user32.SetCursorPos(x, y):
                self.root.update()
                point = POINT()
                if (
                    user32.GetCursorPos(ctypes.byref(point))
                    and left <= point.x < left + width
                    and top <= point.y < top + height
                ):
                    return True
            time.sleep(0.01)
        return False

    @staticmethod
    def restore_cursor(position):
        if not user32.SetCursorPos(*position):
            raise ctypes.WinError(ctypes.get_last_error())

    def destroy(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass
