"""Ручная проверка физических и помеченных событий Q/левой кнопки мыши.

Этот наблюдатель только устанавливает low-level hooks. Он никогда не создаёт
синтетический ввод.
"""

import ctypes
import tkinter as tk
from tkinter import messagebox, ttk

from auto_clicker import (
    HOOKPROC,
    INPUT_MARKER,
    KBDLLHOOKSTRUCT,
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    MSLLHOOKSTRUCT,
    VK_LBUTTON,
    WH_KEYBOARD_LL,
    WH_MOUSE_LL,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
    kernel32,
    user32,
)


Q_VK = 0x51
SOURCES = ("physical", "INPUT_MARKER")
EVENTS = ("Q DOWN", "Q UP", "LMB DOWN", "LMB UP")


class InputProbe:
    def __init__(self, root):
        self.root = root
        self.root.title("Auto Clicker — ручная проверка ввода")
        self.root.resizable(False, False)
        self.counts = {
            source: {event_name: 0 for event_name in EVENTS}
            for source in SOURCES
        }
        self.value_vars = {
            (source, event_name): tk.StringVar(value="0")
            for source in SOURCES
            for event_name in EVENTS
        }
        self.kb_hook = None
        self.ms_hook = None
        self.kb_proc = None
        self.ms_proc = None
        self._closing = False
        self._build_ui()
        self._install_hooks()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_ui(self):
        frame = ttk.Frame(self.root, padding=16)
        frame.grid(sticky="nsew")
        instructions = (
            "1. Запустите Auto Clicker и нажмите START.\n"
            "2. Вернитесь в это окно, физически удерживайте Q, затем отпустите.\n"
            "3. Физически удерживайте левую кнопку мыши над пустой областью ниже, "
            "затем отпустите.\n\n"
            "physical — реальные события устройства; INPUT_MARKER — повторы Auto Clicker.\n"
            "После отпускания счётчики INPUT_MARKER не должны увеличиваться."
        )
        ttk.Label(frame, text=instructions, justify="left").grid(
            row=0,
            column=0,
            columnspan=5,
            sticky="w",
            pady=(0, 12),
        )

        ttk.Label(frame, text="Источник").grid(row=1, column=0, padx=6, pady=4)
        for column, event_name in enumerate(EVENTS, start=1):
            ttk.Label(frame, text=event_name).grid(
                row=1,
                column=column,
                padx=6,
                pady=4,
            )
        for row, source in enumerate(SOURCES, start=2):
            ttk.Label(frame, text=source).grid(
                row=row,
                column=0,
                sticky="w",
                padx=6,
                pady=4,
            )
            for column, event_name in enumerate(EVENTS, start=1):
                ttk.Label(
                    frame,
                    textvariable=self.value_vars[(source, event_name)],
                    width=8,
                    anchor="center",
                ).grid(row=row, column=column, padx=6, pady=4)

        blank = tk.Frame(
            frame,
            width=440,
            height=130,
            background="#f2f4f7",
            highlightbackground="#8b949e",
            highlightthickness=1,
        )
        blank.grid(row=4, column=0, columnspan=5, sticky="ew", pady=(14, 0))
        blank.grid_propagate(False)
        ttk.Label(
            blank,
            text="Пустая область для удержания левой кнопки мыши",
            background="#f2f4f7",
        ).place(relx=0.5, rely=0.5, anchor="center")

    @staticmethod
    def _source(flags, injected_flag, extra_info):
        if extra_info == INPUT_MARKER:
            return "INPUT_MARKER"
        if not flags & injected_flag:
            return "physical"
        return None

    def _record(self, source, event_name):
        if source is None:
            return
        self.counts[source][event_name] += 1
        value = self.counts[source][event_name]
        try:
            self.root.after_idle(
                self.value_vars[(source, event_name)].set,
                str(value),
            )
        except tk.TclError:
            pass

    def _keyboard_callback(self, ncode, wparam, lparam):
        chain_result = 0
        try:
            if ncode >= 0 and wparam in (
                WM_KEYDOWN,
                WM_SYSKEYDOWN,
                WM_KEYUP,
                WM_SYSKEYUP,
            ):
                event = ctypes.cast(
                    lparam,
                    ctypes.POINTER(KBDLLHOOKSTRUCT),
                ).contents
                if event.vkCode == Q_VK:
                    source = self._source(
                        event.flags,
                        LLKHF_INJECTED,
                        event.dwExtraInfo,
                    )
                    name = (
                        "Q DOWN"
                        if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                        else "Q UP"
                    )
                    self._record(source, name)
        except Exception:
            pass
        finally:
            chain_result = user32.CallNextHookEx(
                self.kb_hook,
                ncode,
                wparam,
                lparam,
            )
        return chain_result

    def _mouse_callback(self, ncode, wparam, lparam):
        chain_result = 0
        try:
            if ncode >= 0 and wparam in (WM_LBUTTONDOWN, WM_LBUTTONUP):
                event = ctypes.cast(
                    lparam,
                    ctypes.POINTER(MSLLHOOKSTRUCT),
                ).contents
                source = self._source(
                    event.flags,
                    LLMHF_INJECTED,
                    event.dwExtraInfo,
                )
                name = "LMB DOWN" if wparam == WM_LBUTTONDOWN else "LMB UP"
                self._record(source, name)
        except Exception:
            pass
        finally:
            chain_result = user32.CallNextHookEx(
                self.ms_hook,
                ncode,
                wparam,
                lparam,
            )
        return chain_result

    def _install_hooks(self):
        @HOOKPROC
        def keyboard_proc(ncode, wparam, lparam):
            return self._keyboard_callback(ncode, wparam, lparam)

        @HOOKPROC
        def mouse_proc(ncode, wparam, lparam):
            return self._mouse_callback(ncode, wparam, lparam)

        self.kb_proc = keyboard_proc
        self.ms_proc = mouse_proc
        module_handle = kernel32.GetModuleHandleW(None)
        self.kb_hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            self.kb_proc,
            module_handle,
            0,
        )
        if not self.kb_hook:
            raise ctypes.WinError(ctypes.get_last_error())
        self.ms_hook = user32.SetWindowsHookExW(
            WH_MOUSE_LL,
            self.ms_proc,
            module_handle,
            0,
        )
        if not self.ms_hook:
            win_error = ctypes.get_last_error()
            user32.UnhookWindowsHookEx(self.kb_hook)
            self.kb_hook = None
            raise ctypes.WinError(win_error)

    def close(self):
        if self._closing:
            return
        self._closing = True
        failures = []
        for name, handle in (("keyboard", self.kb_hook), ("mouse", self.ms_hook)):
            if handle and not user32.UnhookWindowsHookEx(handle):
                failures.append(f"{name}: Windows error {ctypes.get_last_error()}")
        self.kb_hook = None
        self.ms_hook = None
        if failures:
            messagebox.showerror(
                "Ошибка завершения probe",
                "Не удалось снять hooks: " + "; ".join(failures),
            )
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        InputProbe(root)
    except Exception as error:
        root.destroy()
        raise SystemExit(f"Не удалось запустить observer hooks: {error}") from error
    root.mainloop()


if __name__ == "__main__":
    main()
