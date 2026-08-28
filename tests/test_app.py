import inspect
import json
import logging
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tkinter as tk

import auto_clicker
from auto_clicker import App, Engine, InputDeliveryError, InputId, VK_LBUTTON
from tests.helpers import RecordingSender


Q = InputId("key", 0x51)


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


class AppTestCase(unittest.TestCase):
    def make_hidden_app(
        self,
        *,
        items=None,
        interval_ms=100,
        start_error=None,
        logger=None,
    ):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        config_path = Path(temporary.name) / "config.json"
        if items is not None:
            config_path.write_text(
                json.dumps({"items": items, "interval_ms": interval_ms}),
                encoding="utf-8",
            )
        elif interval_ms != 100:
            config_path.write_text(
                json.dumps({"items": [], "interval_ms": interval_ms}),
                encoding="utf-8",
            )
        engine = Engine(
            config_path=config_path,
            sender=RecordingSender(),
            own_window_active=lambda: False,
        )
        engine.start = mock.Mock(side_effect=start_error)
        root = tk.Tk()
        root.withdraw()

        def destroy_root():
            try:
                if root.winfo_exists():
                    root.destroy()
            except tk.TclError:
                pass

        self.addCleanup(destroy_root)
        dialogs = mock.Mock()
        app = App(
            root,
            engine=engine,
            config_path=config_path,
            dialogs=dialogs,
            logger=logger,
        )

        def close_app():
            try:
                if root.winfo_exists():
                    app.on_close()
            except tk.TclError:
                pass

        # Сначала штатно отменяем Tk after callbacks; raw destroy выше — fallback.
        self.addCleanup(close_app)
        return root, app, dialogs, config_path

class AppSmokeTests(AppTestCase):
    def test_fixture_closes_app_before_raw_tk_destroy(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        app.on_close = mock.Mock(wraps=app.on_close)

        self.doCleanups()

        app.on_close.assert_called_once_with()

    def test_ui_has_no_hotkey_and_capture_uses_full_handler(self):
        _root, app, _dialogs, _path = self.make_hidden_app()

        self.assertNotIn("F6", app.hint_var.get())
        self.assertNotIn("hotkey", inspect.getsource(App).lower())
        self.assertEqual(app.engine.on_capture.__self__, app)
        self.assertEqual(
            app.engine.on_capture.__func__,
            app.on_capture.__func__,
        )

    def test_start_and_stop_are_controlled_only_by_visible_button(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        app.engine.toggle_running = mock.Mock(
            side_effect=AssertionError("legacy toggle must not be used")
        )
        original_set_running = app.engine.set_running
        app.engine.set_running = mock.Mock(wraps=original_set_running)

        app.start_btn.invoke()
        self.assertEqual(app.status_var.get(), "RUNNING")
        app.start_btn.invoke()
        self.assertEqual(app.status_var.get(), "STOPPED")

        self.assertEqual(
            app.engine.set_running.call_args_list,
            [mock.call(True), mock.call(False)],
        )
        app.engine.toggle_running.assert_not_called()

    def test_default_rows_have_no_remove_control_but_custom_rows_do(self):
        custom = InputId("key", 0x5A)
        _root, app, _dialogs, _path = self.make_hidden_app(
            items=[{"type": custom.type, "code": custom.code}]
        )

        self.assertEqual(set(app.remove_buttons), {custom})
        self.assertNotIn(InputId("mouse", VK_LBUTTON), app.remove_buttons)

    def test_capture_last_ten_seconds_and_completion_updates_and_saves(self):
        root, app, _dialogs, config_path = self.make_hidden_app()
        captured = InputId("key", 0x5A)
        self.assertFalse(app.engine.running)
        original_after = root.after

        with mock.patch.object(root, "after", wraps=original_after) as after:
            app.begin_capture()

        after.assert_any_call(10_000, app.end_capture_if_idle)
        self.assertTrue(app.engine.capture_mode)
        self.assertNotIn(captured, app.row_vars)

        worker = threading.Thread(
            target=app.engine.handle_down,
            args=(captured,),
            kwargs={"injected": False},
        )
        worker.start()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertNotIn(captured, app.row_vars)

        app._drain_ui_queue()

        self.assertIn(captured, app.row_vars)
        self.assertFalse(app.engine.capture_mode)
        self.assertEqual(app.capture_btn.cget("text"), "Add button")
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        saved_item = next(
            item
            for item in saved["items"]
            if (item["type"], item["code"]) == (captured.type, captured.code)
        )
        self.assertTrue(saved_item["enabled"])

    def test_engine_scheduler_never_runs_ui_callback_in_worker_thread(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        calls = []
        ui_thread = threading.get_ident()

        worker = threading.Thread(
            target=app.engine.callback_scheduler,
            args=(lambda value: calls.append((threading.get_ident(), value)), "ok"),
        )
        worker.start()
        worker.join(timeout=2)

        self.assertEqual(calls, [])
        app._drain_ui_queue()
        self.assertEqual(calls, [(ui_thread, "ok")])

    def test_hook_install_failure_is_russian_and_blocks_start_and_capture(self):
        _root, app, dialogs, _path = self.make_hidden_app(
            start_error=OSError("Windows error 126")
        )

        app.engine.start.assert_called_once_with()
        self.assertIn("disabled", app.start_btn.state())
        self.assertIn("disabled", app.capture_btn.state())
        self.assertTrue(dialogs.showerror.called)
        message = " ".join(str(arg) for arg in dialogs.showerror.call_args.args)
        self.assertIn("Не удалось", message)
        self.assertNotIn("F6", message)

    def test_close_orders_shutdown_save_destroy_even_when_shutdown_fails(self):
        root, app, dialogs, _path = self.make_hidden_app()
        calls = []

        def shutdown():
            calls.append("shutdown")
            raise OSError("hook removal failed")

        def save(*_args, **_kwargs):
            calls.append("save")
            return False

        def destroy():
            calls.append("destroy")

        app.engine.shutdown = shutdown
        with (
            mock.patch.object(auto_clicker, "save_config", side_effect=save),
            mock.patch.object(root, "destroy", side_effect=destroy),
        ):
            app.on_close()

        self.assertEqual(calls, ["shutdown", "save", "destroy"])
        self.assertTrue(dialogs.showerror.called)

    def test_toggle_remove_and_set_all_persist(self):
        custom = InputId("key", 0x5A)
        _root, app, _dialogs, _path = self.make_hidden_app(
            items=[{"type": custom.type, "code": custom.code}]
        )
        app._persist = mock.Mock(return_value=True)

        custom_var = app.row_vars[custom]
        custom_var.set(False)
        app.on_toggle(custom, custom_var)
        app.set_all(True)
        app.on_remove(custom)

        self.assertEqual(app._persist.call_count, 3)
        self.assertNotIn(custom, app.engine.by_id)


class IntervalFieldTests(AppTestCase):
    def test_wheel_applies_immediately_and_ctrl_changes_exactly_ten_ms(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        app._persist = mock.Mock(return_value=True)

        app.on_wheel(SimpleNamespace(delta=120, state=0))
        self.assertEqual(app.engine.interval_ms, 99)
        app.on_wheel(SimpleNamespace(delta=-120, state=0x0004))

        self.assertEqual(app.engine.interval_ms, 109)
        self.assertEqual(app.interval_var.get(), "109")
        self.assertEqual(app._persist.call_count, 2)

    def test_invalid_empty_and_out_of_range_restore_last_valid_value(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        app.interval_var.set("321")
        app.on_interval_change()
        self.assertEqual(app.engine.interval_ms, 321)

        for invalid in ("", "not-a-number", "0", "60001", "-5"):
            with self.subTest(invalid=invalid):
                app.interval_var.set(invalid)
                app.on_interval_change()
                self.assertEqual(app.interval_var.get(), "321")
                self.assertEqual(app.engine.interval_ms, 321)

        app.interval_var.set("60000")
        app.on_interval_change()
        self.assertEqual(app.engine.interval_ms, 60000)

    def test_wheel_and_text_update_interval_under_lock_and_wake_worker(self):
        _root, app, _dialogs, _path = self.make_hidden_app()
        lock_states = []

        class WakeProbe:
            def set(_self):
                lock_states.append(app.engine.lock._is_owned())

        app.engine.wake_event = WakeProbe()
        app._persist = mock.Mock(return_value=True)

        app.on_wheel(SimpleNamespace(delta=120, state=0))
        app.interval_var.set("25")
        app.on_interval_change()

        self.assertEqual(lock_states, [True, True])

    def test_interval_change_wakes_real_worker_before_old_poll_timeout(self):
        class ObservedEvent(threading.Event):
            def __init__(self):
                super().__init__()
                self.wait_started = threading.Event()
                self.first_wait_returned = threading.Event()
                self.wait_results = []

            def wait(self, timeout=None):
                self.wait_started.set()
                result = super().wait(timeout)
                self.wait_results.append((timeout, result))
                self.first_wait_returned.set()
                return result

        class SignallingSender(RecordingSender):
            def __init__(self):
                super().__init__()
                self.repeated = threading.Event()

            def pulse_while_held(self, input_id):
                super().pulse_while_held(input_id)
                if len(self.pulses) >= 2:
                    self.repeated.set()

        _root, app, _dialogs, _path = self.make_hidden_app(interval_ms=60_000)
        sender = SignallingSender()
        app.engine.sender = sender
        app.engine.set_running(True)
        app.engine.handle_down(Q, injected=False)
        observed = ObservedEvent()
        app.engine.wake_event = observed
        app._persist = mock.Mock(return_value=True)
        app.engine.start_worker()
        self.addCleanup(app.engine.shutdown)
        self.assertTrue(observed.wait_started.wait(1))

        app.interval_var.set("1")
        app.on_interval_change()

        self.assertTrue(observed.first_wait_returned.wait(1))
        self.assertEqual(observed.wait_results[0], (0.05, True))
        self.assertTrue(sender.repeated.wait(1))


class LoggingAndErrorTests(AppTestCase):
    def make_logger(self):
        logger = logging.Logger(f"test-app-{id(self)}")
        handler = ListHandler()
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        return logger, handler

    def assert_structured(self, message):
        for fragment in ("action=", "reason=", "result=", "next step="):
            self.assertIn(fragment, message)

    def test_representative_hook_config_and_fatal_logs_are_structured(self):
        logger, handler = self.make_logger()
        with tempfile.TemporaryDirectory() as temp_dir:
            malformed = Path(temp_dir) / "broken.json"
            malformed.write_text("{broken", encoding="utf-8")
            auto_clicker.load_config(malformed, logger=logger)

        _root, app, dialogs, _path = self.make_hidden_app(logger=logger)
        error = InputDeliveryError(
            action="отправка пары DOWN+UP",
            reason="тестовая ошибка",
            expected=2,
            sent=0,
            win_error=5,
            result="ввод не доставлен",
            next_step="остановить генерацию",
        )
        app.engine.fatal_error = error
        app.engine.running = False
        app.on_fatal_error(error)

        config_record = next(m for m in handler.messages if "чтение конфигурации" in m)
        hook_record = next(m for m in handler.messages if "установка hooks" in m)
        fatal_record = next(m for m in handler.messages if "SendInput" in m)
        self.assert_structured(config_record)
        self.assert_structured(hook_record)
        self.assert_structured(fatal_record)
        self.assertTrue(dialogs.showerror.called)

    def test_file_logger_includes_timestamp_and_runtime_log_name(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "auto_clicker.log"
            logger = logging.Logger(f"file-app-{id(self)}")
            auto_clicker.configure_logging(log_path=log_path, logger=logger)
            auto_clicker.log_event(
                logger,
                logging.INFO,
                action="запуск",
                reason="пользователь открыл программу",
                result="инициализация начата",
                next_step="установить hooks",
            )
            for handler in logger.handlers:
                handler.flush()
            text = log_path.read_text(encoding="utf-8")
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)

        self.assertRegex(text, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        self.assertIn("action=запуск", text)
        self.assertEqual(auto_clicker.LOG_PATH.name, "auto_clicker.log")

    def test_unwritable_save_logs_error_and_leaves_ui_usable(self):
        logger, handler = self.make_logger()
        _root, app, _dialogs, _path = self.make_hidden_app(logger=logger)
        with mock.patch.object(
            auto_clicker.tempfile,
            "NamedTemporaryFile",
            side_effect=OSError("read only"),
        ):
            saved = app._persist()

        self.assertFalse(saved)
        self.assertNotIn("disabled", app.start_btn.state())
        record = next(m for m in handler.messages if "сохранение конфигурации" in m)
        self.assert_structured(record)

    def test_close_log_reports_shutdown_and_save_failures_truthfully(self):
        logger, handler = self.make_logger()
        root, app, _dialogs, _path = self.make_hidden_app(logger=logger)
        app.engine.shutdown = mock.Mock(side_effect=OSError("hook failure"))
        app._persist = mock.Mock(return_value=False)

        with mock.patch.object(root, "destroy"):
            app.on_close()

        shutdown_records = [
            message for message in handler.messages
            if "action=shutdown" in message
        ]
        final_record = shutdown_records[-1]
        self.assertIn("hooks не сняты", final_record)
        self.assertIn("конфигурация не сохранена", final_record)
        self.assertNotIn("конфигурация сохранена", final_record)


class DocumentationTests(unittest.TestCase):
    def test_readme_does_not_instruct_f6_start_or_stop(self):
        readme = Path(auto_clicker.__file__).with_name("README.md").read_text(
            encoding="utf-8"
        )
        lowered = readme.lower()

        self.assertNotRegex(lowered, r"f6[^\n]*(start|stop|включ|выключ)")
        self.assertNotRegex(lowered, r"(start|stop|горяч)[^\n]*f6")
        self.assertIn("start/stop", lowered)
        self.assertIn("visible application window", lowered)


if __name__ == "__main__":
    unittest.main()
