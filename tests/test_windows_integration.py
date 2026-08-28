import ctypes
import inspect
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import tkinter as tk

import auto_clicker
from auto_clicker import Engine, InputId, WinInputSender
from tests.helpers import FakeClock, RecordingLogger
from tests.input_receiver import InputReceiver


Q = InputId("key", 0x51)
LMB = InputId("mouse", auto_clicker.VK_LBUTTON)
REQUIRE_INTEGRATION_ENV = "AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION"


def require_precondition(test_case, condition, reason):
    if condition:
        return
    message = f"Windows integration precondition failed: {reason}"
    if os.environ.get(REQUIRE_INTEGRATION_ENV) == "1":
        test_case.fail(message)
    test_case.skipTest(message)


class IntegrationCleanup:
    def __init__(self, receiver=None, sender=None):
        self.receiver = receiver
        self.sender = sender
        self.saved_cursor = None
        self._pending = []
        self._armed = False

    def arm(self):
        self._armed = True

    def begin_pair(self, input_id):
        if input_id not in self._pending:
            self._pending.append(input_id)

    def pair_completed(self, input_id):
        if input_id in self._pending:
            self._pending.remove(input_id)

    def finish(self):
        errors = []
        receiver = self.receiver
        try:
            if self._armed:
                try:
                    focused = bool(receiver and receiver.acquire_focus())
                except Exception as error:
                    focused = False
                    errors.append(error)
                if not focused:
                    errors.append(
                        RuntimeError(
                            "cleanup focus boundary не подтверждён; "
                            "аварийные UP всё равно отправлены"
                        )
                    )

                release_ids = [Q, LMB]
                release_ids.extend(
                    input_id
                    for input_id in self._pending
                    if input_id not in release_ids
                )
                if self.sender is None:
                    errors.append(RuntimeError("cleanup sender отсутствует"))
                else:
                    for input_id in release_ids:
                        try:
                            self.sender.release(input_id)
                        except Exception as error:
                            errors.append(error)
                        else:
                            self.pair_completed(input_id)

            if self.saved_cursor is not None:
                if receiver is None:
                    errors.append(RuntimeError("receiver отсутствует для cursor restore"))
                else:
                    try:
                        receiver.restore_cursor(self.saved_cursor)
                    except Exception as error:
                        errors.append(error)
        finally:
            if receiver is not None:
                try:
                    receiver.destroy()
                except Exception as error:
                    errors.append(error)

        if errors:
            details = "; ".join(
                f"{type(error).__name__}: {error}" for error in errors
            )
            raise AssertionError(f"Windows integration cleanup failed: {details}") from errors[0]


class PendingInputSender:
    def __init__(self, sender, cleanup):
        self.sender = sender
        self.cleanup = cleanup
        self.click_attempts = []
        self.pulse_attempts = []

    def click(self, input_id):
        self.click_attempts.append(input_id)
        self.cleanup.begin_pair(input_id)
        self.sender.click(input_id)
        self.cleanup.pair_completed(input_id)

    def press_for_sequence(self, input_id):
        packet = (auto_clicker.INPUT * 1)(
            self.sender._packet(input_id, is_up=False)
        )
        sent = self.sender.send_api(
            1,
            packet,
            ctypes.sizeof(auto_clicker.INPUT),
        )
        if sent != 1:
            raise AssertionError(
                f"Начальный DOWN не доставлен: input={input_id}, sent={sent}"
            )
        self.cleanup.begin_pair(input_id)

    def pulse_while_held(self, input_id):
        self.pulse_attempts.append(input_id)
        self.cleanup.begin_pair(input_id)
        self.sender.pulse_while_held(input_id)

    def press(self, input_id):
        self.cleanup.begin_pair(input_id)
        self.sender.press(input_id)

    def release(self, input_id):
        self.sender.release(input_id)
        self.cleanup.pair_completed(input_id)


class PartialRealSendApi:
    """Первую пару намеренно сокращает до DOWN, затем пропускает UP."""

    def __init__(self, real_send_api):
        self.real_send_api = real_send_api
        self.calls = []

    def __call__(self, count, packets, struct_size):
        self.calls.append(count)
        if len(self.calls) == 1:
            first_packet = ctypes.cast(
                packets,
                ctypes.POINTER(auto_clicker.INPUT),
            )
            actually_sent = self.real_send_api(1, first_packet, struct_size)
            if actually_sent != 1:
                return actually_sent
            ctypes.set_last_error(87)
            return 1
        return self.real_send_api(count, packets, struct_size)


class BlockingPulseSender:
    """Останавливает попытку непосредственно перед реальным SendInput."""

    def __init__(self, sender):
        self.sender = sender
        self.entered = threading.Event()
        self.allow = threading.Event()

    def pulse_while_held(self, input_id):
        self.entered.set()
        if not self.allow.wait(1.0):
            raise AssertionError("Тест не разрешил реальный импульс")
        self.sender.pulse_while_held(input_id)

    def press(self, input_id):
        self.sender.press(input_id)

    def release(self, input_id):
        self.sender.release(input_id)


class FakeReceiver:
    def __init__(self, focus_result):
        self.focus_result = focus_result
        self.focus_calls = 0
        self.destroyed = False
        self.restore_error = None

    def acquire_focus(self):
        self.focus_calls += 1
        return self.focus_result

    def restore_cursor(self, _position):
        if self.restore_error is not None:
            raise self.restore_error

    def destroy(self):
        self.destroyed = True


class FakeCleanupSender:
    def __init__(self, click_error=None):
        self.clicks = []
        self.releases = []
        self.click_error = click_error

    def click(self, input_id):
        self.clicks.append(input_id)
        if self.click_error is not None:
            raise self.click_error

    def release(self, input_id):
        self.releases.append(input_id)


class IntegrationSafetyContractTests(unittest.TestCase):
    def test_optional_early_focus_failure_skips_without_any_release(self):
        receiver = FakeReceiver(focus_result=False)
        sender = FakeCleanupSender()
        cleanup = IntegrationCleanup(receiver=receiver, sender=sender)

        with mock.patch.dict(
            os.environ,
            {REQUIRE_INTEGRATION_ENV: ""},
            clear=False,
        ):
            with self.assertRaises(unittest.SkipTest):
                try:
                    require_precondition(
                        self,
                        receiver.acquire_focus(),
                        "receiver не получил фокус",
                    )
                finally:
                    cleanup.finish()

        self.assertEqual(sender.releases, [])
        self.assertEqual(receiver.focus_calls, 1)
        self.assertTrue(receiver.destroyed)

    def test_required_mode_turns_early_focus_skip_into_failure(self):
        receiver = FakeReceiver(focus_result=False)
        sender = FakeCleanupSender()
        cleanup = IntegrationCleanup(receiver=receiver, sender=sender)

        with mock.patch.dict(
            os.environ,
            {REQUIRE_INTEGRATION_ENV: "1"},
            clear=False,
        ):
            with self.assertRaisesRegex(AssertionError, "receiver не получил фокус"):
                try:
                    require_precondition(
                        self,
                        receiver.acquire_focus(),
                        "receiver не получил фокус",
                    )
                finally:
                    cleanup.finish()

        self.assertEqual(sender.releases, [])
        self.assertTrue(receiver.destroyed)

    def test_armed_success_releases_q_and_lmb_exactly_once(self):
        receiver = FakeReceiver(focus_result=True)
        sender = FakeCleanupSender()
        cleanup = IntegrationCleanup(receiver=receiver, sender=sender)
        tracked_sender = PendingInputSender(sender, cleanup)
        cleanup.arm()

        tracked_sender.click(Q)

        cleanup.finish()

        self.assertEqual(sender.clicks, [Q])
        self.assertEqual(sender.releases, [Q, LMB])
        self.assertEqual(receiver.focus_calls, 1)
        self.assertTrue(receiver.destroyed)

    def test_armed_focus_loss_releases_both_and_surfaces_cleanup_failure(self):
        receiver = FakeReceiver(focus_result=False)
        sender = FakeCleanupSender(click_error=RuntimeError("possible DOWN"))
        cleanup = IntegrationCleanup(receiver=receiver, sender=sender)
        tracked_sender = PendingInputSender(sender, cleanup)
        cleanup.arm()

        with self.assertRaisesRegex(RuntimeError, "possible DOWN"):
            tracked_sender.click(Q)
        with self.assertRaisesRegex(AssertionError, "focus boundary"):
            cleanup.finish()

        self.assertEqual(sender.releases, [Q, LMB])
        self.assertEqual(receiver.focus_calls, 1)
        self.assertTrue(receiver.destroyed)

    def test_cursor_restore_error_is_reported_after_receiver_is_destroyed(self):
        receiver = FakeReceiver(focus_result=True)
        receiver.restore_error = OSError("restore cursor failed")
        sender = FakeCleanupSender()
        cleanup = IntegrationCleanup(receiver=receiver, sender=sender)
        cleanup.saved_cursor = (100, 200)

        with self.assertRaisesRegex(AssertionError, "restore cursor failed"):
            cleanup.finish()

        self.assertTrue(receiver.destroyed)

    def test_real_integration_registers_cleanup_with_unittest(self):
        method = getattr(
            WindowsInputIntegrationTests,
            "test_real_sender_engine_and_partial_compensation_reach_local_receiver",
        )
        source = inspect.getsource(method)

        self.assertIn("self.addCleanup(cleanup.finish)", source)
        self.assertIn("cleanup.arm()", source)

    def test_real_lmb_reconfirms_focus_then_repositions_cursor_before_send(self):
        method = getattr(
            WindowsInputIntegrationTests,
            "test_real_sender_engine_and_partial_compensation_reach_local_receiver",
        )
        source = inspect.getsource(method)
        lmb_send = source.index("sender.click(LMB)")
        lmb_setup = source[source.rfind("receiver.clear()", 0, lmb_send):lmb_send]

        self.assertIn("receiver.acquire_focus()", lmb_setup)
        self.assertGreater(
            lmb_setup.rfind("receiver.move_cursor_to_target()"),
            lmb_setup.index("receiver.acquire_focus()"),
        )


@unittest.skipUnless(os.name == "nt", "требуется Windows SendInput")
class WindowsInputIntegrationTests(unittest.TestCase):
    def test_real_sender_engine_and_partial_compensation_reach_local_receiver(self):
        raw_sender = WinInputSender(send_api=auto_clicker.user32.SendInput)
        cleanup = IntegrationCleanup(sender=raw_sender)
        self.addCleanup(cleanup.finish)
        sender = PendingInputSender(raw_sender, cleanup)
        try:
            receiver = InputReceiver()
        except tk.TclError as error:
            require_precondition(
                self,
                False,
                "Tk receiver не создан "
                f"({type(error).__name__}: {error})",
            )
        cleanup.receiver = receiver
        require_precondition(
            self,
            receiver.acquire_focus(),
            "Tk receiver не получил фокус "
            f"({receiver.focus_diagnostics()})",
        )
        cleanup.arm()
        try:
            cleanup.saved_cursor = receiver.cursor_position()
        except OSError as error:
            require_precondition(
                self,
                False,
                "позиция курсора недоступна "
                f"({type(error).__name__}: {error})",
            )

        receiver.clear()
        sender.click(Q)
        self.assertTrue(
            receiver.pump_until(lambda: receiver.events == ["Q DOWN", "Q UP"]),
            f"Receiver не получил Q DOWN+UP: {receiver.events}",
        )

        receiver.clear()
        require_precondition(
            self,
            receiver.move_cursor_to_target(),
            "курсор нельзя поместить в receiver",
        )
        require_precondition(
            self,
            receiver.acquire_focus(),
            "receiver потерял локальный фокус перед LMB "
            f"({receiver.focus_diagnostics()})",
        )
        require_precondition(
            self,
            receiver.move_cursor_to_target(),
            "курсор нельзя повторно поместить в receiver после фокусировки",
        )
        sender.click(LMB)
        self.assertTrue(
            receiver.pump_until(
                lambda: receiver.events == ["LMB DOWN", "LMB UP"]
            ),
            f"Receiver не получил LMB DOWN+UP: {receiver.events}",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "integration-config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "items": [
                            {"type": "key", "code": Q.code, "enabled": True}
                        ],
                        "interval_ms": 20,
                    }
                ),
                encoding="utf-8",
            )
            clock = FakeClock(10.0)
            engine = Engine(
                config_path=config_path,
                sender=sender,
                clock=clock,
                own_window_active=lambda: False,
            )
            receiver.clear()
            self.assertTrue(receiver.acquire_focus())
            engine.set_running(True)
            sender.press_for_sequence(Q)
            self.assertTrue(
                receiver.pump_until(lambda: receiver.events == ["Q DOWN"]),
                f"Нет исходного Q DOWN: {receiver.events}",
            )
            engine.handle_down(Q, injected=False)
            engine.tick()
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events == ["Q DOWN", "Q UP", "Q DOWN"]
                ),
                f"Нет немедленного импульса Q UP+DOWN: {receiver.events}",
            )

            clock.set(10.021)
            engine.tick()
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == ["Q DOWN", "Q UP", "Q DOWN", "Q UP", "Q DOWN"]
                ),
                f"Нет импульса Q по интервалу: {receiver.events}",
            )
            engine.handle_up(Q, injected=False)
            sender.release(Q)
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == [
                        "Q DOWN",
                        "Q UP",
                        "Q DOWN",
                        "Q UP",
                        "Q DOWN",
                        "Q UP",
                    ]
                ),
                f"Нет завершающего Q UP: {receiver.events}",
            )
            events_after_release = list(receiver.events)
            attempts_after_release = list(sender.pulse_attempts)
            clock.set(11.0)
            engine.tick()
            clock.set(12.0)
            engine.tick()
            receiver.pump_for(0.1)
            self.assertEqual(sender.pulse_attempts, attempts_after_release)
            self.assertEqual(receiver.events, events_after_release)

            receiver.clear()
            sender.press_for_sequence(Q)
            engine.handle_down(Q, injected=False)
            engine.tick()
            engine.handle_up(Q, injected=False)
            sender.release(Q)
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == ["Q DOWN", "Q UP", "Q DOWN", "Q UP"]
                ),
                f"Второе удержание Q унаследовало старое состояние: {receiver.events}",
            )

            receiver.clear()
            require_precondition(
                self,
                receiver.acquire_focus(),
                "receiver потерял фокус перед LMB hold sequence",
            )
            require_precondition(
                self,
                receiver.move_cursor_to_target(),
                "курсор нельзя поместить в receiver перед LMB hold sequence",
            )
            sender.press_for_sequence(LMB)
            engine.handle_down(LMB, injected=False)
            engine.tick()
            engine.handle_up(LMB, injected=False)
            sender.release(LMB)
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == ["LMB DOWN", "LMB UP", "LMB DOWN", "LMB UP"]
                ),
                f"Неверная последовательность удержания LMB: {receiver.events}",
            )
            lmb_events_after_release = list(receiver.events)
            lmb_attempts_after_release = list(sender.pulse_attempts)
            clock.set(13.0)
            engine.tick()
            clock.set(14.0)
            engine.tick()
            receiver.pump_for(0.1)
            self.assertEqual(sender.pulse_attempts, lmb_attempts_after_release)
            self.assertEqual(receiver.events, lmb_events_after_release)

            receiver.clear()
            self.assertTrue(receiver.acquire_focus())
            q_blocking_sender = BlockingPulseSender(sender)
            q_race_engine = Engine(
                config_path=config_path,
                sender=q_blocking_sender,
                clock=FakeClock(20.0),
                own_window_active=lambda: False,
            )
            q_race_engine.set_running(True)
            sender.press_for_sequence(Q)
            self.assertTrue(
                receiver.pump_until(lambda: receiver.events == ["Q DOWN"])
            )
            q_race_engine.handle_down(Q, injected=False)
            q_tick = threading.Thread(target=q_race_engine.tick)
            q_tick.start()
            self.assertTrue(q_blocking_sender.entered.wait(1.0))
            q_race_engine.handle_up(Q, injected=False)
            sender.release(Q)
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events == ["Q DOWN", "Q UP"]
                )
            )
            q_blocking_sender.allow.set()
            q_tick.join(1.0)
            self.assertFalse(q_tick.is_alive())
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == ["Q DOWN", "Q UP", "Q UP", "Q DOWN", "Q UP"]
                ),
                f"Гонка release оставила Q в DOWN: {receiver.events}",
            )

            receiver.clear()
            require_precondition(
                self,
                receiver.acquire_focus(),
                "receiver потерял фокус перед LMB release race",
            )
            require_precondition(
                self,
                receiver.move_cursor_to_target(),
                "курсор нельзя поместить в receiver перед LMB release race",
            )
            lmb_blocking_sender = BlockingPulseSender(sender)
            lmb_race_engine = Engine(
                config_path=config_path,
                sender=lmb_blocking_sender,
                clock=FakeClock(30.0),
                own_window_active=lambda: False,
            )
            lmb_race_engine.set_running(True)
            sender.press_for_sequence(LMB)
            self.assertTrue(
                receiver.pump_until(lambda: receiver.events == ["LMB DOWN"])
            )
            lmb_race_engine.handle_down(LMB, injected=False)
            lmb_tick = threading.Thread(target=lmb_race_engine.tick)
            lmb_tick.start()
            self.assertTrue(lmb_blocking_sender.entered.wait(1.0))
            lmb_race_engine.handle_up(LMB, injected=False)
            sender.release(LMB)
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events == ["LMB DOWN", "LMB UP"]
                )
            )
            lmb_blocking_sender.allow.set()
            lmb_tick.join(1.0)
            self.assertFalse(lmb_tick.is_alive())
            self.assertTrue(
                receiver.pump_until(
                    lambda: receiver.events
                    == [
                        "LMB DOWN",
                        "LMB UP",
                        "LMB DOWN",
                        "LMB UP",
                    ]
                ),
                f"Гонка release оставила LMB в DOWN: {receiver.events}",
            )

        logger = RecordingLogger()
        partial_api = PartialRealSendApi(auto_clicker.user32.SendInput)
        partial_sender = PendingInputSender(
            WinInputSender(send_api=partial_api, logger=logger),
            cleanup,
        )
        receiver.clear()
        self.assertTrue(receiver.acquire_focus())
        partial_sender.click(Q)
        self.assertTrue(
            receiver.pump_until(lambda: receiver.events == ["Q DOWN", "Q UP"]),
            f"Компенсирующий UP не доставлен: {receiver.events}",
        )
        self.assertEqual(partial_api.calls, [2, 1])
        log = "\n".join(logger.records)
        for fragment in (
            "expected=2",
            "sent=1",
            "Windows error=87",
            "result=",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, log)


if __name__ == "__main__":
    unittest.main()
