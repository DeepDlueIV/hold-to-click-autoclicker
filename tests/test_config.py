import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import auto_clicker
from auto_clicker import (
    App,
    DEFAULT_INPUT_IDS,
    Engine,
    InputId,
    VK_LBUTTON,
    VK_RBUTTON,
    load_config,
    save_config,
    sanitize_items,
)


class FakeVariable:
    def __init__(self, value=False):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeWidget:
    def __init__(self, *_args, command=None, **_kwargs):
        self.children = {}
        self.command = command

    def destroy(self):
        pass

    def pack(self, **_kwargs):
        pass


def item_ids(items):
    return [item.input_id for item in items]


class ConfigMigrationTests(unittest.TestCase):
    def test_missing_left_mouse_is_restored_without_losing_custom_items(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "type": "mouse",
                                "code": VK_RBUTTON,
                                "name": "Right Mouse",
                                "enabled": True,
                            },
                            {
                                "type": "key",
                                "code": 0x5A,
                                "name": "Z",
                                "enabled": True,
                            },
                        ],
                        "interval_ms": 94,
                    }
                ),
                encoding="utf-8",
            )

            config = load_config(path)

        self.assertIn(InputId("mouse", VK_LBUTTON), item_ids(config.items))
        self.assertIn(InputId("mouse", VK_RBUTTON), item_ids(config.items))
        self.assertIn(InputId("key", 0x5A), item_ids(config.items))
        self.assertEqual(config.interval_ms, 94)

    def test_only_dict_values_are_treated_as_raw_items(self):
        raw_items = [
            None,
            ["key", 0x58],
            "not an item",
            {"type": "key", "code": 0x5A},
        ]

        items = sanitize_items(raw_items)

        self.assertEqual(
            item_ids(items),
            [*DEFAULT_INPUT_IDS, InputId("key", 0x5A)],
        )

    def test_key_code_is_an_exact_int_from_1_through_254(self):
        raw_items = [
            {"type": "key", "code": 3},
            {"type": "key", "code": 254},
            *(
                {"type": "key", "code": code}
                for code in (True, False, 0, 255, -1, 1.5, "90", None)
            ),
        ]

        items = sanitize_items(raw_items)

        custom_ids = item_ids(items)[len(DEFAULT_INPUT_IDS):]
        self.assertEqual(
            custom_ids,
            [InputId("key", 3), InputId("key", 254)],
        )

    def test_mouse_code_accepts_only_the_five_supported_buttons(self):
        raw_items = [
            *(
                {"type": "mouse", "code": code}
                for code in (1, 2, 4, 5, 6)
            ),
            *(
                {"type": "mouse", "code": code}
                for code in (True, 0, 3, 7, 255, "4", None)
            ),
        ]

        items = sanitize_items(raw_items)

        mouse_ids = [item.input_id for item in items if item.type == "mouse"]
        self.assertEqual(
            mouse_ids,
            [
                InputId("mouse", 1),
                InputId("mouse", 2),
                InputId("mouse", 4),
                InputId("mouse", 5),
                InputId("mouse", 6),
            ],
        )

    def test_item_type_must_be_key_or_mouse(self):
        raw_items = [
            {},
            {"code": 0x5A},
            {"type": None, "code": 0x5A},
            {"type": "keyboard", "code": 0x5A},
            {"type": "Mouse", "code": VK_LBUTTON},
        ]

        items = sanitize_items(raw_items)

        self.assertEqual(item_ids(items), list(DEFAULT_INPUT_IDS))

    def test_identity_uses_type_and_code_together(self):
        items = sanitize_items(
            [
                {"type": "mouse", "code": VK_LBUTTON},
                {"type": "key", "code": VK_LBUTTON},
            ]
        )

        ids = item_ids(items)
        self.assertIn(InputId("mouse", VK_LBUTTON), ids)
        self.assertIn(InputId("key", VK_LBUTTON), ids)
        self.assertEqual(ids.count(InputId("mouse", VK_LBUTTON)), 1)
        self.assertEqual(ids.count(InputId("key", VK_LBUTTON)), 1)

    def test_first_valid_duplicate_wins(self):
        items = sanitize_items(
            [
                {"type": "mouse", "code": VK_RBUTTON, "enabled": False},
                {"type": "mouse", "code": VK_RBUTTON, "enabled": True},
                {"type": "key", "code": 0x5A, "enabled": False},
                {"type": "key", "code": 0x5A, "enabled": True},
            ]
        )

        by_id = {item.input_id: item for item in items}
        self.assertEqual(item_ids(items).count(InputId("mouse", VK_RBUTTON)), 1)
        self.assertEqual(item_ids(items).count(InputId("key", 0x5A)), 1)
        self.assertFalse(by_id[InputId("mouse", VK_RBUTTON)].enabled)
        self.assertFalse(by_id[InputId("key", 0x5A)].enabled)

    def test_names_are_always_recomputed_canonically(self):
        items = sanitize_items(
            [
                {"type": "mouse", "code": VK_LBUTTON, "name": "Подмена"},
                {"type": "mouse", "code": 4, "name": "Wrong"},
                {"type": "key", "code": 0x5A, "name": "Wrong"},
                {"type": "key", "code": 0x58},
            ]
        )

        names = {item.input_id: item.name for item in items}
        self.assertEqual(names[InputId("mouse", VK_LBUTTON)], "Left Mouse")
        self.assertEqual(names[InputId("mouse", 4)], "Middle Mouse")
        self.assertEqual(names[InputId("key", 0x5A)], "Z")
        self.assertEqual(names[InputId("key", 0x58)], "X")

    def test_enabled_accepts_only_exact_bool_otherwise_true(self):
        raw_items = [
            {"type": "key", "code": 0x5A, "enabled": False},
            {"type": "key", "code": 0x58, "enabled": True},
            *(
                {"type": "key", "code": code, "enabled": enabled}
                for code, enabled in zip(
                    (0x59, 0x56, 0x55, 0x54, 0x50, 0x4F),
                    (0, 1, None, "false", [], {}),
                )
            ),
        ]

        by_id = {item.input_id: item for item in sanitize_items(raw_items)}

        self.assertIs(by_id[InputId("key", 0x5A)].enabled, False)
        self.assertIs(by_id[InputId("key", 0x58)].enabled, True)
        for code in (0x59, 0x56, 0x55, 0x54, 0x50, 0x4F):
            with self.subTest(code=code):
                self.assertIs(by_id[InputId("key", code)].enabled, True)

    def test_interval_accepts_only_exact_int_in_range_otherwise_100(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            for configured, expected in (
                (1, 1),
                (94, 94),
                (60000, 60000),
                (0, 100),
                (60001, 100),
                (-1, 100),
                ("94", 100),
                (True, 100),
                (False, 100),
                (None, 100),
                (1.5, 100),
                ([], 100),
                ({}, 100),
            ):
                with self.subTest(configured=configured):
                    path.write_text(
                        json.dumps({"items": [], "interval_ms": configured}),
                        encoding="utf-8",
                    )
                    self.assertEqual(load_config(path).interval_ms, expected)

    def test_malformed_or_missing_items_safely_produce_defaults(self):
        payloads = (
            {},
            [],
            {"items": None},
            {"items": {}},
            {"items": "bad"},
            {"items": 42},
            {"items": [{"type": "key"}]},
            {"items": [{"type": "mouse", "code": None}]},
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            for payload in payloads:
                with self.subTest(payload=payload):
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    self.assertEqual(
                        item_ids(load_config(path).items),
                        list(DEFAULT_INPUT_IDS),
                    )

    def test_legacy_hotkey_is_read_but_never_saved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "type": "key",
                                "code": 0x5A,
                                "name": "Untrusted",
                                "enabled": False,
                            }
                        ],
                        "interval_ms": 94,
                        "hotkey_vk": 0x76,
                    }
                ),
                encoding="utf-8",
            )

            config = load_config(path)
            custom = next(
                item for item in config.items
                if item.input_id == InputId("key", 0x5A)
            )
            custom.name = "Changed after load"
            save_config(path, config)
            saved = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(set(saved), {"items", "interval_ms"})
        self.assertEqual(saved["interval_ms"], 94)
        self.assertNotIn("hotkey_vk", saved)
        for raw_item in saved["items"]:
            with self.subTest(raw_item=raw_item):
                self.assertEqual(
                    set(raw_item),
                    {"type", "code", "name", "enabled"},
                )
        saved_z = next(item for item in saved["items"] if item["code"] == 0x5A)
        self.assertEqual(saved_z["name"], "Z")

    def test_write_failure_preserves_target_and_cleans_temp_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            target = directory / "auto_clicker_config.json"
            target.write_bytes(b"original config bytes\r\n")
            state = load_config(directory / "missing.json")
            state.interval_ms = 321
            temp_path = directory / ".auto_clicker_config.json.write.tmp"
            faulting_file = mock.MagicMock()
            faulting_file.name = str(temp_path)
            faulting_file.__enter__.return_value = faulting_file
            faulting_file.write.side_effect = OSError("injected write failure")
            fake_tempfile = mock.Mock()

            def make_faulting_temp_file(**_kwargs):
                temp_path.write_bytes(b"partial temporary bytes")
                return faulting_file

            fake_tempfile.NamedTemporaryFile.side_effect = make_faulting_temp_file
            with mock.patch.object(
                auto_clicker,
                "tempfile",
                fake_tempfile,
                create=True,
            ):
                save_config(target, state)

            self.assertEqual(target.read_bytes(), b"original config bytes\r\n")
            self.assertFalse(temp_path.exists())
            fake_tempfile.NamedTemporaryFile.assert_called_once()

    def test_replace_failure_preserves_round_trip_with_same_numeric_code(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            target = directory / "auto_clicker_config.json"
            target.write_text(
                json.dumps(
                    {
                        "items": [{"type": "key", "code": VK_LBUTTON}],
                        "interval_ms": 94,
                    }
                ),
                encoding="utf-8",
            )
            state = load_config(target)
            save_config(target, state)

            round_tripped = load_config(target)
            ids = item_ids(round_tripped.items)
            self.assertEqual(ids.count(InputId("mouse", VK_LBUTTON)), 1)
            self.assertEqual(ids.count(InputId("key", VK_LBUTTON)), 1)
            stable_bytes = target.read_bytes()
            state.interval_ms = 95

            with mock.patch.object(
                auto_clicker.os,
                "replace",
                side_effect=OSError("injected replace failure"),
            ):
                save_config(target, state)

            self.assertEqual(target.read_bytes(), stable_bytes)
            self.assertEqual(list(directory.iterdir()), [target])

    def test_engine_initializes_from_app_config_with_pair_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [
                            {"type": "key", "code": VK_LBUTTON},
                            {"type": "key", "code": 0x5A},
                        ],
                        "interval_ms": 94,
                        "hotkey_vk": 0x76,
                    }
                ),
                encoding="utf-8",
            )

            engine = Engine(config_path=path)

        self.assertEqual(engine.interval_ms, 94)
        self.assertFalse(hasattr(engine, "hotkey_vk"))
        self.assertEqual(set(engine.by_id), set(item_ids(engine.items)))
        self.assertIn(InputId("mouse", VK_LBUTTON), engine.by_id)
        self.assertIn(InputId("key", VK_LBUTTON), engine.by_id)
        self.assertIn(InputId("key", 0x5A), engine.by_id)
        self.assertFalse(hasattr(engine, "by_code"))

    def test_engine_protects_defaults_but_removes_custom_items(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [{"type": "key", "code": 0x5A}],
                        "interval_ms": 100,
                    }
                ),
                encoding="utf-8",
            )
            engine = Engine(config_path=path)

        left_mouse = InputId("mouse", VK_LBUTTON)
        custom_z = InputId("key", 0x5A)
        self.assertFalse(engine.remove_item(left_mouse))
        self.assertIn(left_mouse, engine.by_id)
        self.assertIn(left_mouse, item_ids(engine.items))
        self.assertTrue(engine.remove_item(custom_z))
        self.assertNotIn(custom_z, engine.by_id)
        self.assertNotIn(custom_z, item_ids(engine.items))

    def test_legacy_remove_by_code_rejects_ambiguous_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [{"type": "key", "code": VK_LBUTTON}],
                        "interval_ms": 100,
                    }
                ),
                encoding="utf-8",
            )
            engine = Engine(config_path=path)

        mouse_id = InputId("mouse", VK_LBUTTON)
        key_id = InputId("key", VK_LBUTTON)
        self.assertFalse(engine.remove_item(VK_LBUTTON))
        self.assertIn(mouse_id, engine.by_id)
        self.assertIn(key_id, engine.by_id)
        self.assertFalse(engine.remove_item(mouse_id))
        self.assertIn(key_id, engine.by_id)
        self.assertTrue(engine.remove_item(key_id))
        self.assertIn(mouse_id, engine.by_id)
        self.assertNotIn(key_id, engine.by_id)

    def test_engine_state_lookup_uses_pair_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [{"type": "key", "code": VK_LBUTTON}],
                        "interval_ms": 100,
                    }
                ),
                encoding="utf-8",
            )
            engine = Engine(config_path=path)

        mouse_item = engine.by_id[InputId("mouse", VK_LBUTTON)]
        key_item = engine.by_id[InputId("key", VK_LBUTTON)]
        engine._mouse_down(VK_LBUTTON)
        self.assertTrue(mouse_item.down)
        self.assertFalse(key_item.down)
        engine._mouse_up(VK_LBUTTON)
        engine._key_down(VK_LBUTTON)
        self.assertFalse(mouse_item.down)
        self.assertTrue(key_item.down)

    def test_engine_add_item_uses_pair_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing.json"
            engine = Engine(config_path=path)

        engine.add_item(VK_LBUTTON, "key")

        self.assertIn(InputId("mouse", VK_LBUTTON), engine.by_id)
        self.assertIn(InputId("key", VK_LBUTTON), engine.by_id)
        self.assertEqual(
            item_ids(engine.items).count(InputId("key", VK_LBUTTON)),
            1,
        )

    def test_engine_capture_uses_pair_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing.json"
            engine = Engine(config_path=path)
        engine.capture_mode = True

        engine._capture(VK_LBUTTON, "key")

        self.assertFalse(engine.capture_mode)
        self.assertIn(InputId("mouse", VK_LBUTTON), engine.by_id)
        self.assertIn(InputId("key", VK_LBUTTON), engine.by_id)

    def test_ui_mutations_keep_same_code_identities_separate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "auto_clicker_config.json"
            path.write_text(
                json.dumps(
                    {
                        "items": [{"type": "key", "code": VK_LBUTTON}],
                        "interval_ms": 100,
                    }
                ),
                encoding="utf-8",
            )
            engine = Engine(config_path=path)

        app = App.__new__(App)
        app.engine = engine
        app.inner = FakeWidget()
        app.row_vars = {}
        checkbuttons = []

        def make_checkbutton(*args, **kwargs):
            widget = FakeWidget(*args, **kwargs)
            checkbuttons.append(widget)
            return widget

        def make_button(*args, **kwargs):
            return FakeWidget(*args, **kwargs)

        with (
            mock.patch.object(auto_clicker.tk, "BooleanVar", FakeVariable),
            mock.patch.object(
                auto_clicker.ttk,
                "Frame",
                side_effect=lambda *args, **kwargs: FakeWidget(*args, **kwargs),
            ),
            mock.patch.object(
                auto_clicker.ttk,
                "Checkbutton",
                side_effect=make_checkbutton,
            ),
            mock.patch.object(
                auto_clicker.ttk,
                "Button",
                side_effect=make_button,
            ),
        ):
            app.build_list()

        mouse_id = InputId("mouse", VK_LBUTTON)
        key_id = InputId("key", VK_LBUTTON)
        mouse_index = item_ids(engine.items).index(mouse_id)
        self.assertEqual(set(app.row_vars), set(item_ids(engine.items)))

        mouse_var = app.row_vars[mouse_id]
        key_var = app.row_vars[key_id]
        self.assertNotIn(mouse_id, app.remove_buttons)
        self.assertEqual(set(app.remove_buttons), {key_id})
        mouse_var.set(False)
        with mock.patch.object(auto_clicker, "save_config"):
            checkbuttons[mouse_index].command()
            self.assertFalse(engine.by_id[mouse_id].enabled)
            self.assertTrue(engine.by_id[key_id].enabled)
            app.set_all(True)
            self.assertTrue(mouse_var.get())
            self.assertTrue(key_var.get())

            app.build_list = mock.Mock()
            self.assertIn(mouse_id, engine.by_id)
            self.assertIn(key_id, engine.by_id)
            self.assertTrue(app.remove_buttons[key_id].command())
            self.assertIn(mouse_id, engine.by_id)
            self.assertNotIn(key_id, engine.by_id)


if __name__ == "__main__":
    unittest.main()
