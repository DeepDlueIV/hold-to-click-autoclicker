import ctypes
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import auto_clicker
from auto_clicker import (
    Engine,
    InputDeliveryError,
    InputId,
    KBDLLHOOKSTRUCT,
    MSLLHOOKSTRUCT,
    VK_LBUTTON,
    VK_MBUTTON,
    VK_RBUTTON,
)
from tests.helpers import FakeClock, RecordingSender


Q = InputId("key", 0x51)
F6 = InputId("key", 0x75)
MOUSE_IDS = tuple(
    InputId("mouse", code) for code in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, 0x05, 0x06)
)


class HookChainApi:
    def __init__(self, sentinel=0x1234):
        self.sentinel = sentinel
        self.calls = []

    def CallNextHookEx(self, hook, ncode, wparam, lparam):
        self.calls.append((hook, ncode, wparam, lparam))
        return self.sentinel


class EngineTestCase(unittest.TestCase):
    def make_engine(
        self,
        *,
        running=False,
        own_window=False,
        sender=None,
        items=None,
        callback_scheduler=None,
    ):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        config_path = Path(temporary.name) / "config.json"
        payload = {"interval_ms": 100}
        if items is not None:
            payload["items"] = items
        config_path.write_text(json.dumps(payload), encoding="utf-8")
        clock = FakeClock()
        foreground = {"owned": own_window}
        engine_kwargs = dict(
            config_path=config_path,
            sender=sender or RecordingSender(),
            clock=clock,
            own_window_active=lambda: foreground["owned"],
        )
        if callback_scheduler is not None:
            engine_kwargs["callback_scheduler"] = callback_scheduler
        engine = Engine(**engine_kwargs)
        if running:
            engine.set_running(True)
        engine.test_clock = clock
        engine.test_foreground = foreground
        return engine


class EngineHoldTests(EngineTestCase):
    def test_release_before_worker_cancels_the_pending_attempt(self):
        engine = self.make_engine(running=True)

        engine.handle_down(Q, injected=False)
        engine.handle_up(Q, injected=False)
        engine.tick()

        self.assertEqual(engine.sender.calls, [])
        self.assertFalse(engine.by_id[Q].down)

    def test_first_physical_down_is_sent_only_by_worker_tick(self):
        engine = self.make_engine(running=True)

        engine.handle_down(Q, injected=False)
        self.assertEqual(engine.sender.calls, [])
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q])
        self.assertEqual(engine.sender.calls, [("pulse", Q)])

    def test_repeated_physical_keydown_does_not_send_another_immediate_click(self):
        engine = self.make_engine(running=True)
        engine.handle_down(Q, injected=False)

        engine.handle_down(Q, injected=False)
        self.assertEqual(engine.sender.calls, [])
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q])

    def test_tick_sends_once_when_due_and_uses_current_interval_for_next_due_time(self):
        engine = self.make_engine(running=True)
        engine.handle_down(Q, injected=False)
        engine.tick()
        engine.test_clock.set(0.099)
        engine.tick()
        self.assertEqual(engine.sender.pulses, [Q])

        engine.interval_ms = 25
        engine.test_clock.set(0.100)
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q, Q])
        self.assertAlmostEqual(engine.by_id[Q]._last_click, 0.100)

    def test_interval_change_recalculates_due_time_for_already_held_input(self):
        engine = self.make_engine(running=True)
        engine.interval_ms = 60000
        engine.handle_down(Q, injected=False)
        engine.tick()

        engine.interval_ms = 1
        engine.test_clock.set(0.010)
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q, Q])
        engine.test_clock.set(100.0)
        engine.tick()
        self.assertEqual(engine.sender.pulses, [Q, Q, Q])

    def test_release_immediately_stops_future_ticks(self):
        engine = self.make_engine(running=True)
        engine.handle_down(Q, injected=False)
        engine.tick()

        engine.handle_up(Q, injected=False)
        engine.test_clock.set(1.0)
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q])
        self.assertFalse(engine.by_id[Q].down)

    def test_stop_stops_generation_without_removing_hooks_or_capture(self):
        engine = self.make_engine(running=True)
        engine.kb_hook = 101
        engine.ms_hook = 202
        engine.handle_down(Q, injected=False)
        engine.tick()

        engine.set_running(False)
        engine.test_clock.set(1.0)
        engine.tick()
        engine.set_capture(True)

        self.assertEqual(engine.sender.pulses, [Q])
        self.assertEqual((engine.kb_hook, engine.ms_hook), (101, 202))
        self.assertTrue(engine.capture_mode)

    def test_start_while_input_is_already_physically_held_starts_repetition(self):
        engine = self.make_engine(running=False)
        engine.handle_down(Q, injected=False)
        self.assertEqual(engine.sender.clicks, [])

        engine.set_running(True)
        self.assertEqual(engine.sender.calls, [])
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q])

    def test_owned_foreground_suppresses_generation_until_focus_leaves_app(self):
        engine = self.make_engine(running=True, own_window=True)

        engine.handle_down(InputId("mouse", VK_LBUTTON), injected=False)
        engine.tick()
        self.assertEqual(engine.sender.pulses, [])
        engine.test_foreground["owned"] = False
        engine.tick()

        self.assertEqual(engine.sender.pulses, [InputId("mouse", VK_LBUTTON)])

    def test_f6_is_a_regular_capturable_repeat_key_not_a_master_hotkey(self):
        engine = self.make_engine(
            running=True,
            items=[{"type": "key", "code": F6.code, "enabled": True}],
        )

        engine.handle_down(F6, injected=False)
        engine.tick()

        self.assertTrue(engine.running)
        self.assertFalse(hasattr(engine, "hotkey_vk"))
        self.assertEqual(engine.sender.pulses, [F6])

    def test_two_physical_holds_do_not_share_timing_state(self):
        engine = self.make_engine(running=True)

        engine.handle_down(Q, injected=False)
        engine.tick()
        engine.handle_up(Q, injected=False)
        engine.handle_down(Q, injected=False)
        engine.tick()
        engine.handle_up(Q, injected=False)

        self.assertEqual(engine.sender.pulses, [Q, Q])

    def test_missed_intervals_never_create_a_burst(self):
        engine = self.make_engine(running=True)
        engine.handle_down(Q, injected=False)
        engine.tick()

        engine.test_clock.set(100.0)
        engine.tick()

        self.assertEqual(engine.sender.pulses, [Q, Q])

    def test_each_blocking_condition_prevents_worker_pulses(self):
        cases = ("stopped", "capture", "disabled", "owned", "fatal")
        for case in cases:
            with self.subTest(case=case):
                engine = self.make_engine(
                    running=case != "stopped",
                    own_window=case == "owned",
                )
                if case == "capture":
                    engine.set_capture(True)
                if case == "disabled":
                    engine.by_id[Q].enabled = False
                if case == "fatal":
                    engine.fatal_error = RuntimeError("test fatal")

                engine.handle_down(Q, injected=False)
                engine.tick()

                self.assertEqual(engine.sender.pulses, [])

    def _assert_reserved_pulse_is_last(
        self,
        stop_action,
        expected_compensating_releases,
    ):
        class BlockingPulseSender(RecordingSender):
            def __init__(self):
                super().__init__()
                self.entered = threading.Event()
                self.release_pulse = threading.Event()

            def pulse_while_held(self, input_id):
                self.entered.set()
                if not self.release_pulse.wait(1.0):
                    raise AssertionError("Тест не освободил зарезервированный импульс")
                super().pulse_while_held(input_id)

        sender = BlockingPulseSender()
        engine = self.make_engine(running=True, sender=sender)
        engine.handle_down(Q, injected=False)
        tick_thread = threading.Thread(target=engine.tick)
        tick_thread.start()
        self.assertTrue(sender.entered.wait(1.0))

        stop_action(engine)
        sender.release_pulse.set()
        tick_thread.join(1.0)
        self.assertFalse(tick_thread.is_alive())
        engine.test_clock.set(1.0)
        engine.tick()

        self.assertEqual(sender.pulses, [Q])
        self.assertEqual(sender.releases, expected_compensating_releases)
        self.assertIsNone(engine.by_id[Q]._reserved_generation)

    def test_release_allows_only_the_already_reserved_pulse(self):
        self._assert_reserved_pulse_is_last(
            lambda engine: engine.handle_up(Q, injected=False),
            [Q],
        )

    def test_stop_allows_only_the_already_reserved_pulse(self):
        self._assert_reserved_pulse_is_last(
            lambda engine: engine.set_running(False),
            [],
        )

    def test_reconciliation_tracks_a_new_hold_during_compensation(self):
        class RacingSender(RecordingSender):
            def __init__(self):
                super().__init__()
                self.logical_down = False
                self.pulse_entered = threading.Event()
                self.allow_pulse = threading.Event()
                self.release_entered = threading.Event()
                self.allow_first_release = threading.Event()
                self.press_entered = threading.Event()
                self.allow_press = threading.Event()

            def pulse_while_held(self, input_id):
                self.pulse_entered.set()
                if not self.allow_pulse.wait(1.0):
                    raise AssertionError("Тест не освободил импульс")
                self.logical_down = True
                super().pulse_while_held(input_id)

            def release(self, input_id):
                if not self.releases:
                    self.release_entered.set()
                    if not self.allow_first_release.wait(1.0):
                        raise AssertionError("Тест не освободил первый UP")
                self.logical_down = False
                super().release(input_id)

            def press(self, input_id):
                self.press_entered.set()
                if not self.allow_press.wait(1.0):
                    raise AssertionError("Тест не освободил восстановительный DOWN")
                self.logical_down = True
                super().press(input_id)

        sender = RacingSender()
        engine = self.make_engine(running=True, sender=sender)
        engine.handle_down(Q, injected=False)
        tick_thread = threading.Thread(target=engine.tick)
        tick_thread.start()
        self.assertTrue(sender.pulse_entered.wait(1.0))

        engine.handle_up(Q, injected=False)
        sender.allow_pulse.set()
        self.assertTrue(sender.release_entered.wait(1.0))

        engine.handle_down(Q, injected=False)
        sender.allow_first_release.set()
        self.assertTrue(sender.press_entered.wait(1.0))

        engine.handle_up(Q, injected=False)
        sender.allow_press.set()
        tick_thread.join(1.0)

        self.assertFalse(tick_thread.is_alive())
        self.assertFalse(sender.logical_down)
        self.assertEqual(sender.pulses, [Q])
        self.assertEqual(sender.presses, [Q])
        self.assertEqual(sender.releases, [Q, Q])
        self.assertFalse(engine.by_id[Q].down)

    def test_new_hold_before_old_pulse_finishes_needs_no_extra_down(self):
        class BlockingPulseSender(RecordingSender):
            def __init__(self):
                super().__init__()
                self.entered = threading.Event()
                self.allow = threading.Event()

            def pulse_while_held(self, input_id):
                self.entered.set()
                if not self.allow.wait(1.0):
                    raise AssertionError("Тест не разрешил старый импульс")
                super().pulse_while_held(input_id)

        sender = BlockingPulseSender()
        engine = self.make_engine(running=True, sender=sender)
        engine.handle_down(Q, injected=False)
        tick_thread = threading.Thread(target=engine.tick)
        tick_thread.start()
        self.assertTrue(sender.entered.wait(1.0))

        engine.handle_up(Q, injected=False)
        engine.handle_down(Q, injected=False)
        sender.allow.set()
        tick_thread.join(1.0)

        self.assertFalse(tick_thread.is_alive())
        self.assertTrue(engine.by_id[Q].down)
        self.assertEqual(sender.pulses, [Q])
        self.assertEqual(sender.presses, [])
        self.assertEqual(sender.releases, [])

    def test_worker_clears_wake_signal_before_its_conditional_wait(self):
        engine = self.make_engine()
        calls = []

        class StopOnWaitEvent:
            def clear(self):
                calls.append("clear")

            def wait(self, _timeout):
                calls.append("wait")
                engine.stop_event.set()

            def set(self):
                calls.append("set")

        engine.wake_event = StopOnWaitEvent()

        engine._worker()

        self.assertEqual(calls, ["clear", "wait"])

    def test_worker_preserves_signal_created_during_tick(self):
        engine = self.make_engine()
        calls = []

        class SignalAwareEvent:
            def __init__(self):
                self.is_set = False
                self.wait_observed_signal = False

            def clear(self):
                calls.append("clear")
                self.is_set = False

            def set(self):
                calls.append("set")
                self.is_set = True

            def wait(self, _timeout):
                calls.append("wait")
                self.wait_observed_signal = self.is_set
                engine.stop_event.set()

        wake_event = SignalAwareEvent()
        engine.wake_event = wake_event
        engine.tick = wake_event.set

        engine._worker()

        self.assertEqual(calls, ["clear", "set", "wait"])
        self.assertTrue(wake_event.wait_observed_signal)


class EngineFatalDeliveryTests(EngineTestCase):
    def test_delivery_failure_latches_stop_releases_inputs_and_notifies_ui(self):
        delivery_error = InputDeliveryError(
            action="отправка отдельного UP",
            reason="SendInput принял не все пакеты",
            expected=1,
            sent=0,
            win_error=5,
            result="компенсирующий UP не доставлен",
            next_step="остановить генерацию и выполнить аварийное освобождение",
        )
        sender = RecordingSender(pulse_error=delivery_error)
        engine = self.make_engine(running=True, sender=sender)
        notifications = []
        engine.on_fatal_error = notifications.append

        engine.handle_down(Q, injected=False)
        engine.tick()

        expected_releases = set(MOUSE_IDS)
        expected_releases.update(
            item.input_id for item in engine.items if item.type == "key"
        )
        self.assertFalse(engine.running)
        self.assertIs(engine.fatal_error, delivery_error)
        self.assertEqual(set(sender.releases), expected_releases)
        self.assertEqual(notifications, [delivery_error])
        for fragment in ("action=", "reason=", "result=", "next step="):
            self.assertIn(fragment, str(notifications[0]))
        self.assertFalse(engine.set_running(True))
        self.assertFalse(engine.running)

    def test_regular_sender_error_enters_fatal_state_without_killing_worker(self):
        pause = InputId("key", 0x13)

        class PauseRejectingSender(RecordingSender):
            def __init__(self):
                super().__init__()
                self.rejected = threading.Event()

            def pulse_while_held(self, input_id):
                if input_id == pause:
                    self.rejected.set()
                    raise ValueError(
                        "Pause/E1 не имеет поддерживаемого scan code"
                    )
                super().pulse_while_held(input_id)

        sender = PauseRejectingSender()
        engine = self.make_engine(
            running=True,
            sender=sender,
            items=[{"type": "key", "code": pause.code, "enabled": True}],
        )
        engine.start_worker()
        self.addCleanup(engine.shutdown)

        engine.handle_down(pause, injected=False)
        self.assertTrue(sender.rejected.wait(1.0))

        self.assertFalse(engine.running)
        self.assertIsInstance(engine.fatal_error, InputDeliveryError)
        self.assertIn("Pause/E1", engine.fatal_error.reason)
        self.assertTrue(engine.thread.is_alive())
        self.assertFalse(engine.set_running(True))
        engine.shutdown()
        self.assertFalse(engine.thread.is_alive())

    def test_fatal_scheduler_and_callback_run_only_outside_engine_lock(self):
        delivery_error = InputDeliveryError(
            action="отправка пары DOWN+UP",
            reason="тестовая ошибка доставки",
            expected=2,
            sent=0,
            win_error=5,
            result="ввод не доставлен",
            next_step="остановить генерацию",
        )
        release_lock_states = []
        engine = None

        class LockRecordingSender(RecordingSender):
            def release(self, input_id):
                release_lock_states.append(engine.lock._is_owned())
                super().release(input_id)

        sender = LockRecordingSender(pulse_error=delivery_error)
        scheduler_lock_states = []
        callback_lock_states = []
        notifications = []

        def scheduler(callback, *args):
            scheduler_lock_states.append(engine.lock._is_owned())
            callback(*args)

        engine = self.make_engine(
            running=True,
            sender=sender,
            callback_scheduler=scheduler,
        )

        def on_fatal(error):
            callback_lock_states.append(engine.lock._is_owned())
            notifications.append(error)

        engine.on_fatal_error = on_fatal

        engine.handle_down(Q, injected=False)
        engine.tick()

        self.assertEqual(scheduler_lock_states, [False])
        self.assertEqual(callback_lock_states, [False])
        self.assertTrue(release_lock_states)
        self.assertEqual(set(release_lock_states), {False})
        self.assertEqual(notifications, [delivery_error])


class EngineLifecycleTests(EngineTestCase):
    def test_start_is_idempotent_and_does_not_replace_installed_hook_handles(self):
        engine = self.make_engine()

        def install_hooks():
            engine.kb_hook = 101
            engine.ms_hook = 202

        with (
            mock.patch.object(engine, "_install_hooks", side_effect=install_hooks) as install,
            mock.patch.object(engine, "start_worker") as start_worker,
        ):
            engine.start()
            engine.start()

        install.assert_called_once_with()
        start_worker.assert_called_once_with()
        self.assertEqual((engine.kb_hook, engine.ms_hook), (101, 202))


class EngineCallbackTests(EngineTestCase):
    def keyboard_event(self, engine, api, message, *, flags=0, marker=0):
        event = KBDLLHOOKSTRUCT(0x51, 0, flags, 0, marker)
        with mock.patch.object(auto_clicker, "user32", api):
            result = engine._kb_callback(0, message, ctypes.addressof(event))
        return result

    def mouse_event(self, engine, api, message, code, *, flags=0, marker=0):
        mouse_data = 0
        if code in (0x05, 0x06):
            mouse_data = (auto_clicker.XBUTTON1 if code == 0x05 else auto_clicker.XBUTTON2) << 16
        event = MSLLHOOKSTRUCT(
            auto_clicker.wintypes.POINT(0, 0), mouse_data, flags, 0, marker
        )
        with mock.patch.object(auto_clicker, "user32", api):
            result = engine._ms_callback(0, message, ctypes.addressof(event))
        return result

    def test_keyboard_callback_parses_real_structure_and_always_chains(self):
        engine = self.make_engine()
        api = HookChainApi()

        down_result = self.keyboard_event(engine, api, auto_clicker.WM_KEYDOWN)
        self.assertTrue(engine.by_id[Q].down)
        up_result = self.keyboard_event(engine, api, auto_clicker.WM_KEYUP)

        self.assertFalse(engine.by_id[Q].down)
        self.assertEqual((down_result, up_result), (api.sentinel, api.sentinel))
        self.assertEqual(len(api.calls), 2)

    def test_keyboard_hook_never_sends_synchronously(self):
        engine = self.make_engine(running=True)
        api = HookChainApi()

        self.keyboard_event(engine, api, auto_clicker.WM_KEYDOWN)

        self.assertTrue(engine.by_id[Q].down)
        self.assertEqual(engine.sender.calls, [])
        self.assertEqual(len(api.calls), 1)

        engine.tick()

        self.assertEqual(engine.sender.calls, [("pulse", Q)])

    def test_injected_or_self_marked_keyboard_events_are_ignored_and_chained(self):
        engine = self.make_engine()
        api = HookChainApi()

        injected_result = self.keyboard_event(
            engine, api, auto_clicker.WM_KEYDOWN, flags=auto_clicker.LLKHF_INJECTED
        )
        marked_result = self.keyboard_event(
            engine, api, auto_clicker.WM_KEYDOWN, marker=auto_clicker.INPUT_MARKER
        )

        self.assertFalse(engine.by_id[Q].down)
        self.assertEqual((injected_result, marked_result), (api.sentinel, api.sentinel))

    def test_mouse_callback_maps_all_five_buttons_down_and_up_and_chains(self):
        down_messages = {
            VK_LBUTTON: auto_clicker.WM_LBUTTONDOWN,
            VK_RBUTTON: auto_clicker.WM_RBUTTONDOWN,
            VK_MBUTTON: auto_clicker.WM_MBUTTONDOWN,
            0x05: auto_clicker.WM_XBUTTONDOWN,
            0x06: auto_clicker.WM_XBUTTONDOWN,
        }
        up_messages = {
            VK_LBUTTON: auto_clicker.WM_LBUTTONUP,
            VK_RBUTTON: auto_clicker.WM_RBUTTONUP,
            VK_MBUTTON: auto_clicker.WM_MBUTTONUP,
            0x05: auto_clicker.WM_XBUTTONUP,
            0x06: auto_clicker.WM_XBUTTONUP,
        }
        for code in down_messages:
            with self.subTest(code=code):
                engine = self.make_engine(
                    items=[
                        {"type": "mouse", "code": mouse_code, "enabled": True}
                        for mouse_code in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, 0x05, 0x06)
                    ]
                )
                api = HookChainApi()
                input_id = InputId("mouse", code)

                down_result = self.mouse_event(engine, api, down_messages[code], code)
                self.assertTrue(engine.by_id[input_id].down)
                up_result = self.mouse_event(engine, api, up_messages[code], code)

                self.assertFalse(engine.by_id[input_id].down)
                self.assertEqual((down_result, up_result), (api.sentinel, api.sentinel))

    def test_mouse_hook_never_sends_synchronously(self):
        engine = self.make_engine(running=True)
        api = HookChainApi()
        left = InputId("mouse", VK_LBUTTON)

        self.mouse_event(
            engine,
            api,
            auto_clicker.WM_LBUTTONDOWN,
            VK_LBUTTON,
        )

        self.assertTrue(engine.by_id[left].down)
        self.assertEqual(engine.sender.calls, [])
        self.assertEqual(len(api.calls), 1)

        engine.tick()

        self.assertEqual(engine.sender.calls, [("pulse", left)])

    def test_injected_or_self_marked_mouse_events_are_ignored_and_chained(self):
        engine = self.make_engine()
        api = HookChainApi()
        left = InputId("mouse", VK_LBUTTON)

        injected_result = self.mouse_event(
            engine,
            api,
            auto_clicker.WM_LBUTTONDOWN,
            VK_LBUTTON,
            flags=auto_clicker.LLMHF_INJECTED,
        )
        marked_result = self.mouse_event(
            engine,
            api,
            auto_clicker.WM_LBUTTONDOWN,
            VK_LBUTTON,
            marker=auto_clicker.INPUT_MARKER,
        )

        self.assertFalse(engine.by_id[left].down)
        self.assertEqual((injected_result, marked_result), (api.sentinel, api.sentinel))


class EngineCaptureTests(EngineTestCase):
    def test_capture_works_while_stopped_and_reports_captured_input_id(self):
        engine = self.make_engine()
        captured = []
        engine.on_capture = captured.append

        engine.set_capture(True)
        engine.handle_down(InputId("key", 0x5A), injected=False)

        custom = InputId("key", 0x5A)
        self.assertFalse(engine.running)
        self.assertFalse(engine.capture_mode)
        self.assertTrue(engine.by_id[custom].enabled)
        self.assertEqual(captured, [custom])

    def test_capture_supports_each_mouse_button_without_duplicates(self):
        for input_id in MOUSE_IDS:
            with self.subTest(input_id=input_id):
                engine = self.make_engine()
                if input_id in engine.by_id:
                    engine.by_id[input_id].enabled = False
                before_count = len(engine.items)

                engine.set_capture(True)
                engine.handle_down(input_id, injected=False)

                self.assertTrue(engine.by_id[input_id].enabled)
                expected_count = before_count if input_id in MOUSE_IDS[:2] else before_count + 1
                self.assertEqual(len(engine.items), expected_count)

    def test_injected_input_is_ignored_while_capture_remains_active(self):
        engine = self.make_engine()
        custom = InputId("key", 0x5A)

        engine.set_capture(True)
        engine.handle_down(custom, injected=True)

        self.assertTrue(engine.capture_mode)
        self.assertNotIn(custom, engine.by_id)

    def test_capture_disables_repeats_and_captured_down_does_not_become_held(self):
        engine = self.make_engine(running=True)

        engine.set_capture(True)
        engine.tick()
        engine.handle_down(Q, injected=False)
        engine.test_clock.set(1.0)
        engine.tick()

        self.assertEqual(engine.sender.clicks, [])
        self.assertFalse(engine.by_id[Q].down)


if __name__ == "__main__":
    unittest.main()
