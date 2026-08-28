import ast
import contextlib
import ctypes
import io
import unittest
from pathlib import Path
from unittest import mock

import auto_clicker
from tests import manual_input_probe


class SelfTestContractTests(unittest.TestCase):
    def run_selftest_with_native_boundaries_blocked(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        forbidden = AssertionError("selftest не должен обращаться к Windows input/UI")
        with (
            mock.patch.object(
                auto_clicker.user32,
                "SendInput",
                side_effect=forbidden,
            ),
            mock.patch.object(auto_clicker, "_send_input", side_effect=forbidden),
            mock.patch.object(
                auto_clicker.Engine,
                "_install_hooks",
                side_effect=forbidden,
            ),
            mock.patch.object(
                auto_clicker.Engine,
                "start_worker",
                side_effect=forbidden,
            ),
            mock.patch.object(auto_clicker.tk, "Tk", side_effect=forbidden),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            result = auto_clicker.selftest()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_success_is_headless_and_uses_no_real_input_or_hooks(self):
        result, stdout, stderr = self.run_selftest_with_native_boundaries_blocked()

        self.assertEqual(result, 0)
        self.assertEqual(stdout, "selftest OK\n")
        self.assertEqual(stderr, "")

    def test_config_sanitization_failure_returns_nonzero(self):
        with mock.patch.object(auto_clicker, "sanitize_items", return_value=[]):
            result, stdout, stderr = self.run_selftest_with_native_boundaries_blocked()

        self.assertNotEqual(result, 0)
        self.assertNotIn("selftest OK", stdout)
        self.assertIn("selftest FAILED", stderr)

    def test_ctypes_abi_failure_returns_nonzero(self):
        real_sizeof = auto_clicker.ctypes.sizeof

        def wrong_input_size(structure):
            if structure is auto_clicker.INPUT:
                return real_sizeof(structure) + 1
            return real_sizeof(structure)

        with mock.patch.object(
            auto_clicker.ctypes,
            "sizeof",
            side_effect=wrong_input_size,
        ):
            result, stdout, stderr = self.run_selftest_with_native_boundaries_blocked()

        self.assertNotEqual(result, 0)
        self.assertNotIn("selftest OK", stdout)
        self.assertIn("selftest FAILED", stderr)


class DiagnosticSafetyTests(unittest.TestCase):
    def test_manual_probe_observes_but_never_injects(self):
        probe_path = Path(__file__).with_name("manual_input_probe.py")
        tree = ast.parse(probe_path.read_text(encoding="utf-8"))
        referenced_names = {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
        }
        referenced_attributes = {
            node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
        }

        self.assertNotIn("WinInputSender", referenced_names)
        self.assertNotIn("SendInput", referenced_attributes)
        self.assertNotIn("_send_input", referenced_names)

    def test_readme_documents_the_verified_public_contract(self):
        readme = Path(auto_clicker.__file__).with_name("README.md").read_text(
            encoding="utf-8"
        ).lower()

        for fragment in (
            "start/stop",
            "hold an enabled key or mouse button to repeat it",
            "release it to stop",
            "not a toggle",
            "league of legends",
            "input buffer",
            "network",
            "account penalties",
            "64-bit windows",
            "auto_clicker_config.json",
            "auto_clicker.log",
            "f6",
            "anti-cheat",
            "manual_input_probe.py",
            "autoclicker_require_windows_integration",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, readme)


class ManualProbeHookChainTests(unittest.TestCase):
    class ChainingUser32:
        def __init__(self):
            self.calls = []

        def CallNextHookEx(self, hook, ncode, wparam, lparam):
            self.calls.append((hook, ncode, wparam, lparam))
            return 404

    def make_probe(self):
        probe = object.__new__(manual_input_probe.InputProbe)
        probe.kb_hook = 101
        probe.ms_hook = 202
        probe._record = mock.Mock(side_effect=RuntimeError("record failed"))
        return probe

    def test_keyboard_record_exception_still_chains_hook(self):
        probe = self.make_probe()
        api = self.ChainingUser32()
        event = auto_clicker.KBDLLHOOKSTRUCT(
            manual_input_probe.Q_VK,
            0,
            0,
            0,
            0,
        )
        pointer = ctypes.addressof(event)

        with mock.patch.object(manual_input_probe, "user32", api):
            result = probe._keyboard_callback(
                0,
                auto_clicker.WM_KEYDOWN,
                pointer,
            )

        self.assertEqual(result, 404)
        self.assertEqual(
            api.calls,
            [(101, 0, auto_clicker.WM_KEYDOWN, pointer)],
        )

    def test_mouse_record_exception_still_chains_hook(self):
        probe = self.make_probe()
        api = self.ChainingUser32()
        event = auto_clicker.MSLLHOOKSTRUCT()
        pointer = ctypes.addressof(event)

        with mock.patch.object(manual_input_probe, "user32", api):
            result = probe._mouse_callback(
                0,
                auto_clicker.WM_LBUTTONDOWN,
                pointer,
            )

        self.assertEqual(result, 404)
        self.assertEqual(
            api.calls,
            [(202, 0, auto_clicker.WM_LBUTTONDOWN, pointer)],
        )


if __name__ == "__main__":
    unittest.main()
