# Reliable Windows Auto Clicker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Исправить Auto Clicker так, чтобы физически удерживаемые клавиши и кнопки мыши надёжно создавали завершённые повторы, а новый проверенный `dist/AutoClicker.exe` работал без F6 и без изменения Windows.

**Architecture:** Сохранить один production-модуль `auto_clicker.py`, но отделить внутри него WinAPI-границу (`WinInputSender`), конфигурацию, состояние `Engine` и Tkinter UI. Все внешние зависимости движка передавать через конструктор, чтобы RED–GREEN тесты проверяли реальную логику без отправки ввода на рабочий стол; отдельные Windows-тесты проверят реальные хуки и структуры.

**Tech Stack:** Python 3.14, стандартные `ctypes`, `tkinter`, `unittest`, Win32 `SetWindowsHookExW`/`SendInput`, PyInstaller 6.21.

---

## Карта файлов

- Modify: `auto_clicker.py` — WinAPI bindings, конфигурация, движок, UI, безопасный self-test.
- Modify: `README.txt` — фактическое поведение без F6, инструкция запуска и физической проверки.
- Modify: `AutoClicker.spec` — только если self-test или данные сборки потребуют явной настройки; новых библиотек не добавлять.
- Create: `tests/__init__.py` — пакет тестов.
- Create: `tests/helpers.py` — `RecordingSender`, временная конфигурация и управляемые часы.
- Create: `tests/test_winapi.py` — структуры, scan codes, пары DOWN/UP, установка хуков.
- Create: `tests/test_config.py` — миграция и санитаризация JSON.
- Create: `tests/test_engine.py` — физическое состояние, ритм повторов, Start/Stop, capture.
- Create: `tests/test_app.py` — Tkinter smoke-тесты без реального ввода.
- Create: `tests/test_selftest.py` — безопасный контракт `--selftest`.
- Create: `tests/test_windows_integration.py` — реальная доставка пар `SendInput` локальному Windows-приёмнику.
- Create: `tests/input_receiver.py` — переиспользуемое тестовое окно-приёмник.
- Create: `tests/manual_input_probe.py` — безопасный локальный приёмник для финального физического теста клавиатуры и ЛКМ.

## Checkpoint 1 — WinAPI и конфигурация (10% → 30%)

### Task 1: Корректные 64-битные WinAPI bindings и завершённый ввод

**Files:**
- Modify: `auto_clicker.py:29-113`
- Create: `tests/__init__.py`
- Create: `tests/helpers.py`
- Create: `tests/test_winapi.py`

- [ ] **Step 1: Создать минимальный Windows regression test установки хуков**

```python
class HookInstallationTests(unittest.TestCase):
    def test_keyboard_and_mouse_hooks_return_handles(self):
        engine = Engine()
        try:
            engine._install_hooks()
            self.assertTrue(engine.kb_hook)
            self.assertTrue(engine.ms_hook)
        finally:
            engine._remove_hooks()
```

- [ ] **Step 2: Запустить RED для подтверждённой ошибки**

Run: `python -m unittest tests.test_winapi.HookInstallationTests.test_keyboard_and_mouse_hooks_return_handles -v`

Expected: FAIL; текущие `kb_hook` и `ms_hook` равны `0` (Windows error 126).

- [ ] **Step 3: Задать точные WinAPI типы и структуры**

Implementation contract:

```python
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]

class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]
```

Set `argtypes/restype` for `GetModuleHandleW`, `SetWindowsHookExW`, `UnhookWindowsHookEx`, `CallNextHookEx`, `SendInput`, `MapVirtualKeyW`, `GetForegroundWindow`, and `GetWindowThreadProcessId`. Keep the existing `_install_hooks()`/`_remove_hooks()` names so the regression targets the same boundary before and after the fix. `_install_hooks()` must atomically remove the first hook and raise `OSError` if the second fails.

- [ ] **Step 4: Запустить тест установки хуков и подтвердить GREEN**

Run: `python -m unittest tests.test_winapi.HookInstallationTests.test_keyboard_and_mouse_hooks_return_handles -v`

Expected: PASS with two non-zero handles.

- [ ] **Step 5: Добавить RED-тесты scan-code пары и компенсирующего UP**

```python
def test_q_click_is_scan_code_down_then_up(self):
    sender = WinInputSender(send_api=recording_send_api)
    sender.click(InputId("key", 0x51))
    self.assertEqual(sent_flags, [KEYEVENTF_SCANCODE,
                                  KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP])
    self.assertTrue(all(extra == INPUT_MARKER for extra in sent_extra_info))

def test_right_arrow_click_sets_extended_key_flag(self):
    sender = WinInputSender(send_api=recording_send_api)
    sender.click(InputId("key", VK_RIGHT))
    self.assertTrue(sent_flags[0] & KEYEVENTF_EXTENDEDKEY)
    self.assertTrue(sent_flags[1] & KEYEVENTF_EXTENDEDKEY)

def test_partial_down_is_compensated_with_up(self):
    sender = WinInputSender(send_api=PartialThenCompleteSendApi(), logger=recording_logger)
    sender.click(InputId("key", 0x51))
    self.assertEqual(sender.api.calls[-1], ["UP"])
    self.assertLogContains(recording_logger, expected=2, sent=1,
                           win_error=sender.api.partial_error)
```

- [ ] **Step 6: Реализовать `InputId` и `WinInputSender` минимально для GREEN**

Contract:

```python
@dataclass(frozen=True)
class InputId:
    type: str
    code: int

class WinInputSender:
    def click(self, input_id: InputId) -> None: ...  # SendInput([DOWN, UP])
    def release(self, input_id: InputId) -> None: ...
```

Keyboard packets use `MAPVK_VK_TO_VSC_EX`, `KEYEVENTF_SCANCODE`, and `KEYEVENTF_EXTENDEDKEY` when needed. Mouse supports exactly left, right, middle, X1, X2. Every incomplete call logs action, reason, expected count, sent count, Windows error code, result, and next step even when recovery succeeds. A partial pair sends a standalone UP; failure of that UP raises `InputDeliveryError`.

- [ ] **Step 7: Запустить все WinAPI-тесты**

Run: `python -m unittest tests.test_winapi -v`

Expected: PASS, no real click or key is emitted except the hook install/remove check.

- [ ] **Step 8: Зафиксировать checkpoint**

```powershell
git add auto_clicker.py tests
git commit -m "fix: define reliable Windows input boundary"
```

### Task 2: Миграция конфигурации и восстановление ЛКМ

**Files:**
- Modify: `auto_clicker.py:115-239`
- Create: `tests/test_config.py`

- [ ] **Step 1: Написать RED-тест текущей пользовательской конфигурации без ЛКМ**

```python
def test_missing_left_mouse_is_restored_without_losing_custom_items(self):
    path = write_config({"items": [right_mouse(), key("Z")], "interval_ms": 94})
    config = load_config(path)
    self.assertIn(InputId("mouse", VK_LBUTTON), ids(config.items))
    self.assertIn(InputId("key", 0x5A), ids(config.items))
    self.assertEqual(config.interval_ms, 94)
```

- [ ] **Step 2: Запустить RED**

Run: `python -m unittest tests.test_config.ConfigMigrationTests.test_missing_left_mouse_is_restored_without_losing_custom_items -v`

Expected: FAIL because current loader keeps the incomplete non-empty list.

- [ ] **Step 3: Добавить RED-тесты невалидных записей и дубликатов**

Cover:

- invalid type/code is dropped;
- key is valid only for code 1–254;
- mouse only accepts 1, 2, 4, 5, 6;
- identity is `(type, code)`;
- first duplicate wins;
- name is recomputed;
- non-boolean `enabled` becomes `True`;
- configured interval is valid only when it is an integer (not boolean) in 1–60000; every other configured value becomes exactly 100 rather than being clamped;
- legacy `hotkey_vk` is not saved.

- [ ] **Step 4: Реализовать `AppConfig`, `load_config(path)` и `save_config(path, state)`**

Use `Path` and pure helpers:

```python
@dataclass
class AppConfig:
    items: list[InputItem]
    interval_ms: int = 100

def sanitize_items(raw_items) -> list[InputItem]: ...
def load_config(path: Path = CONFIG_PATH) -> AppConfig: ...
def save_config(path: Path, state) -> None: ...
```

Always merge all `DEFAULT_INPUT_IDS`; mark default rows with `is_default=True`. Keep the old JSON readable, but never write a hotkey field.

- [ ] **Step 5: Защитить стандартные элементы от удаления**

Add a failing test that `Engine.remove_item(InputId("mouse", VK_LBUTTON))` returns `False` and retains LMB, while a captured custom Z returns `True` and disappears. Implement only that behavior.

- [ ] **Step 6: Запустить config/model suite**

Run: `python -m unittest tests.test_config -v`

Expected: PASS.

- [ ] **Step 7: Зафиксировать checkpoint**

```powershell
git add auto_clicker.py tests/test_config.py
git commit -m "fix: migrate autoclicker configuration safely"
```

Checkpoint report: **30%**, tests green, worktree clean; safe to power off.

## Checkpoint 2 — Движок повторов и захват (30% → 60%)

### Task 3: Детерминированная логика физического удержания

**Files:**
- Modify: `auto_clicker.py:241-445`
- Modify: `tests/helpers.py`
- Create: `tests/test_engine.py`

- [ ] **Step 1: Создать `RecordingSender` и RED-тест немедленной попытки**

```python
def test_first_physical_down_sends_one_immediate_complete_click(self):
    engine = make_engine(running=True)
    engine.handle_down(InputId("key", 0x51), injected=False)
    self.assertEqual(engine.sender.clicks, [InputId("key", 0x51)])
```

- [ ] **Step 2: Запустить RED и проверить ожидаемую причину**

Run: `python -m unittest tests.test_engine.EngineHoldTests.test_first_physical_down_sends_one_immediate_complete_click -v`

Expected: FAIL; у текущего движка нет изолированного `handle_down` и пары клика.

- [ ] **Step 3: Добавить отдельные RED-тесты переходов**

Tests must prove:

- repeated physical KEYDOWN while already down does not restart/click immediately;
- `tick(now)` sends one click when due and schedules from current `interval_ms`;
- interval change affects the next schedule without restart;
- release stops future ticks immediately;
- Stop stops generation but hooks/capture stay available;
- Start while tracked input is held starts repetition;
- foreground owned by current process suppresses generation;
- injected keyboard and mouse events do not mutate state and still return the `CallNextHookEx` result;
- compensating-UP failure stops generation, performs emergency release of every supported input, latches a fatal state that rejects Start until process restart, and invokes a user-visible fatal error callback with action/reason/result/next-step details.

- [ ] **Step 4: Реализовать минимальный Engine API**

```python
class Engine:
    def __init__(self, config_path=CONFIG_PATH, sender=None, clock=time.monotonic,
                 own_window_active=is_own_process_foreground): ...
    def set_running(self, running: bool) -> None: ...
    def handle_down(self, input_id: InputId, injected: bool) -> None: ...
    def handle_up(self, input_id: InputId, injected: bool) -> None: ...
    def tick(self, now: float | None = None) -> None: ...
    def _install_hooks(self) -> None: ...
    def start_worker(self) -> None: ...
    def shutdown(self) -> None: ...
```

Use `RLock`, `stop_event`, and `wake_event`. The worker reads `interval_ms` each scheduling pass, waits conditionally, and never catches up missed clicks in a burst. Implement `_handle_fatal_delivery_error(error)` to set `running=False`, latch `fatal_error`, call `sender.release()` for all five mouse inputs and all configured keyboard inputs, and schedule the UI callback. `set_running(True)` must refuse while `fatal_error` is latched.

- [ ] **Step 5: Разобрать hook structs без unsafe offsets**

Before implementation add callback-level RED tests using allocated real structures and their addresses:

- non-injected `KBDLLHOOKSTRUCT` Q DOWN/UP changes the engine's physical state;
- the same structure with `LLKHF_INJECTED` does not change state;
- non-injected `MSLLHOOKSTRUCT` covers left, right, middle and mouseData high-word mapping for XBUTTON1/XBUTTON2 DOWN/UP;
- the same mouse structures with `LLMHF_INJECTED` do not change state;
- every callback returns a sentinel supplied by mocked `CallNextHookEx`;
- hook removal calls `UnhookWindowsHookEx` for both non-zero handles and clears both attributes.

Keyboard callback casts `lParam` to `POINTER(KBDLLHOOKSTRUCT)`, mouse callback to `POINTER(MSLLHOOKSTRUCT)`. It checks `LLKHF_INJECTED`/`LLMHF_INJECTED`, maps XBUTTON from the mouseData high word, calls state handlers only for non-injected input, and always chains through `CallNextHookEx`.

- [ ] **Step 6: Реализовать capture в движке и проверить RED–GREEN**

Tests:

- capture works while STOPPED;
- next physical key or one of five mouse buttons is added/enabled;
- injected input is ignored;
- capture disables repeats;
- existing default LMB is enabled, not duplicated;
- completion callback receives the captured `InputId`.

- [ ] **Step 7: Запустить engine suite и regression suites**

Run: `python -m unittest tests.test_engine tests.test_config tests.test_winapi -v`

Expected: all PASS.

- [ ] **Step 8: Зафиксировать checkpoint**

```powershell
git add auto_clicker.py tests
git commit -m "fix: repeat physical input with complete clicks"
```

Checkpoint report: **60%**, tests green, worktree clean; safe to power off.

## Checkpoint 3 — UI, журнал и жизненный цикл (60% → 75%)

### Task 4: Рабочий Tkinter UI без F6

**Files:**
- Modify: `auto_clicker.py:447-615`
- Create: `tests/test_app.py`

- [ ] **Step 1: Написать RED smoke-тест отсутствия F6 и корректных callbacks**

```python
def test_ui_has_no_hotkey_and_capture_uses_full_handler(self):
    root, app = make_hidden_app()
    self.assertNotIn("F6", app.hint_var.get())
    self.assertEqual(app.engine.on_capture.__self__, app)
    self.assertEqual(app.engine.on_capture.__func__, app.on_capture.__func__)
```

- [ ] **Step 2: Запустить RED**

Run: `python -m unittest tests.test_app.AppSmokeTests.test_ui_has_no_hotkey_and_capture_uses_full_handler -v`

Expected: FAIL; текущий UI содержит F6 и привязывает `refresh_list`.

- [ ] **Step 3: Реализовать UI lifecycle**

- hooks install once during App startup;
- install failure shows Russian error and disables Start/Add;
- Start button only calls `set_running(True/False)`;
- no F6 constants, config, callback branches, or README text;
- default rows have no remove button;
- custom rows retain remove button;
- capture timeout is 10 seconds and always restores hint/button;
- callbacks entering from hook/worker use `root.after(0, ...)` before Tk updates;
- close calls `engine.shutdown()` then saves config and destroys root.

Smoke tests must also invoke the visible Start and Stop button commands and assert RUNNING/STOPPED labels, then complete a capture through the engine callback and assert the new custom row is visible immediately.

- [ ] **Step 4: Добавить RED–GREEN тесты interval field**

Prove wheel applies immediately; Ctrl+wheel changes by exactly 10 ms; empty/invalid/out-of-range text restores last valid 1–60000 value on Return/FocusOut.

- [ ] **Step 5: Добавить русское журналирование без click spam**

Configure `logging` to `auto_clicker.log` beside executable/source. Log startup, hook result, Start/Stop, capture result, config repair/error, SendInput fatal error, shutdown, timestamp and next step. Add tests that representative hook/config/fatal records contain action, reason, result, and diagnostic next step. Do not log each repeated click.

- [ ] **Step 6: Проверить сохранение захвата и нефатальные config errors**

Add RED–GREEN tests that a successful capture immediately writes the new enabled item, malformed JSON falls back without crashing, and a read-only/unwritable config path leaves the UI and engine usable while logging the failure.

- [ ] **Step 7: Запустить UI и полный test suite**

Run: `python -m unittest discover -s tests -p "test_*.py" -v`

Expected: all PASS; Tk roots are destroyed in `finally`/cleanup.

- [ ] **Step 8: Зафиксировать checkpoint**

```powershell
git add auto_clicker.py tests/test_app.py
git commit -m "fix: make autoclicker controls and capture reliable"
```

Checkpoint report: **75%**, tests green, worktree clean; safe to power off.

## Checkpoint 4 — Self-test, сборка и Windows verification (75% → 90%)

### Task 5: Безопасная диагностика и документация

**Files:**
- Modify: `auto_clicker.py:617-650`
- Modify: `README.txt`
- Create: `tests/test_selftest.py`
- Create: `tests/test_windows_integration.py`
- Create: `tests/input_receiver.py`
- Create: `tests/manual_input_probe.py`

- [ ] **Step 1: Написать RED-тест безопасного self-test контракта**

Create the regression in `tests/test_selftest.py`. `selftest()` must inspect config sanitization, ctypes structure sizes and pure engine transitions using `RecordingSender`; it must not call real `SendInput`, install hooks, or create Tk. Patch real `SendInput`, hook installation and `tk.Tk` in the test so any call fails explicitly. Success returns `0`, failure returns non-zero.

- [ ] **Step 2: Реализовать self-test и запустить GREEN**

Run: `python auto_clicker.py --selftest`

Expected: exit `0`; output `selftest OK`; no click/key side effects.

- [ ] **Step 3: Создать manual probe**

The probe opens a blank Tk area, installs observer hooks, displays separate physical and `INPUT_MARKER` keyboard/LMB DOWN+UP counts, and never injects input. It has explicit instructions: Start Auto Clicker, focus probe, hold Q, release; then hold LMB over blank area, release.

- [ ] **Step 4: Добавить автоматический Windows receiver test**

Create `tests/input_receiver.py` with a small Tk target that records `<KeyPress>`, `<KeyRelease>`, `<ButtonPress-1>`, and `<ButtonRelease-1>`. The integration test must:

1. create and focus the receiver;
2. save the current cursor position and place it in the receiver's blank area for the mouse case;
3. send a real Q click and LMB click through `WinInputSender`;
4. pump the receiver message loop and assert DOWN then UP for both;
5. create the Engine with an isolated temporary config containing enabled Q and `own_window_active=lambda: False`, call `set_running(True)`, drive `handle_down` with the real sender, and assert the receiver saw the immediate completed click before release;
6. advance `tick` past the interval and assert another completed click, then call `handle_up`, record the count, advance `tick` again, and assert no later events;
7. create a `PartialRealSendApi` wrapper that forwards only the first packet of an initial two-packet array to the real `SendInput` and returns `1`, then forwards the sender's compensating UP; assert the receiver observes one DOWN followed by one UP and the warning log contains expected/sent/error fields;
8. in `finally`, send an unconditional standalone Q UP and LMB UP through the real API, restore the cursor, and destroy the receiver.

Run: `python -m unittest tests.test_windows_integration -v`

Expected: PASS with real immediate, due and compensated DOWN+UP events delivered only to the local test window, and zero events after release.

- [ ] **Step 5: Обновить README**

Document only actual behavior: Start/Stop button, physical hold, interval, defaults, adding/removing custom inputs, config/log locations, no F6, no driver/anti-cheat bypass, and physical acceptance steps.

- [ ] **Step 6: Запустить полный suite и compile check**

Run: `python -m unittest discover -s tests -p "test_*.py" -v`

Run: `python -m compileall -q auto_clicker.py tests`

Expected: both exit `0`.

- [ ] **Step 7: Зафиксировать checkpoint**

```powershell
git add auto_clicker.py README.txt tests/test_selftest.py tests/test_windows_integration.py tests/input_receiver.py tests/manual_input_probe.py
git commit -m "test: add safe autoclicker diagnostics"
```

### Task 6: Собрать и проверить новый EXE

**Files:**
- Modify: `AutoClicker.spec` only if required by verified build behavior.
- Generate (ignored): `build/`, `dist/AutoClicker.exe`.

- [ ] **Step 1: Собрать clean PyInstaller artifact**

Run: `python -m PyInstaller --noconfirm --clean AutoClicker.spec`

Expected: exit `0`, `dist/AutoClicker.exe` exists and has a fresh timestamp.

- [ ] **Step 2: Проверить self-test собранного windowed EXE по exit code**

```powershell
$proc = Start-Process -FilePath '.\dist\AutoClicker.exe' -ArgumentList '--selftest' -Wait -PassThru -WindowStyle Hidden
if ($proc.ExitCode -ne 0) { throw "EXE selftest failed: $($proc.ExitCode)" }
```

- [ ] **Step 3: Выполнить автоматизацию Windows**

Using `computer-use`, launch exactly the worktree `dist/AutoClicker.exe`; verify one visible window, restored Left Mouse, no F6 text, Start→RUNNING, Stop→STOPPED, Add button enters capture and times out cleanly, close leaves no process.

- [ ] **Step 4: Повторно запустить полный suite после сборки**

Run: `python -m unittest discover -s tests -p "test_*.py" -v`

Expected: all PASS.

- [ ] **Step 5: Зафиксировать source checkpoint**

If `AutoClicker.spec` changed, commit it alone after build verification. Generated `build/` and `dist/` remain ignored.

Checkpoint report: **90%**, tests/build/EXE smoke green, worktree clean; safe to power off.

## Checkpoint 5 — Review, integration and physical acceptance (90% → 100%)

### Task 7: Review and deliver to the original path

**Files:** all committed source and test files.

- [ ] **Step 1: Apply `superpowers:verification-before-completion`**

Freshly run full tests, compile, build and EXE self-test. Record exact pass count, exit codes and artifact timestamp/hash.

- [ ] **Step 2: Apply `superpowers:requesting-code-review`**

Review diff from `7e3cc17` to branch HEAD against the design spec and this plan. Fix Critical/Important issues with RED–GREEN tests and separate commits; repeat fresh verification.

- [ ] **Step 3: Apply `superpowers:finishing-a-development-branch`**

Because the required deliverable path is the original project, fast-forward local `main` to the verified branch, remove the clean worktree, and do not push.

- [ ] **Step 4: Rebuild in the original project path**

Run the same clean PyInstaller build from `<project-root>`, preserving the user's config file and replacing only the generated ignored executable.

- [ ] **Step 5: Repeat EXE self-test and Windows UI smoke on the delivered file**

Target exactly `<project-root>\dist\AutoClicker.exe`. Record size, SHA-256 and modification time.

- [ ] **Step 6: Ask for the only required user action — physical acceptance**

User runs the delivered AutoClicker and `python tests\manual_input_probe.py`, then physically holds/releases Q and LMB. Required outcome: immediate tagged retry, multiple tagged DOWN+UP pairs while held, zero new tagged events after release.

- [ ] **Step 7: Complete only after physical evidence**

If the probe succeeds, mark 100% and report League of Legends as a separate user-only compatibility check. If it fails, keep the goal open, collect probe counts/log, and return to systematic debugging.
