#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto Clicker - selective hold-to-repeat auto clicker for Windows.

Behaviour (from the spec):
  * A list of "inputs" (mouse buttons + keyboard keys). Each can be ticked ON/OFF.
    When ON, that input becomes an AUTO-CLICKER: hold it down and it repeats the
    click/keypress at the chosen interval until you release it. Unticked inputs keep
    their normal behaviour.
  * Default ON set: left mouse, right mouse, and keys Q W E R A S D F 1 2 3 4.
  * Master start/stop button. Input hooks continue working in the background;
    when stopped, no synthetic input is generated.
  * Click interval in milliseconds; mouse wheel over the interval field nudges it.
  * "Add button" puts the program in capture mode; the next key/button you press is
    added to the list (and enabled). Useful to auto-click something like Tab or a
    game-specific key.
  * Native Windows .exe (built with PyInstaller --windowed --onefile).

Implementation notes:
  * Uses low-level keyboard/mouse hooks (SetWindowsHookEx) via ctypes to intercept
    key/button states without the GUI needing focus.
  * Uses SendInput to synthesize the repeated clicks/keystrokes so they are seen by
    the foreground game/app.
  * A background thread drives the repetition timers.
"""

import sys
import os
import time
import threading
import json
import ctypes
import logging
import queue
import tempfile
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox


def _runtime_directory():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIRECTORY = _runtime_directory()
LOG_PATH = APP_DIRECTORY / "auto_clicker.log"
LOGGER = logging.getLogger("auto_clicker")
LOGGER.addHandler(logging.NullHandler())


def log_event(logger, level, *, action, reason, result, next_step, exc_info=False):
    logger.log(
        level,
        "action=%s; reason=%s; result=%s; next step=%s",
        action,
        reason,
        result,
        next_step,
        exc_info=exc_info,
    )


def configure_logging(log_path=LOG_PATH, logger=None):
    logger = logger or LOGGER
    target = Path(log_path).resolve()
    for handler in logger.handlers:
        if getattr(handler, "_auto_clicker_log_path", None) == target:
            return logger
    try:
        handler = logging.FileHandler(target, encoding="utf-8")
    except OSError:
        logger.setLevel(logging.INFO)
        return logger
    handler._auto_clicker_log_path = target
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger

# ---------------------------------------------------------------------------
# Windows API bindings
# ---------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
LLKHF_INJECTED = 0x00000010
LLMHF_INJECTED = 0x00000001

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
INPUT_MARKER = 0x4845524D45535F31
MAPVK_VK_TO_VSC_EX = 4
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002
EXTENDED_KEY_VKS = frozenset(
    {
        0x21, 0x22, 0x23, 0x24,  # PageUp, PageDown, End, Home
        0x25, 0x26, 0x27, 0x28,  # стрелки
        0x2C, 0x2D, 0x2E,        # PrintScreen, Insert, Delete
        0x5B, 0x5C, 0x5D,        # Win и Menu
        0x6F, 0x90,              # Numpad Divide, NumLock
        0xA3, 0xA5,              # Right Ctrl, Right Alt
    }
)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]

class INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KBDINPUT), ("mi", MOUSEINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", INPUTUNION)]


HOOKPROC = ctypes.WINFUNCTYPE(
    LRESULT,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
)

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int,
    HOOKPROC,
    wintypes.HINSTANCE,
    wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [
    wintypes.HHOOK,
    ctypes.c_int,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.CallNextHookEx.restype = LRESULT
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

def _send_input(struct):
    n = user32.SendInput(1, ctypes.byref(struct), ctypes.sizeof(INPUT))
    return n

# ---------------------------------------------------------------------------
# Input model
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class InputId:
    type: str
    code: int


class InputDeliveryError(RuntimeError):
    def __init__(
        self,
        *,
        action,
        reason,
        expected,
        sent,
        win_error,
        result,
        next_step,
    ):
        self.action = action
        self.reason = reason
        self.expected = expected
        self.sent = sent
        self.win_error = win_error
        self.result = result
        self.next_step = next_step
        super().__init__(
            WinInputSender.format_delivery_record(
                action=action,
                reason=reason,
                expected=expected,
                sent=sent,
                win_error=win_error,
                result=result,
                next_step=next_step,
            )
        )


class WinInputSender:
    def __init__(self, send_api=None, logger=None):
        self.send_api = send_api or user32.SendInput
        self.logger = logger or logging.getLogger(__name__)

    @staticmethod
    def format_delivery_record(
        *,
        action,
        reason,
        expected,
        sent,
        win_error,
        result,
        next_step,
    ):
        return (
            f"action={action}; reason={reason}; expected={expected}; sent={sent}; "
            f"Windows error={win_error}; result={result}; next step={next_step}"
        )

    def _report_incomplete(
        self,
        *,
        action,
        expected,
        sent,
        win_error,
        result,
        next_step,
    ):
        reason = "SendInput принял не все пакеты"
        message = self.format_delivery_record(
            action=action,
            reason=reason,
            expected=expected,
            sent=sent,
            win_error=win_error,
            result=result,
            next_step=next_step,
        )
        self.logger.error(message)
        return InputDeliveryError(
            action=action,
            reason=reason,
            expected=expected,
            sent=sent,
            win_error=win_error,
            result=result,
            next_step=next_step,
        )

    def _keyboard_packet(self, code, is_up):
        mapped_scan = user32.MapVirtualKeyW(code, MAPVK_VK_TO_VSC_EX)
        if not mapped_scan:
            raise ValueError(f"Для клавиши 0x{code:02X} нет scan code")
        scan_prefix = mapped_scan & 0xFF00
        if scan_prefix not in (0, 0xE000):
            raise ValueError(
                f"Scan code клавиши 0x{code:02X} имеет неподдерживаемый "
                f"префикс 0x{scan_prefix:04X}"
            )
        flags = KEYEVENTF_SCANCODE
        if scan_prefix == 0xE000 or code in EXTENDED_KEY_VKS:
            flags |= KEYEVENTF_EXTENDEDKEY
        if is_up:
            flags |= KEYEVENTF_KEYUP
        keyboard = KBDINPUT(0, mapped_scan & 0xFF, flags, 0, INPUT_MARKER)
        return INPUT(INPUT_KEYBOARD, INPUTUNION(ki=keyboard))

    def _mouse_packet(self, code, is_up):
        mouse_flags = {
            VK_LBUTTON: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
            VK_RBUTTON: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
            VK_MBUTTON: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
            0x05: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
            0x06: (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
        }
        try:
            down_flag, up_flag, mouse_data = mouse_flags[code]
        except KeyError:
            raise ValueError(f"Неподдерживаемая кнопка мыши: {code}") from None
        mouse = MOUSEINPUT(
            0,
            0,
            mouse_data,
            up_flag if is_up else down_flag,
            0,
            INPUT_MARKER,
        )
        return INPUT(INPUT_MOUSE, INPUTUNION(mi=mouse))

    def _packet(self, input_id, is_up):
        if input_id.type == "key":
            return self._keyboard_packet(input_id.code, is_up)
        if input_id.type == "mouse":
            return self._mouse_packet(input_id.code, is_up)
        raise ValueError(f"Неподдерживаемый тип ввода: {input_id.type}")

    def click(self, input_id):
        packets = (INPUT * 2)(
            self._packet(input_id, is_up=False),
            self._packet(input_id, is_up=True),
        )
        sent = self.send_api(2, packets, ctypes.sizeof(INPUT))
        if sent == 2:
            return

        win_error = ctypes.get_last_error()
        error = self._report_incomplete(
            action="отправка пары DOWN+UP",
            expected=2,
            sent=sent,
            win_error=win_error,
            result="частичная доставка" if sent == 1 else "ввод не доставлен",
            next_step=(
                "отправить отдельный UP"
                if sent == 1
                else "остановить генерацию и показать ошибку"
            ),
        )
        if sent == 1:
            self.release(input_id)
            return
        raise error

    def pulse_while_held(self, input_id):
        """Завершить текущее нажатие и сразу начать следующее."""
        packets = (INPUT * 2)(
            self._packet(input_id, is_up=True),
            self._packet(input_id, is_up=False),
        )
        sent = self.send_api(2, packets, ctypes.sizeof(INPUT))
        if sent == 2:
            return

        win_error = ctypes.get_last_error()
        raise self._report_incomplete(
            action="отправка импульса удержания UP+DOWN",
            expected=2,
            sent=sent,
            win_error=win_error,
            result=(
                "доставлен только безопасный UP"
                if sent == 1
                else "импульс не доставлен"
            ),
            next_step="остановить генерацию и выполнить аварийное освобождение",
        )

    def press(self, input_id):
        packets = (INPUT * 1)(self._packet(input_id, is_up=False))
        sent = self.send_api(1, packets, ctypes.sizeof(INPUT))
        if sent == 1:
            return

        win_error = ctypes.get_last_error()
        raise self._report_incomplete(
            action="восстановление физического DOWN",
            expected=1,
            sent=sent,
            win_error=win_error,
            result="DOWN не доставлен",
            next_step="остановить генерацию и выполнить аварийное освобождение",
        )

    def release(self, input_id):
        packets = (INPUT * 1)(self._packet(input_id, is_up=True))
        sent = self.send_api(1, packets, ctypes.sizeof(INPUT))
        if sent == 1:
            return

        win_error = ctypes.get_last_error()
        raise self._report_incomplete(
            action="отправка отдельного UP",
            expected=1,
            sent=sent,
            win_error=win_error,
            result="компенсирующий UP не доставлен",
            next_step="остановить генерацию и выполнить аварийное освобождение",
        )


@dataclass
class InputItem:
    type: str            # 'mouse' or 'key'
    code: int            # VK code / mouse button code
    name: str            # display label
    enabled: bool = True
    is_default: bool = False
    down: bool = False   # current physical state
    _last_click: float | None = None
    _generation: int = 0
    _reserved_generation: int | None = None

    @property
    def input_id(self):
        return InputId(self.type, self.code)

    def synth_down(self):
        if self.type == "mouse":
            mi = MOUSEINPUT(0, 0, 0, 0, 0, INPUT_MARKER)
            if self.code == VK_LBUTTON:
                mi.dwFlags = MOUSEEVENTF_LEFTDOWN
            elif self.code == VK_RBUTTON:
                mi.dwFlags = MOUSEEVENTF_RIGHTDOWN
            elif self.code == VK_MBUTTON:
                mi.dwFlags = MOUSEEVENTF_MIDDLEDOWN
            else:
                mi.dwFlags = MOUSEEVENTF_XDOWN
                mi.mouseData = XBUTTON1 if self.code == 0x05 else XBUTTON2
            inp = INPUT(INPUT_MOUSE, INPUTUNION(mi=mi))
            _send_input(inp)
        else:
            ki = KBDINPUT(self.code, 0, 0, 0, INPUT_MARKER)
            inp = INPUT(INPUT_KEYBOARD, INPUTUNION(ki=ki))
            _send_input(inp)

    def synth_up(self):
        if self.type == "mouse":
            mi = MOUSEINPUT(0, 0, 0, 0, 0, INPUT_MARKER)
            if self.code == VK_LBUTTON:
                mi.dwFlags = MOUSEEVENTF_LEFTUP
            elif self.code == VK_RBUTTON:
                mi.dwFlags = MOUSEEVENTF_RIGHTUP
            elif self.code == VK_MBUTTON:
                mi.dwFlags = MOUSEEVENTF_MIDDLEUP
            else:
                mi.dwFlags = MOUSEEVENTF_XUP
                mi.mouseData = XBUTTON1 if self.code == 0x05 else XBUTTON2
            inp = INPUT(INPUT_MOUSE, INPUTUNION(mi=mi))
            _send_input(inp)
        else:
            ki = KBDINPUT(self.code, 0, KEYEVENTF_KEYUP, 0, INPUT_MARKER)
            inp = INPUT(INPUT_KEYBOARD, INPUTUNION(ki=ki))
            _send_input(inp)

# Friendly key names for display
VK_NAMES = {
    0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x10: "Shift",
    0x11: "Ctrl", 0x12: "Alt", 0x13: "Pause", 0x14: "CapsLock",
    0x1B: "Esc", 0x20: "Space", 0x21: "PageUp", 0x22: "PageDown",
    0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right",
    0x28: "Down", 0x2D: "Insert", 0x2E: "Delete", 0x2F: "Help",
    0x30: "0", 0x31: "1", 0x32: "2", 0x33: "3", 0x34: "4",
    0x35: "5", 0x36: "6", 0x37: "7", 0x38: "8", 0x39: "9",
    0x41: "A", 0x42: "B", 0x43: "C", 0x44: "D", 0x45: "E",
    0x46: "F", 0x47: "G", 0x48: "H", 0x49: "I", 0x4A: "J",
    0x4B: "K", 0x4C: "L", 0x4D: "M", 0x4E: "N", 0x4F: "O",
    0x50: "P", 0x51: "Q", 0x52: "R", 0x53: "S", 0x54: "T",
    0x55: "U", 0x56: "V", 0x57: "W", 0x58: "X", 0x59: "Y", 0x5A: "Z",
    0x70: "F1", 0x71: "F2", 0x72: "F3", 0x73: "F4", 0x74: "F5",
    0x75: "F6", 0x76: "F7", 0x77: "F8", 0x78: "F9", 0x79: "F10",
    0x7A: "F11", 0x7B: "F12", 0x90: "NumLock", 0x91: "ScrollLock",
}

def mouse_name(code):
    if code == VK_LBUTTON: return "Left Mouse"
    if code == VK_RBUTTON: return "Right Mouse"
    if code == VK_MBUTTON: return "Middle Mouse"
    if code == 0x05: return "X1 Mouse"
    if code == 0x06: return "X2 Mouse"
    return "Mouse %d" % code

def vk_name(code):
    return VK_NAMES.get(code, "Key 0x%02X" % code)

def make_item_for_vk(code):
    if code in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, 0x05, 0x06):
        return InputItem("mouse", code, mouse_name(code))
    return InputItem("key", code, vk_name(code))

DEFAULT_INPUT_IDS = (
    InputId("mouse", VK_LBUTTON), InputId("mouse", VK_RBUTTON),
    InputId("key", 0x51), InputId("key", 0x57), InputId("key", 0x45), InputId("key", 0x52),  # Q W E R
    InputId("key", 0x41), InputId("key", 0x53), InputId("key", 0x44), InputId("key", 0x46),  # A S D F
    InputId("key", 0x31), InputId("key", 0x32), InputId("key", 0x33), InputId("key", 0x34),  # 1 2 3 4
)
DEFAULT_CODES = [(input_id.type, input_id.code) for input_id in DEFAULT_INPUT_IDS]

# ---------------------------------------------------------------------------
# Config persistence
# ---------------------------------------------------------------------------
CONFIG_PATH = APP_DIRECTORY / "auto_clicker_config.json"


@dataclass
class AppConfig:
    items: list[InputItem]
    interval_ms: int = 100


def _item_name(input_type, code):
    return mouse_name(code) if input_type == "mouse" else vk_name(code)


def _valid_key_entry(raw):
    code = raw.get("code")
    return type(code) is int and 1 <= code <= 254


def _valid_mouse_entry(raw):
    code = raw.get("code")
    return type(code) is int and code in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, 0x05, 0x06)


def sanitize_items(raw_items):
    if not isinstance(raw_items, list):
        raw_items = []
    configured = [
        InputItem(
            raw["type"],
            raw["code"],
            _item_name(raw["type"], raw["code"]),
            raw["enabled"] if type(raw.get("enabled")) is bool else True,
        )
        for raw in (raw_items or [])
        if isinstance(raw, dict)
        and raw.get("type") in ("key", "mouse")
        and (raw.get("type") != "key" or _valid_key_entry(raw))
        and (raw.get("type") != "mouse" or _valid_mouse_entry(raw))
    ]
    unique_items = []
    seen_ids = set()
    for item in configured:
        if item.input_id in seen_ids:
            continue
        seen_ids.add(item.input_id)
        unique_items.append(item)
    configured = unique_items
    configured_by_id = {item.input_id: item for item in configured}
    default_ids = set(DEFAULT_INPUT_IDS)
    items = []
    for input_id in DEFAULT_INPUT_IDS:
        item = configured_by_id.get(input_id)
        if item is None:
            item = InputItem(
                input_id.type,
                input_id.code,
                _item_name(input_id.type, input_id.code),
            )
        item.is_default = True
        items.append(item)
    items.extend(item for item in configured if item.input_id not in default_ids)
    return items


def _sanitize_interval(value):
    if type(value) is int and 1 <= value <= 60000:
        return value
    return 100


def _serialized_items(items):
    return [
        {
            "type": item.type,
            "code": item.code,
            "name": _item_name(item.type, item.code),
            "enabled": item.enabled,
        }
        for item in items
    ]


def load_config(path=CONFIG_PATH, logger=None):
    logger = logger or LOGGER
    source_path = Path(path)
    data = {}
    try:
        with source_path.open("r", encoding="utf-8") as config_file:
            data = json.load(config_file)
    except FileNotFoundError:
        log_event(
            logger,
            logging.INFO,
            action="чтение конфигурации",
            reason=f"файл {source_path} ещё не создан",
            result="использованы безопасные значения по умолчанию",
            next_step="сохранить конфигурацию при первом изменении",
        )
    except Exception as error:
        log_event(
            logger,
            logging.ERROR,
            action="чтение конфигурации",
            reason=f"{type(error).__name__}: {error}",
            result="повреждённые данные не применены; интерфейс продолжает работу",
            next_step="исправить или удалить JSON-файл конфигурации",
            exc_info=True,
        )
    if not isinstance(data, dict):
        data = {}
    config = AppConfig(
        items=sanitize_items(data.get("items")),
        interval_ms=_sanitize_interval(data.get("interval_ms", 100)),
    )
    if source_path.exists() and (
        data.get("items") != _serialized_items(config.items)
        or data.get("interval_ms", 100) != config.interval_ms
    ):
        log_event(
            logger,
            logging.WARNING,
            action="восстановление конфигурации",
            reason="файл содержит пропущенные, устаревшие или недопустимые значения",
            result="в памяти восстановлены стандартные элементы и допустимый интервал",
            next_step="записать нормализованную конфигурацию при следующем изменении",
        )
    return config


def save_config(path, state=None, logger=None):
    logger = logger or LOGGER
    if state is None:
        state = path
        path = CONFIG_PATH
    temp_path = None
    try:
        data = {
            "items": _serialized_items(state.items),
            "interval_ms": state.interval_ms,
        }
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        target_path = Path(path)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            temp_file.write(payload)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_path, target_path)
        temp_path = None
        return True
    except Exception as error:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass
        log_event(
            logger,
            logging.ERROR,
            action="сохранение конфигурации",
            reason=f"{type(error).__name__}: {error}",
            result="старый файл сохранён; текущий интерфейс продолжает работу",
            next_step="проверить права записи и свободное место рядом с программой",
            exc_info=True,
        )
        return False

# ---------------------------------------------------------------------------
# Core engine
# ---------------------------------------------------------------------------
def is_own_process_foreground():
    window = user32.GetForegroundWindow()
    if not window:
        return False
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(process_id))
    return process_id.value == os.getpid()


def invoke_callback(callback, *args):
    callback(*args)


class Engine:
    def __init__(
        self,
        config_path=CONFIG_PATH,
        sender=None,
        clock=time.monotonic,
        own_window_active=is_own_process_foreground,
        callback_scheduler=None,
        logger=None,
    ):
        self.logger = logger or LOGGER
        config = load_config(config_path, logger=self.logger)
        self.items = config.items
        self.by_id = {item.input_id: item for item in self.items}
        self.interval_ms = config.interval_ms
        self.sender = (
            sender if sender is not None else WinInputSender(logger=self.logger)
        )
        self.clock = clock
        self.own_window_active = own_window_active
        self.callback_scheduler = (
            callback_scheduler
            if callback_scheduler is not None
            else invoke_callback
        )
        self.running = False
        self.capture_mode = False
        self.fatal_error = None
        self.lock = threading.RLock()
        self._tick_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread = None
        self.kb_hook = None
        self.ms_hook = None
        self.kb_proc = None
        self.ms_proc = None
        self.on_capture = None
        self.on_state = None
        self.on_fatal_error = None
        self._pending_fatal_error = None

    # -- hooks -------------------------------------------------------------
    def _install_hooks(self):
        @HOOKPROC
        def kb_proc(ncode, wparam, lparam):
            return self._kb_callback(ncode, wparam, lparam)
        @HOOKPROC
        def ms_proc(ncode, wparam, lparam):
            return self._ms_callback(ncode, wparam, lparam)
        self.kb_proc = kb_proc
        self.ms_proc = ms_proc
        module_handle = kernel32.GetModuleHandleW(None)
        self.kb_hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            kb_proc,
            module_handle,
            0,
        )
        if not self.kb_hook:
            raise ctypes.WinError(ctypes.get_last_error())

        self.ms_hook = user32.SetWindowsHookExW(
            WH_MOUSE_LL,
            ms_proc,
            module_handle,
            0,
        )
        if not self.ms_hook:
            win_error = ctypes.get_last_error()
            if user32.UnhookWindowsHookEx(self.kb_hook):
                self.kb_hook = None
            self.ms_hook = None
            raise ctypes.WinError(win_error)

    def _remove_hooks(self):
        failures = []
        if self.kb_hook:
            keyboard_handle = self.kb_hook
            if user32.UnhookWindowsHookEx(keyboard_handle):
                self.kb_hook = None
            else:
                failures.append(
                    ("keyboard", keyboard_handle, ctypes.get_last_error())
                )
        if self.ms_hook:
            mouse_handle = self.ms_hook
            if user32.UnhookWindowsHookEx(mouse_handle):
                self.ms_hook = None
            else:
                failures.append(("mouse", mouse_handle, ctypes.get_last_error()))
        if failures:
            details = "; ".join(
                f"{kind} handle={handle}, Windows error={win_error}"
                for kind, handle, win_error in failures
            )
            raise OSError(f"Не удалось снять Windows hooks: {details}")

    def _send_reserved_pulse(self, input_id, generation):
        delivered = False
        try:
            self.sender.pulse_while_held(input_id)
            delivered = True
        except Exception as error:
            if not isinstance(error, InputDeliveryError):
                error = InputDeliveryError(
                    action="отправка импульса удержания UP+DOWN",
                    reason=f"{type(error).__name__}: {error}",
                    expected=2,
                    sent=0,
                    win_error=ctypes.get_last_error(),
                    result="ввод не доставлен",
                    next_step=(
                        "остановить генерацию и проверить поддержку клавиши"
                    ),
                )
            self._handle_fatal_delivery_error(error)
            return False
        finally:
            with self.lock:
                item = self.by_id.get(input_id)
                if (
                    item is not None
                    and item._reserved_generation == generation
                ):
                    item._reserved_generation = None
        if not delivered:
            return False

        with self.lock:
            item = self.by_id.get(input_id)
            hold_is_still_current = bool(
                item is not None
                and item.down
                and item._generation == generation
            )
        if hold_is_still_current:
            return True
        return self._reconcile_physical_state(
            input_id,
            synthetic_down=True,
        )

    def _reconcile_physical_state(self, input_id, synthetic_down):
        """После гонки release привести синтетическое состояние к физическому."""
        while True:
            with self.lock:
                item = self.by_id.get(input_id)
                target_down = bool(item is not None and item.down)
                target_generation = item._generation if item is not None else None
            if target_down != synthetic_down:
                try:
                    if target_down:
                        self.sender.press(input_id)
                    else:
                        self.sender.release(input_id)
                except Exception as error:
                    if not isinstance(error, InputDeliveryError):
                        error = InputDeliveryError(
                            action="сверка синтетического и физического состояния",
                            reason=f"{type(error).__name__}: {error}",
                            expected=1,
                            sent=0,
                            win_error=ctypes.get_last_error(),
                            result="состояние ввода не восстановлено",
                            next_step=(
                                "остановить генерацию и выполнить аварийное освобождение"
                            ),
                        )
                    self._handle_fatal_delivery_error(error)
                    return False
                synthetic_down = target_down

            with self.lock:
                item = self.by_id.get(input_id)
                current_down = bool(item is not None and item.down)
                current_generation = (
                    item._generation if item is not None else None
                )
                if (
                    current_down == target_down
                    and current_generation == target_generation
                ):
                    return True

    def _schedule_pending_callbacks(self):
        with self.lock:
            error = self._pending_fatal_error
            callback = self.on_fatal_error
            if error is None or callback is None:
                return
            self._pending_fatal_error = None
        try:
            self.callback_scheduler(callback, error)
        except Exception:
            logging.getLogger(__name__).exception(
                "Не удалось запланировать уведомление о фатальной ошибке"
            )

    def _reserve_due_pulses_locked(self, now):
        if (
            not self.running
            or self.capture_mode
            or self.fatal_error is not None
            or self.own_window_active()
        ):
            return []
        interval = self.interval_ms / 1000.0
        reserved = []
        for item in self.items:
            due = (
                item._last_click is None
                or now >= item._last_click + interval
            )
            if (
                item.enabled
                and item.down
                and item._reserved_generation is None
                and due
            ):
                item._reserved_generation = item._generation
                item._last_click = now
                reserved.append((item.input_id, item._generation))
        return reserved

    def _reserved_pulse_is_valid_locked(self, input_id, generation):
        item = self.by_id.get(input_id)
        return bool(
            item is not None
            and self.running
            and not self.capture_mode
            and self.fatal_error is None
            and item.enabled
            and item.down
            and item._generation == generation
            and item._reserved_generation == generation
            and not self.own_window_active()
        )

    def set_running(self, running):
        with self.lock:
            if running and self.fatal_error is not None:
                return False
            self.running = bool(running)
            if self.running:
                for item in self.items:
                    if item.enabled and item.down:
                        item._last_click = None
            else:
                for item in self.items:
                    item._reserved_generation = None
            self.wake_event.set()
        self._schedule_pending_callbacks()
        if self.on_state:
            self.on_state()
        return self.running == bool(running)

    def handle_down(self, input_id, injected=False):
        if injected:
            return
        with self.lock:
            if self.capture_mode:
                capture = True
            else:
                capture = False
                item = self.by_id.get(input_id)
                if item is None or item.down:
                    return
                item.down = True
                item._generation += 1
                item._last_click = None
                self.wake_event.set()
        if capture:
            self._capture(input_id)
        self._schedule_pending_callbacks()

    def handle_up(self, input_id, injected=False):
        if injected:
            return
        with self.lock:
            item = self.by_id.get(input_id)
            if item is not None and item.down:
                item.down = False
                item._generation += 1
                item._last_click = None
                item._reserved_generation = None
            self.wake_event.set()

    def tick(self, now=None):
        with self._tick_lock:
            with self.lock:
                if now is None:
                    now = self.clock()
                reserved = self._reserve_due_pulses_locked(now)
            for input_id, generation in reserved:
                with self.lock:
                    if not self._reserved_pulse_is_valid_locked(
                        input_id,
                        generation,
                    ):
                        item = self.by_id.get(input_id)
                        if (
                            item is not None
                            and item._reserved_generation == generation
                        ):
                            item._reserved_generation = None
                        continue
                if not self._send_reserved_pulse(input_id, generation):
                    break
        self._schedule_pending_callbacks()

    def _handle_fatal_delivery_error(self, error):
        with self.lock:
            if self.fatal_error is not None:
                return
            self.running = False
            self.fatal_error = error
            self._pending_fatal_error = error
            emergency_ids = [
                InputId("mouse", code)
                for code in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, 0x05, 0x06)
            ]
            emergency_ids.extend(
                item.input_id for item in self.items if item.type == "key"
            )
            for item in self.items:
                item._reserved_generation = None
            self.wake_event.set()
        for input_id in emergency_ids:
            try:
                self.sender.release(input_id)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Аварийное освобождение не доставлено: %s", input_id
                )

    # Совместимые точки входа для текущего UI и существующих тестов.
    def _key_down(self, vk):
        self.handle_down(InputId("key", vk), injected=False)

    def _key_up(self, vk):
        self.handle_up(InputId("key", vk), injected=False)

    def _mouse_down(self, btn_code):
        self.handle_down(InputId("mouse", btn_code), injected=False)

    def _mouse_up(self, btn_code):
        self.handle_up(InputId("mouse", btn_code), injected=False)

    def _capture(self, input_id, typ=None):
        if not isinstance(input_id, InputId):
            input_id = InputId(typ, input_id)
        with self.lock:
            self.capture_mode = False
            self.add_item(input_id.code, input_id.type)
            self.wake_event.set()
        if self.on_capture:
            self.callback_scheduler(self.on_capture, input_id)

    def _kb_callback(self, ncode, wparam, lparam):
        if ncode >= 0:
            try:
                event = ctypes.cast(
                    lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)
                ).contents
                injected = bool(
                    event.flags & LLKHF_INJECTED
                    or event.dwExtraInfo == INPUT_MARKER
                )
                input_id = InputId("key", event.vkCode)
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    self.handle_down(input_id, injected=injected)
                elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                    self.handle_up(input_id, injected=injected)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Не удалось обработать событие клавиатурного hook"
                )
        return user32.CallNextHookEx(self.kb_hook, ncode, wparam, lparam)

    def _ms_callback(self, ncode, wparam, lparam):
        if ncode >= 0:
            try:
                event = ctypes.cast(
                    lparam, ctypes.POINTER(MSLLHOOKSTRUCT)
                ).contents
                injected = bool(
                    event.flags & LLMHF_INJECTED
                    or event.dwExtraInfo == INPUT_MARKER
                )
                direct_buttons = {
                    WM_LBUTTONDOWN: VK_LBUTTON,
                    WM_LBUTTONUP: VK_LBUTTON,
                    WM_RBUTTONDOWN: VK_RBUTTON,
                    WM_RBUTTONUP: VK_RBUTTON,
                    WM_MBUTTONDOWN: VK_MBUTTON,
                    WM_MBUTTONUP: VK_MBUTTON,
                }
                button = direct_buttons.get(wparam)
                if wparam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
                    xbutton = (event.mouseData >> 16) & 0xFFFF
                    button = {XBUTTON1: 0x05, XBUTTON2: 0x06}.get(xbutton)
                if button is not None:
                    input_id = InputId("mouse", button)
                    if wparam in (
                        WM_LBUTTONDOWN,
                        WM_RBUTTONDOWN,
                        WM_MBUTTONDOWN,
                        WM_XBUTTONDOWN,
                    ):
                        self.handle_down(input_id, injected=injected)
                    else:
                        self.handle_up(input_id, injected=injected)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Не удалось обработать событие мышиного hook"
                )
        return user32.CallNextHookEx(self.ms_hook, ncode, wparam, lparam)

    def toggle_running(self):
        return self.set_running(not self.running)

    def add_item(self, code, typ):
        with self.lock:
            input_id = InputId(typ, code)
            existing = self.by_id.get(input_id)
            if existing is not None:
                existing.enabled = True
                return existing
            item = InputItem(typ, code, _item_name(typ, code))
            item.enabled = True
            self.items.append(item)
            self.by_id[input_id] = item
            return item

    def set_capture(self, on):
        with self.lock:
            self.capture_mode = on
            self.wake_event.set()

    def remove_item(self, input_id):
        with self.lock:
            if not isinstance(input_id, InputId):
                matches = [item for item in self.items if item.code == input_id]
                if len(matches) != 1:
                    return False
                input_id = matches[0].input_id
            item = self.by_id.get(input_id)
            if item is None or item.is_default:
                return False
            self.items = [current for current in self.items if current is not item]
            self.by_id.pop(input_id)
            return True

    # -- worker loop ------------------------------------------------------
    def _worker(self):
        while not self.stop_event.is_set():
            self.wake_event.clear()
            self.tick()
            with self.lock:
                wait_seconds = min(
                    max(self.interval_ms / 1000.0, 0.001), 0.05
                )
            self.wake_event.wait(wait_seconds)

    def start_worker(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._worker, daemon=True)
            self.thread.start()

    def start(self):
        with self.lock:
            if self.kb_hook and self.ms_hook:
                return
            if self.kb_hook or self.ms_hook:
                raise RuntimeError(
                    "Нельзя повторно запустить движок с частично установленными hooks"
                )
            self._install_hooks()
            self.start_worker()

    def shutdown(self):
        self.set_running(False)
        self.stop_event.set()
        self.wake_event.set()
        thread = self.thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._remove_hooks()

# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
class App:
    CAPTURE_TIMEOUT_MS = 10_000
    UI_QUEUE_POLL_MS = 20
    DEFAULT_HINT = "Удерживайте включённую клавишу или кнопку для повторов."

    def __init__(
        self,
        root,
        *,
        engine=None,
        config_path=CONFIG_PATH,
        dialogs=messagebox,
        logger=None,
    ):
        self.root = root
        self.config_path = Path(config_path)
        self.dialogs = dialogs
        self.logger = logger or LOGGER
        self._closing = False
        self._ui_queue = queue.SimpleQueue()
        self._ui_after_id = None
        self._capture_after_id = None
        self.hooks_ready = False
        self.engine = engine or Engine(
            config_path=self.config_path,
            callback_scheduler=self.schedule_ui_callback,
            logger=self.logger,
        )
        self.engine.callback_scheduler = self.schedule_ui_callback
        self.engine.on_capture = self.on_capture
        self.engine.on_state = self.refresh_status
        self.engine.on_fatal_error = self.on_fatal_error

        root.title("Auto Clicker")
        root.geometry("520x560")
        try:
            root.iconbitmap()  # no-op if none
        except Exception:
            pass

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass

        # Status bar
        self.status_var = tk.StringVar(value="STOPPED")
        self.status_lbl = ttk.Label(root, textvariable=self.status_var, font=("Segoe UI", 11, "bold"))
        self.status_lbl.pack(pady=(8, 0))
        self.hint_var = tk.StringVar(value=self.DEFAULT_HINT)
        ttk.Label(root, textvariable=self.hint_var, foreground="#555").pack()

        # Interval
        frm = ttk.Frame(root)
        frm.pack(fill="x", padx=12, pady=6)
        ttk.Label(frm, text="Click interval (ms):").pack(side="left")
        self.interval_var = tk.StringVar(value=str(self.engine.interval_ms))
        self.last_valid_interval = self.engine.interval_ms
        self.interval_ent = ttk.Entry(frm, textvariable=self.interval_var, width=8)
        self.interval_ent.pack(side="left", padx=6)
        self.interval_ent.bind("<MouseWheel>", self.on_wheel)
        self.interval_ent.bind("<Return>", self.on_interval_change)
        self.interval_ent.bind("<FocusOut>", self.on_interval_change)
        ttk.Label(frm, text="(scroll here to adjust)").pack(side="left", padx=4)

        # Buttons
        bf = ttk.Frame(root)
        bf.pack(fill="x", padx=12, pady=4)
        self.start_btn = ttk.Button(bf, text="START", command=self.toggle)
        self.start_btn.pack(side="left", padx=4)
        self.capture_btn = ttk.Button(bf, text="Add button", command=self.begin_capture)
        self.capture_btn.pack(side="left", padx=4)
        ttk.Button(bf, text="All ON", command=lambda: self.set_all(True)).pack(side="left", padx=4)
        ttk.Button(bf, text="All OFF", command=lambda: self.set_all(False)).pack(side="left", padx=4)

        # List
        ttk.Label(root, text="Tick = enable auto-click for that input:").pack(anchor="w", padx=12)
        list_frame = ttk.Frame(root)
        list_frame.pack(fill="both", expand=True, padx=12, pady=4)
        self.canvas = tk.Canvas(list_frame)
        self.scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))

        self.row_vars = {}  # InputId -> BooleanVar
        self.remove_buttons = {}  # только пользовательские элементы
        self.build_list()
        self.refresh_status()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._schedule_ui_poll()
        log_event(
            self.logger,
            logging.INFO,
            action="запуск программы",
            reason="пользователь открыл интерфейс",
            result="элементы управления созданы",
            next_step="установить глобальные hooks",
        )
        self._start_engine_once()

    def _start_engine_once(self):
        try:
            self.engine.start()
        except Exception as error:
            self.hooks_ready = False
            self.start_btn.state(["disabled"])
            self.capture_btn.state(["disabled"])
            log_event(
                self.logger,
                logging.ERROR,
                action="установка hooks",
                reason=f"{type(error).__name__}: {error}",
                result="повторы и захват заблокированы; интерфейс открыт",
                next_step="перезапустить программу и проверить права Windows",
                exc_info=True,
            )
            self.dialogs.showerror(
                "Ошибка запуска",
                "Не удалось подключить глобальный ввод Windows. "
                "Кнопки Start и Add отключены. Перезапустите программу; "
                "если ошибка повторится, проверьте журнал auto_clicker.log.",
            )
            return
        self.hooks_ready = True
        self.start_btn.state(["!disabled"])
        self.capture_btn.state(["!disabled"])
        log_event(
            self.logger,
            logging.INFO,
            action="установка hooks",
            reason="интерфейс готов принимать глобальный ввод",
            result="keyboard и mouse hooks установлены один раз",
            next_step="ожидать Start или Add button",
        )

    def schedule_ui_callback(self, callback, *args):
        if not self._closing:
            self._ui_queue.put((callback, args))

    def _schedule_ui_poll(self):
        if not self._closing and self._ui_after_id is None:
            self._ui_after_id = self.root.after(
                self.UI_QUEUE_POLL_MS,
                self._poll_ui_queue,
            )

    def _poll_ui_queue(self):
        self._ui_after_id = None
        self._drain_ui_queue()
        self._schedule_ui_poll()

    def _drain_ui_queue(self):
        while True:
            try:
                callback, args = self._ui_queue.get_nowait()
            except queue.Empty:
                return
            try:
                callback(*args)
            except Exception as error:
                log_event(
                    self.logger,
                    logging.ERROR,
                    action="выполнение UI callback",
                    reason=f"{type(error).__name__}: {error}",
                    result="один callback пропущен; интерфейс продолжает работу",
                    next_step="проверить auto_clicker.log",
                    exc_info=True,
                )

    def build_list(self):
        for child in list(self.inner.children.values()):
            child.destroy()
        self.row_vars.clear()
        if not hasattr(self, "remove_buttons"):
            self.remove_buttons = {}
        self.remove_buttons.clear()
        for it in self.engine.items:
            var = tk.BooleanVar(value=it.enabled)
            self.row_vars[it.input_id] = var
            row = ttk.Frame(self.inner)
            row.pack(fill="x", padx=2, pady=1)
            cb = ttk.Checkbutton(row, text=it.name, variable=var,
                                 command=lambda i=it.input_id, v=var: self.on_toggle(i, v))
            cb.pack(side="left")
            if not it.is_default:
                remove_button = ttk.Button(
                    row,
                    text="x",
                    width=3,
                    command=lambda i=it.input_id: self.on_remove(i),
                )
                remove_button.pack(side="right")
                self.remove_buttons[it.input_id] = remove_button

    def refresh_list(self, *_args):
        self.build_list()

    def _persist(self):
        return save_config(
            getattr(self, "config_path", CONFIG_PATH),
            self.engine,
            logger=getattr(self, "logger", LOGGER),
        )

    def on_toggle(self, input_id, var):
        with self.engine.lock:
            it = self.engine.by_id.get(input_id)
            if it:
                it.enabled = var.get()
        self._persist()

    def on_remove(self, input_id):
        removed = self.engine.remove_item(input_id)
        self.build_list()
        self._persist()
        return removed

    def set_all(self, val):
        with self.engine.lock:
            for it in self.engine.items:
                it.enabled = val
                if it.input_id in self.row_vars:
                    self.row_vars[it.input_id].set(val)
        self._persist()

    def toggle(self):
        target = not self.engine.running
        changed = self.engine.set_running(target)
        self.refresh_status()
        action = "Start" if target else "Stop"
        log_event(
            self.logger,
            logging.INFO if changed else logging.ERROR,
            action=action,
            reason="пользователь нажал видимую кнопку",
            result=(
                "повторы запущены" if target and changed
                else "повторы остановлены" if changed
                else "состояние не изменено"
            ),
            next_step=(
                "удерживать включённый input" if target and changed
                else "устранить фатальную ошибку и перезапустить программу"
                if target
                else "ожидать Start"
            ),
        )

    def refresh_status(self):
        if self.engine.running:
            self.status_var.set("RUNNING")
            self.status_lbl.configure(foreground="#137333")
            self.start_btn.configure(text="STOP")
        else:
            self.status_var.set("STOPPED")
            self.status_lbl.configure(foreground="#b3261e")
            self.start_btn.configure(text="START")
        if self.engine.fatal_error is not None or not self.hooks_ready:
            self.start_btn.state(["disabled"])
        else:
            self.start_btn.state(["!disabled"])

    def begin_capture(self):
        if not self.hooks_ready or self._closing:
            return
        self.engine.set_capture(True)
        self.hint_var.set("Press the key / mouse button you want to add...")
        self.capture_btn.configure(text="Capturing...")
        self.capture_btn.state(["disabled"])
        if self._capture_after_id is not None:
            self.root.after_cancel(self._capture_after_id)
        self._capture_after_id = self.root.after(
            self.CAPTURE_TIMEOUT_MS,
            self.end_capture_if_idle,
        )
        log_event(
            self.logger,
            logging.INFO,
            action="захват input",
            reason="пользователь нажал Add button",
            result="ожидание физической клавиши или кнопки мыши начато",
            next_step="завершить захват в течение 10 секунд",
        )

    def _restore_capture_controls(self):
        if self._capture_after_id is not None:
            try:
                self.root.after_cancel(self._capture_after_id)
            except tk.TclError:
                pass
            self._capture_after_id = None
        self.hint_var.set(self.DEFAULT_HINT)
        self.capture_btn.configure(text="Add button")
        if self.hooks_ready:
            self.capture_btn.state(["!disabled"])

    def end_capture_if_idle(self):
        self._capture_after_id = None
        if self.engine.capture_mode:
            self.engine.set_capture(False)
            log_event(
                self.logger,
                logging.INFO,
                action="захват input",
                reason="за 10 секунд не получен физический input",
                result="режим захвата выключен без изменений",
                next_step="при необходимости снова нажать Add button",
            )
        self._restore_capture_controls()

    def on_capture(self, input_id):
        self.build_list()
        self._restore_capture_controls()
        saved = self._persist()
        log_event(
            self.logger,
            logging.INFO if saved else logging.ERROR,
            action="завершение захвата",
            reason=f"получен {input_id.type}:{input_id.code}",
            result=(
                "input включён, строка обновлена и конфигурация сохранена"
                if saved
                else "input включён и строка обновлена, но файл не сохранён"
            ),
            next_step=(
                "удерживать добавленный input после Start"
                if saved
                else "проверить права записи по сообщению журнала"
            ),
        )

    def on_wheel(self, event):
        try:
            cur = int(self.interval_var.get())
            if not 1 <= cur <= 60000:
                raise ValueError
        except (TypeError, ValueError):
            cur = self.last_valid_interval
        delta = -1 if getattr(event, "delta", 0) > 0 else 1
        step = 10 if event.state & 0x0004 else 1  # Ctrl = x10
        new = min(60000, max(1, cur + delta * step))
        self.interval_var.set(str(new))
        self._apply_interval(new)
        self._persist()

    def on_interval_change(self, event=None):
        try:
            v = int(self.interval_var.get())
            if not 1 <= v <= 60000:
                raise ValueError
        except (TypeError, ValueError):
            self.interval_var.set(str(self.last_valid_interval))
            return
        self.interval_var.set(str(v))
        self._apply_interval(v)
        self._persist()

    def _apply_interval(self, value):
        with self.engine.lock:
            self.engine.interval_ms = value
            self.last_valid_interval = value
            self.engine.wake_event.set()

    def on_fatal_error(self, error):
        self.refresh_status()
        self.start_btn.state(["disabled"])
        log_event(
            self.logger,
            logging.ERROR,
            action="SendInput fatal",
            reason=str(error),
            result="повторы аварийно остановлены и Start заблокирован",
            next_step="закрыть программу, проверить журнал и запустить заново",
        )
        self.dialogs.showerror(
            "Автокликер остановлен",
            "Windows не приняла сгенерированный ввод. Повторы остановлены, "
            "чтобы не оставить клавишу зажатой. Закройте программу и проверьте "
            "auto_clicker.log перед повторным запуском.",
        )

    def on_close(self):
        if self._closing:
            return
        self._closing = True
        for after_id in (self._capture_after_id, self._ui_after_id):
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass
        shutdown_error = None
        try:
            self.engine.shutdown()
        except Exception as error:
            shutdown_error = error
            log_event(
                self.logger,
                logging.ERROR,
                action="shutdown",
                reason=f"{type(error).__name__}: {error}",
                result="часть ресурсов могла потребовать очистки Windows",
                next_step="завершить интерфейс и проверить журнал",
                exc_info=True,
            )
        save_succeeded = self._persist()
        if shutdown_error is not None:
            self.dialogs.showerror(
                "Ошибка завершения",
                "Не удалось корректно снять один из Windows hooks. "
                "Интерфейс будет закрыт; подробности записаны в auto_clicker.log.",
            )
        if shutdown_error is None and save_succeeded:
            result = "worker и hooks остановлены; конфигурация сохранена"
            next_step = "безопасно завершить процесс"
        elif shutdown_error is None:
            result = "worker и hooks остановлены; конфигурация не сохранена"
            next_step = "проверить права записи перед следующим запуском"
        elif save_succeeded:
            result = "hooks не сняты полностью; конфигурация сохранена"
            next_step = "завершить процесс и проверить журнал hooks"
        else:
            result = "hooks не сняты полностью; конфигурация не сохранена"
            next_step = "проверить журнал, hooks и права записи"
        log_event(
            self.logger,
            (
                logging.INFO
                if shutdown_error is None and save_succeeded
                else logging.ERROR
            ),
            action="shutdown",
            reason=(
                "пользователь закрыл окно; "
                f"shutdown={'error' if shutdown_error else 'ok'}; "
                f"save={'ok' if save_succeeded else 'error'}"
            ),
            result=result,
            next_step=next_step,
        )
        self.root.destroy()

# ---------------------------------------------------------------------------
# main / self-test
# ---------------------------------------------------------------------------
def selftest():
    """Проверить чистую логику, не создавая GUI и не отправляя ввод."""

    class RecordingSender:
        def __init__(self):
            self.clicks = []
            self.pulses = []
            self.releases = []

        def click(self, input_id):
            self.clicks.append(input_id)

        def pulse_while_held(self, input_id):
            self.pulses.append(input_id)

        def press(self, _input_id):
            pass

        def release(self, input_id):
            self.releases.append(input_id)

    try:
        expected_abi = {
            KBDLLHOOKSTRUCT: (
                24,
                {
                    "vkCode": 0,
                    "scanCode": 4,
                    "flags": 8,
                    "time": 12,
                    "dwExtraInfo": 16,
                },
            ),
            MSLLHOOKSTRUCT: (
                32,
                {
                    "pt": 0,
                    "mouseData": 8,
                    "flags": 12,
                    "time": 16,
                    "dwExtraInfo": 24,
                },
            ),
            KBDINPUT: (
                24,
                {
                    "wVk": 0,
                    "wScan": 2,
                    "dwFlags": 4,
                    "time": 8,
                    "dwExtraInfo": 16,
                },
            ),
            MOUSEINPUT: (
                32,
                {
                    "dx": 0,
                    "dy": 4,
                    "mouseData": 8,
                    "dwFlags": 12,
                    "time": 16,
                    "dwExtraInfo": 24,
                },
            ),
            INPUT: (40, {"type": 0, "union": 8}),
        }
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise RuntimeError("selftest поддерживает только x64 Windows")
        for structure, (expected_size, expected_offsets) in expected_abi.items():
            if ctypes.sizeof(structure) != expected_size:
                raise RuntimeError(f"неверный размер {structure.__name__}")
            actual_offsets = {
                name: getattr(structure, name).offset for name in expected_offsets
            }
            if actual_offsets != expected_offsets:
                raise RuntimeError(f"неверная ABI-разметка {structure.__name__}")

        sanitized = sanitize_items(
            [
                {"type": "key", "code": 0x51, "enabled": False},
                {"type": "key", "code": 0x51, "enabled": True},
                {"type": "mouse", "code": 0x07, "enabled": True},
            ]
        )
        sanitized_by_id = {item.input_id: item for item in sanitized}
        if not set(DEFAULT_INPUT_IDS).issubset(sanitized_by_id):
            raise RuntimeError("санитизация не восстановила стандартные элементы")
        if len([item for item in sanitized if item.input_id == InputId("key", 0x51)]) != 1:
            raise RuntimeError("санитизация не удалила дубликат Q")
        if sanitized_by_id[InputId("key", 0x51)].enabled:
            raise RuntimeError("санитизация не сохранила состояние первого Q")
        if InputId("mouse", 0x07) in sanitized_by_id:
            raise RuntimeError("санитизация приняла недопустимую кнопку мыши")

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "selftest-config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "items": [
                            {"type": "key", "code": 0x51, "enabled": True}
                        ],
                        "interval_ms": 10,
                    }
                ),
                encoding="utf-8",
            )
            sender = RecordingSender()
            now = [1.0]
            engine = Engine(
                config_path=config_path,
                sender=sender,
                clock=lambda: now[0],
                own_window_active=lambda: False,
            )
            q_input = InputId("key", 0x51)
            engine.set_running(True)
            engine.handle_down(q_input)
            if sender.pulses:
                raise RuntimeError("hook синхронно вызвал генерацию Q")
            engine.tick()
            if sender.pulses != [q_input]:
                raise RuntimeError("worker не создал немедленный импульс Q")
            now[0] = 1.011
            engine.tick()
            if sender.pulses != [q_input, q_input]:
                raise RuntimeError("движок не создал повтор Q по интервалу")
            engine.handle_up(q_input)
            now[0] = 2.0
            engine.tick()
            if sender.pulses != [q_input, q_input]:
                raise RuntimeError("движок продолжил повтор после отпускания Q")
    except Exception as error:
        print(f"selftest FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        return 1

    print("selftest OK")
    return 0

def main():
    if "--selftest" in sys.argv:
        return selftest()
    configure_logging()
    # Use a message pump so hooks receive events even when windowed.
    app = App(tk.Tk())
    app.root.mainloop()
    return 0

if __name__ == "__main__":
    sys.exit(main())
