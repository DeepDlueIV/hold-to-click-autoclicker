import ctypes
import unittest
from ctypes import wintypes
from dataclasses import FrozenInstanceError
from unittest import mock

import auto_clicker
from auto_clicker import Engine, kernel32
from tests.helpers import RecordingLogger, RecordingSendApi, SequencedSendApi


class SecondHookFailureApi:
    def __init__(self, unhook_result=True):
        self.install_results = iter((101, 0))
        self.unhooked = []
        self.unhook_result = unhook_result

    def SetWindowsHookExW(self, *_args):
        result = next(self.install_results)
        if not result:
            ctypes.set_last_error(5)
        return result

    def UnhookWindowsHookEx(self, handle):
        self.unhooked.append(handle)
        return self.unhook_result


class MappingUser32:
    def __init__(self, mapped_scan):
        self.mapped_scan = mapped_scan

    def MapVirtualKeyW(self, _code, map_type):
        if map_type != auto_clicker.MAPVK_VK_TO_VSC_EX:
            raise AssertionError(f"Неожиданный map type: {map_type}")
        return self.mapped_scan


class UnhookApi:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = []

    def UnhookWindowsHookEx(self, handle):
        self.calls.append(handle)
        succeeded, win_error = self.outcomes[handle]
        ctypes.set_last_error(win_error)
        return succeeded


class HookInstallationTests(unittest.TestCase):
    def test_keyboard_and_mouse_hooks_return_handles(self):
        engine = Engine()
        with mock.patch.object(
            auto_clicker,
            "_send_input",
            side_effect=AssertionError("Тест установки hooks не должен отправлять ввод"),
        ):
            try:
                engine._install_hooks()
                win_error = kernel32.GetLastError()
                self.assertTrue(
                    engine.kb_hook,
                    f"Клавиатурный hook равен 0, Windows error {win_error}",
                )
                self.assertTrue(
                    engine.ms_hook,
                    f"Мышиный hook равен 0, Windows error {win_error}",
                )
            finally:
                engine._remove_hooks()

    def test_second_hook_failure_removes_first_hook_and_raises(self):
        engine = Engine()
        fake_user32 = SecondHookFailureApi()

        with mock.patch.object(auto_clicker, "user32", fake_user32):
            with self.assertRaises(OSError):
                engine._install_hooks()

        self.assertEqual(fake_user32.unhooked, [101])
        self.assertIsNone(engine.kb_hook)
        self.assertIsNone(engine.ms_hook)

    def test_failed_rollback_keeps_first_hook_handle_for_retry(self):
        engine = Engine()
        fake_user32 = SecondHookFailureApi(unhook_result=False)

        with mock.patch.object(auto_clicker, "user32", fake_user32):
            with self.assertRaises(OSError):
                engine._install_hooks()

        self.assertEqual(fake_user32.unhooked, [101])
        self.assertEqual(engine.kb_hook, 101)
        self.assertIsNone(engine.ms_hook)


class HookRemovalTests(unittest.TestCase):
    def make_engine_with_hooks(self):
        engine = Engine()
        engine.kb_hook = 101
        engine.ms_hook = 202
        return engine

    def test_keyboard_unhook_failure_keeps_keyboard_handle(self):
        engine = self.make_engine_with_hooks()
        fake_user32 = UnhookApi({101: (False, 5), 202: (True, 0)})

        with mock.patch.object(auto_clicker, "user32", fake_user32):
            with self.assertRaises(OSError) as raised:
                engine._remove_hooks()

        self.assertEqual(fake_user32.calls, [101, 202])
        self.assertEqual(engine.kb_hook, 101)
        self.assertIsNone(engine.ms_hook)
        self.assertIn("keyboard", str(raised.exception))
        self.assertIn("Windows error=5", str(raised.exception))

    def test_mouse_unhook_failure_keeps_mouse_handle(self):
        engine = self.make_engine_with_hooks()
        fake_user32 = UnhookApi({101: (True, 0), 202: (False, 6)})

        with mock.patch.object(auto_clicker, "user32", fake_user32):
            with self.assertRaises(OSError) as raised:
                engine._remove_hooks()

        self.assertEqual(fake_user32.calls, [101, 202])
        self.assertIsNone(engine.kb_hook)
        self.assertEqual(engine.ms_hook, 202)
        self.assertIn("mouse", str(raised.exception))
        self.assertIn("Windows error=6", str(raised.exception))

    def test_both_unhook_failures_are_aggregated_for_retry(self):
        engine = self.make_engine_with_hooks()
        fake_user32 = UnhookApi({101: (False, 5), 202: (False, 6)})

        with mock.patch.object(auto_clicker, "user32", fake_user32):
            with self.assertRaises(OSError) as raised:
                engine._remove_hooks()

        self.assertEqual(fake_user32.calls, [101, 202])
        self.assertEqual(engine.kb_hook, 101)
        self.assertEqual(engine.ms_hook, 202)
        message = str(raised.exception)
        self.assertIn("keyboard handle=101, Windows error=5", message)
        self.assertIn("mouse handle=202, Windows error=6", message)


class WinApiAbiTests(unittest.TestCase):
    def test_x64_structure_sizes_and_offsets(self):
        self.assertEqual(ctypes.sizeof(ctypes.c_void_p), 8)
        expected_layouts = {
            auto_clicker.KBDLLHOOKSTRUCT: (
                24,
                {"vkCode": 0, "scanCode": 4, "flags": 8, "time": 12, "dwExtraInfo": 16},
            ),
            auto_clicker.MSLLHOOKSTRUCT: (
                32,
                {"pt": 0, "mouseData": 8, "flags": 12, "time": 16, "dwExtraInfo": 24},
            ),
            auto_clicker.KBDINPUT: (
                24,
                {"wVk": 0, "wScan": 2, "dwFlags": 4, "time": 8, "dwExtraInfo": 16},
            ),
            auto_clicker.MOUSEINPUT: (
                32,
                {"dx": 0, "dy": 4, "mouseData": 8, "dwFlags": 12, "time": 16, "dwExtraInfo": 24},
            ),
            auto_clicker.INPUT: (40, {"type": 0, "union": 8}),
        }

        for structure, (expected_size, expected_offsets) in expected_layouts.items():
            with self.subTest(structure=structure.__name__):
                self.assertEqual(ctypes.sizeof(structure), expected_size)
                actual_offsets = {
                    name: getattr(structure, name).offset
                    for name in expected_offsets
                }
                self.assertEqual(actual_offsets, expected_offsets)

    def test_hook_proc_uses_pointer_sized_lresult(self):
        self.assertIs(auto_clicker.LRESULT, ctypes.c_ssize_t)
        self.assertIs(auto_clicker.ULONG_PTR, ctypes.c_size_t)
        self.assertIs(auto_clicker.HOOKPROC._restype_, ctypes.c_ssize_t)
        self.assertEqual(
            auto_clicker.HOOKPROC._argtypes_,
            (ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM),
        )

    def test_winapi_function_prototypes(self):
        prototypes = (
            (
                auto_clicker.kernel32.GetModuleHandleW,
                [wintypes.LPCWSTR],
                wintypes.HMODULE,
            ),
            (
                auto_clicker.user32.SetWindowsHookExW,
                [ctypes.c_int, auto_clicker.HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD],
                wintypes.HHOOK,
            ),
            (
                auto_clicker.user32.UnhookWindowsHookEx,
                [wintypes.HHOOK],
                wintypes.BOOL,
            ),
            (
                auto_clicker.user32.CallNextHookEx,
                [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM],
                auto_clicker.LRESULT,
            ),
            (
                auto_clicker.user32.SendInput,
                [wintypes.UINT, ctypes.POINTER(auto_clicker.INPUT), ctypes.c_int],
                wintypes.UINT,
            ),
            (
                auto_clicker.user32.MapVirtualKeyW,
                [wintypes.UINT, wintypes.UINT],
                wintypes.UINT,
            ),
            (auto_clicker.user32.GetForegroundWindow, [], wintypes.HWND),
            (
                auto_clicker.user32.GetWindowThreadProcessId,
                [wintypes.HWND, wintypes.LPDWORD],
                wintypes.DWORD,
            ),
        )

        for function, expected_args, expected_result in prototypes:
            with self.subTest(function=function.__name__):
                self.assertEqual(function.argtypes, expected_args)
                self.assertIs(function.restype, expected_result)


class InputBoundaryTests(unittest.TestCase):
    def test_input_id_is_an_immutable_value(self):
        self.assertTrue(hasattr(auto_clicker, "InputId"))
        input_id = auto_clicker.InputId("key", 0x51)
        self.assertEqual(input_id, auto_clicker.InputId("key", 0x51))
        with self.assertRaises(FrozenInstanceError):
            input_id.code = 0x57

    def test_q_click_is_scan_code_down_then_up(self):
        self.assertTrue(hasattr(auto_clicker, "WinInputSender"))
        send_api = RecordingSendApi()
        sender = auto_clicker.WinInputSender(send_api=send_api)

        sender.click(auto_clicker.InputId("key", 0x51))

        self.assertEqual(len(send_api.calls), 1)
        self.assertEqual(
            send_api.call_args,
            [{"count": 2, "struct_size": ctypes.sizeof(auto_clicker.INPUT)}],
        )
        down, up = send_api.calls[0]
        self.assertEqual(down["wVk"], 0)
        self.assertNotEqual(down["wScan"], 0)
        self.assertEqual(down["wScan"], up["wScan"])
        self.assertEqual(down["flags"], auto_clicker.KEYEVENTF_SCANCODE)
        self.assertEqual(
            up["flags"],
            auto_clicker.KEYEVENTF_SCANCODE | auto_clicker.KEYEVENTF_KEYUP,
        )
        self.assertEqual(down["extra"], auto_clicker.INPUT_MARKER)
        self.assertEqual(up["extra"], auto_clicker.INPUT_MARKER)

    def test_right_arrow_click_sets_extended_key_flag(self):
        send_api = RecordingSendApi()
        sender = auto_clicker.WinInputSender(send_api=send_api)

        sender.click(auto_clicker.InputId("key", 0x27))

        down, up = send_api.calls[0]
        self.assertTrue(down["flags"] & auto_clicker.KEYEVENTF_EXTENDEDKEY)
        self.assertTrue(up["flags"] & auto_clicker.KEYEVENTF_EXTENDEDKEY)

    def test_q_held_pulse_is_scan_code_up_then_down(self):
        send_api = RecordingSendApi()
        sender = auto_clicker.WinInputSender(send_api=send_api)

        sender.pulse_while_held(auto_clicker.InputId("key", 0x51))

        self.assertEqual(
            send_api.call_args,
            [{"count": 2, "struct_size": ctypes.sizeof(auto_clicker.INPUT)}],
        )
        up, down = send_api.calls[0]
        self.assertEqual(up["wScan"], down["wScan"])
        self.assertEqual(
            up["flags"],
            auto_clicker.KEYEVENTF_SCANCODE | auto_clicker.KEYEVENTF_KEYUP,
        )
        self.assertEqual(down["flags"], auto_clicker.KEYEVENTF_SCANCODE)
        self.assertEqual(up["extra"], auto_clicker.INPUT_MARKER)
        self.assertEqual(down["extra"], auto_clicker.INPUT_MARKER)

    def test_q_press_is_one_scan_code_down(self):
        send_api = RecordingSendApi()
        sender = auto_clicker.WinInputSender(send_api=send_api)

        sender.press(auto_clicker.InputId("key", 0x51))

        self.assertEqual(
            send_api.call_args,
            [{"count": 1, "struct_size": ctypes.sizeof(auto_clicker.INPUT)}],
        )
        (down,) = send_api.calls[0]
        self.assertEqual(down["flags"], auto_clicker.KEYEVENTF_SCANCODE)
        self.assertEqual(down["extra"], auto_clicker.INPUT_MARKER)

    def test_left_mouse_held_pulse_is_up_then_down(self):
        send_api = RecordingSendApi()
        sender = auto_clicker.WinInputSender(send_api=send_api)

        sender.pulse_while_held(
            auto_clicker.InputId("mouse", auto_clicker.VK_LBUTTON)
        )

        up, down = send_api.calls[0]
        self.assertEqual(
            (up["flags"], down["flags"]),
            (auto_clicker.MOUSEEVENTF_LEFTUP, auto_clicker.MOUSEEVENTF_LEFTDOWN),
        )
        self.assertEqual(up["extra"], auto_clicker.INPUT_MARKER)
        self.assertEqual(down["extra"], auto_clicker.INPUT_MARKER)

    def test_unrepresentable_scan_codes_are_rejected_without_sending(self):
        for mapped_scan in (0, 0xE11D):
            with self.subTest(mapped_scan=hex(mapped_scan)):
                send_api = RecordingSendApi()
                sender = auto_clicker.WinInputSender(send_api=send_api)
                with mock.patch.object(
                    auto_clicker,
                    "user32",
                    MappingUser32(mapped_scan),
                ):
                    with self.assertRaises(ValueError):
                        sender.click(auto_clicker.InputId("key", 0x13))
                self.assertEqual(send_api.calls, [])

    def test_mouse_supports_exactly_five_buttons(self):
        cases = {
            0x01: (
                auto_clicker.MOUSEEVENTF_LEFTDOWN,
                auto_clicker.MOUSEEVENTF_LEFTUP,
                0,
            ),
            0x02: (
                auto_clicker.MOUSEEVENTF_RIGHTDOWN,
                auto_clicker.MOUSEEVENTF_RIGHTUP,
                0,
            ),
            0x04: (
                auto_clicker.MOUSEEVENTF_MIDDLEDOWN,
                auto_clicker.MOUSEEVENTF_MIDDLEUP,
                0,
            ),
            0x05: (
                auto_clicker.MOUSEEVENTF_XDOWN,
                auto_clicker.MOUSEEVENTF_XUP,
                auto_clicker.XBUTTON1,
            ),
            0x06: (
                auto_clicker.MOUSEEVENTF_XDOWN,
                auto_clicker.MOUSEEVENTF_XUP,
                auto_clicker.XBUTTON2,
            ),
        }

        for code, (down_flag, up_flag, mouse_data) in cases.items():
            with self.subTest(code=code):
                send_api = RecordingSendApi()
                sender = auto_clicker.WinInputSender(send_api=send_api)
                try:
                    sender.click(auto_clicker.InputId("mouse", code))
                except ValueError as error:
                    self.fail(f"Поддерживаемая кнопка отклонена: {error}")
                down, up = send_api.calls[0]
                self.assertEqual((down["flags"], up["flags"]), (down_flag, up_flag))
                self.assertEqual((down["mouseData"], up["mouseData"]), (mouse_data, mouse_data))
                self.assertEqual(down["extra"], auto_clicker.INPUT_MARKER)
                self.assertEqual(up["extra"], auto_clicker.INPUT_MARKER)

        for unsupported_code in (0x03, 0x07):
            with self.subTest(unsupported_code=unsupported_code):
                sender = auto_clicker.WinInputSender(send_api=RecordingSendApi())
                with self.assertRaises(ValueError):
                    sender.click(auto_clicker.InputId("mouse", unsupported_code))

    def test_partial_pair_is_logged_and_compensated_with_standalone_up(self):
        send_api = SequencedSendApi(((1, 87), (1, 0)))
        logger = RecordingLogger()
        sender = auto_clicker.WinInputSender(send_api=send_api, logger=logger)

        sender.click(auto_clicker.InputId("key", 0x51))

        self.assertEqual(len(send_api.calls), 2)
        self.assertEqual(
            send_api.call_args,
            [
                {"count": 2, "struct_size": ctypes.sizeof(auto_clicker.INPUT)},
                {"count": 1, "struct_size": ctypes.sizeof(auto_clicker.INPUT)},
            ],
        )
        self.assertEqual(len(send_api.calls[1]), 1)
        standalone_up = send_api.calls[1][0]
        self.assertEqual(
            standalone_up["flags"],
            auto_clicker.KEYEVENTF_SCANCODE | auto_clicker.KEYEVENTF_KEYUP,
        )
        log = "\n".join(logger.records)
        for fragment in (
            "action=",
            "reason=",
            "expected=2",
            "sent=1",
            "Windows error=87",
            "result=",
            "next step=",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, log)

    def test_partial_held_pulse_is_fatal_without_compensating_down(self):
        send_api = SequencedSendApi(((1, 87),))
        logger = RecordingLogger()
        sender = auto_clicker.WinInputSender(send_api=send_api, logger=logger)

        with self.assertRaises(auto_clicker.InputDeliveryError) as raised:
            sender.pulse_while_held(auto_clicker.InputId("key", 0x51))

        self.assertEqual(len(send_api.calls), 1)
        self.assertEqual(raised.exception.expected, 2)
        self.assertEqual(raised.exception.sent, 1)
        self.assertIn("импульса удержания", raised.exception.action)

    def test_rejected_compensating_up_raises_input_delivery_error(self):
        self.assertTrue(hasattr(auto_clicker, "InputDeliveryError"))
        send_api = SequencedSendApi(((1, 87), (0, 5)))
        sender = auto_clicker.WinInputSender(
            send_api=send_api,
            logger=RecordingLogger(),
        )

        with self.assertRaises(auto_clicker.InputDeliveryError):
            sender.click(auto_clicker.InputId("key", 0x51))

    def test_existing_input_item_adapters_use_pointer_sized_marker(self):
        captured = []
        items = (
            auto_clicker.InputItem("key", 0x51, "Q"),
            auto_clicker.InputItem("mouse", auto_clicker.VK_LBUTTON, "Left Mouse"),
        )

        with mock.patch.object(auto_clicker, "_send_input", captured.append):
            try:
                for item in items:
                    item.synth_down()
                    item.synth_up()
            except TypeError as error:
                self.fail(f"Старый адаптер несовместим с ULONG_PTR: {error}")

        self.assertEqual(len(captured), 4)
        for packet in captured:
            data = packet.union.ki if packet.type == auto_clicker.INPUT_KEYBOARD else packet.union.mi
            self.assertEqual(data.dwExtraInfo, auto_clicker.INPUT_MARKER)


if __name__ == "__main__":
    unittest.main()
