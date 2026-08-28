# Strict Physical Hold Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Исправить автокликер так, чтобы Q, ЛКМ и остальные выбранные элементы повторялись только во время соответствующего физического удержания и гарантированно прекращались после отпускания.

**Architecture:** Low-level hooks только фиксируют физические переходы, всегда передают исходный ввод через `CallNextHookEx` и будят worker. Единственный сериализованный worker резервирует не более одного импульса элемента, проверяет поколение удержания и отправляет `UP, DOWN` вне state mutex; физический `UP` завершает последнее нажатие и запрещает последующие резервации.

**Tech Stack:** Python 3.14, `ctypes`, Win32 `WH_KEYBOARD_LL`/`WH_MOUSE_LL`/`SendInput`, `threading`, `unittest`, PyInstaller 6.21.

**Spec:** `docs/superpowers/specs/2026-08-28-strict-physical-hold-design.md`

**Общие ограничения:** F6 не является Start/Stop; физический ввод не блокируется; `INJECTED` и `INPUT_MARKER` не меняют физическое состояние; повторы запрещены в STOPPED, capture mode, для disabled-элемента, над собственным окном и после fatal error; после задержки не отправляется пачка пропущенных импульсов.

---

## File map and interfaces

- Modify: `auto_clicker.py:275-420` — добавить `WinInputSender.pulse_while_held(input_id)`, который одним `SendInput` отправляет `UP, DOWN`; любой результат `sent != 2` поднимает `InputDeliveryError` без компенсации `DOWN`.
- Modify: `auto_clicker.py:417-432` — добавить в `InputItem` поля `_generation: int = 0` и `_reserved_generation: int | None = None`.
- Modify: `auto_clicker.py:718-1070` — hooks только меняют состояние; `tick()` сериализован отдельным `_tick_lock`, резервирует импульс под `lock`, отправляет вне `lock`, затем очищает резервацию с учётом поколения.
- Modify: `tests/helpers.py:74-90` — `RecordingSender.pulses`, `pulse_error`, `pulse_while_held()`.
- Modify: `tests/test_engine.py:70-180,310-420` — регрессии callback/worker/release и гонок.
- Modify: `tests/test_winapi.py:240-365` — точный пакет `UP, DOWN` и ошибка частичной доставки.
- Modify: `tests/test_windows_integration.py:299-430` — реальная доставка моделируемой последовательности в локальный receiver.
- Modify: `tests/test_app.py`, `tests/test_selftest.py`, `auto_clicker.py:selftest` — тестовые sender-классы поддерживают новый метод.
- Modify: `README.txt:1-90` — точное описание физического удержания и ручной приёмки.

### Task 1: RED — воспроизвести синхронную отправку и потерянный wake

**Files:** `tests/test_engine.py`

- [ ] **Step 1: Добавить тест клавиатурного callback**

Создать running engine с `RecordingSender`, вызвать `_kb_callback(WM_KEYDOWN)` через существующий `keyboard_event()` и проверить:

```python
self.assertTrue(engine.by_id[Q].down)
self.assertEqual(engine.sender.clicks, [])
self.assertEqual(len(api.calls), 1)
```

После Task 2 этот тест дополнительно проверит общий журнал sender-вызовов (`calls == []`), поэтому ни старый `click`, ни новый `pulse_while_held` не смогут скрытно вызываться из callback. Отдельный worker-тест ниже проверит импульс после `tick()`.

- [ ] **Step 2: Добавить эквивалентный тест ЛКМ**

Вызвать `_ms_callback(WM_LBUTTONDOWN)`, проверить `clicks == []` и сохранение `CallNextHookEx`. После Task 2 расширить проверку до общего журнала всех sender-вызовов и отдельного импульса только после `tick()`.

- [ ] **Step 3: Добавить release-before-worker тест**

Вызвать `handle_down(Q)`, сразу `handle_up(Q)`, затем `tick()` и на текущей версии ожидать `clicks == []`, `down is False`. После Task 2 ожидать также `pulses == []` и пустой общий журнал.

- [ ] **Step 4: Добавить тест непотерянного wake**

Подменить `engine.tick` функцией, которая вызывает `wake_event.set()` между `clear()` и `wait()`. Test event должен подтвердить, что `wait()` видит установленный сигнал. Это требует порядка worker loop: `clear → tick → wait`.

- [ ] **Step 5: Запустить RED**

Run: `python -m unittest tests.test_engine.EngineHoldTests tests.test_engine.EngineCallbackTests -v`

Expected: FAIL — старая версия оставляет Q/ЛКМ в `sender.clicks` уже внутри `handle_down` и очищает wake после `tick()`; падение не должно быть `AttributeError`.

- [ ] **Step 6: Commit**

Run: `git add tests/test_engine.py && git commit -m "test: reproduce latched physical hold"`

### Task 2: RED/GREEN — безопасный импульс удержания `UP, DOWN`

**Files:** `tests/test_winapi.py`, `tests/helpers.py`, `auto_clicker.py:275-420`

- [ ] **Step 1: Добавить RED-тест пакета клавиатуры**

Вызвать `sender.pulse_while_held(Q)` и проверить один вызов с `count=2`; первый пакет содержит `KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP`, второй — `KEYEVENTF_SCANCODE`; оба имеют одинаковый scan code и `INPUT_MARKER`.

- [ ] **Step 2: Добавить RED-тест пакета ЛКМ**

Проверить флаги `(MOUSEEVENTF_LEFTUP, MOUSEEVENTF_LEFTDOWN)` и одинаковый `INPUT_MARKER`.

- [ ] **Step 3: Добавить RED-тест частичной доставки**

`SequencedSendApi(((1, 87),))` должен привести к `InputDeliveryError` с `expected=2`, `sent=1`, action `отправка импульса удержания`; второго компенсирующего вызова быть не должно, потому что доставленный первый пакет — безопасный `UP`.

- [ ] **Step 4: Запустить RED**

Run: `python -m unittest tests.test_winapi.InputBoundaryTests -v`

Expected: FAIL with `AttributeError: WinInputSender has no attribute pulse_while_held`.

- [ ] **Step 5: Реализовать минимальный метод**

В `WinInputSender` собрать `(self._packet(input_id, True), self._packet(input_id, False))`, вызвать `send_api(2, ...)`, вернуть при `sent == 2`; иначе создать и сразу поднять `_report_incomplete(...)`. Существующий `click(DOWN, UP)` не менять.

- [ ] **Step 6: Обновить RecordingSender**

Добавить `pulses`, `pulse_error`, общий журнал `calls` с типом операции и метод, записывающий `input_id` либо поднимающий ошибку. Существующие `click()`/`release()` также записывают общий журнал.

- [ ] **Step 7: Запустить GREEN и commit**

Run: `python -m unittest tests.test_winapi.InputBoundaryTests -v`

Expected: PASS.

Run: `git add auto_clicker.py tests/helpers.py tests/test_winapi.py && git commit -m "fix: add held-input pulse delivery"`

### Task 3: RED/GREEN — worker-only state machine

**Files:** `auto_clicker.py:417-432,718-1070`, `tests/test_engine.py`, `tests/test_app.py`, `tests/test_selftest.py`

- [ ] **Step 1: Перевести существующие hold-тесты на `sender.pulses`**

Ожидания: `handle_down()` сам ничего не отправляет; первый `tick()` даёт один импульс; следующий раньше интервала не даёт импульс; при due даёт ровно один; скачок времени даёт один, а не пачку.

- [ ] **Step 1a: Закрепить общий журнал sender-вызовов**

Расширить callback/release-before-worker тесты Task 1 проверкой `sender.calls == []` до `tick()`, затем ожидать только запись `("pulse", input_id)` от worker. Включить `tests/test_engine.py` в коммит этого task.

- [ ] **Step 2: Добавить матрицу запрещающих условий**

Отдельными subtests проверить отсутствие импульса при: `running=False`, `capture_mode=True`, `enabled=False`, `own_window_active=True`, `fatal_error != None`. Существующие тесты F6 и фильтрации injected сохранить.

- [ ] **Step 3: Добавить два независимых удержания**

Последовательность `DOWN → tick → UP → DOWN → tick → UP` должна дать ровно два импульса; второе удержание не наследует `_last_click` и поколение первого.

- [ ] **Step 3a: Добавить Start при уже удерживаемом элементе**

При `running=False` выполнить `handle_down(Q)`, затем `set_running(True)`. До отдельного `tick()` общий журнал sender обязан оставаться пустым; первый `tick()` даёт один импульс. В реализации удалить синхронный `_tick_locked()` из `set_running()` и оставить только сброс due-состояния плюс `wake_event.set()`.

- [ ] **Step 4: Добавить детерминированные race-тесты**

Использовать blocking sender: `pulse_while_held()` устанавливает `entered` и ждёт `release`. Запустить `tick()` в отдельном потоке, дождаться `entered` (резервация уже выполнена), затем отдельно для двух тестов вызвать `handle_up(Q)` или `set_running(False)`, отпустить sender и вызвать следующий `tick()`. Ожидать: первая зарезервированная попытка завершилась ровно один раз, следующей нет, `_reserved_generation is None`. Так тестируется точка линеаризации без test-only API в production.

- [ ] **Step 5: Реализовать состояние**

Добавить `_generation` и `_reserved_generation`. Первый физический DOWN меняет поколение, ставит `down=True`, `_last_click=None`, будит worker; повторный DOWN ничего не резервирует. UP ставит `down=False`, меняет поколение, сбрасывает `_last_click`, будит worker. Capture-путь не оставляет элемент удерживаемым.

- [ ] **Step 6: Реализовать сериализованный tick**

Добавить `self._tick_lock = threading.Lock()`. Под ним для каждого due-элемента под `self.lock`: проверить все разрешающие условия и `_reserved_generation is None`; записать текущее поколение в `_reserved_generation` и `now` в `_last_click`. Вызвать `sender.pulse_while_held()` вне `self.lock`. В `finally` очистить резервацию, только если она всё ещё относится к зарезервированному поколению. Ошибка всегда проходит через `_handle_fatal_delivery_error`. Под mutex этот метод только атомарно фиксирует `running=False`, `fatal_error`, callback и список аварийных release; все `sender.release()` выполняются после выхода из mutex. Добавить sender, который фиксирует `engine.lock._is_owned()` в каждом release, и ожидать только `False`. Фатальное состояние должно быть установлено до первого release, чтобы параллельный tick не зарезервировал новый импульс.

- [ ] **Step 7: Исправить worker wake ordering**

Цикл: `wake_event.clear()` → `tick()` → вычислить timeout → `wake_event.wait(timeout)`. Сигнал после clear сохраняется для wait.

- [ ] **Step 8: Обновить тестовые sender-классы/selftest**

Каждый sender, используемый Engine, должен иметь `pulse_while_held`; `--selftest` проверяет `handle_down → tick → pulse`, затем `handle_up → tick → без нового pulse`, не обращаясь к реальному `SendInput`.

- [ ] **Step 9: Запустить GREEN**

Run: `python -m unittest tests.test_engine tests.test_app tests.test_selftest -v`

Expected: PASS; no warnings or hanging threads.

- [ ] **Step 10: Commit**

Run: `git add auto_clicker.py tests/test_engine.py tests/test_app.py tests/test_selftest.py && git commit -m "fix: generate repeats only from physical hold worker"`

### Task 4: Windows boundary and documentation

**Files:** `tests/test_windows_integration.py:299-430`, `README.txt`

- [ ] **Step 1: Определить автоматизированную границу честно**

Настоящее аппаратное событие не подделывается. В integration test локальному receiver сначала напрямую доставляется один помеченный surrogate `DOWN` через один пакет real `SendInput`; затем `engine.handle_down(input_id, injected=False)` моделирует уже проверенный hook-state transition. `engine.tick()` доставляет реальный `UP, DOWN`; `engine.handle_up()` моделирует физический release, после чего `sender.release()` доставляет завершающий `UP`. Hook parsing/CallNextHookEx остаётся unit boundary, настоящая физика — manual acceptance.

- [ ] **Step 2: Добавить сценарий Q**

Receiver должен увидеть `Q DOWN`, затем для каждого worker-импульса `Q UP, Q DOWN`, затем завершающий `Q UP`. После release сохранить список, дважды продвинуть fake clock дальше интервала, явно вызвать `engine.tick()` и прокачать receiver; список событий и журнал попыток не должны измениться.

- [ ] **Step 3: Добавить сценарий ЛКМ**

Повторить над пустой областью receiver; после release также продвинуть clock и вызвать дополнительные `tick()`, подтвердить отсутствие новых событий, затем восстановить позицию курсора существующим cleanup.

- [ ] **Step 4: Добавить два удержания подряд**

Для Q выполнить второй цикл после полного release и подтвердить независимую последовательность без продолжения между циклами.

- [ ] **Step 5: Запустить обязательную интеграцию**

Run: `$env:AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION='1'; python -m unittest tests.test_windows_integration.WindowsInputIntegrationTests -v`

Expected: PASS; receiver closed, cleanup releases Q/LMB, cursor restored.

- [ ] **Step 6: Обновить README**

Описать `UP, DOWN` внутренний импульс простыми словами: исходное нажатие проходит обычно, повторы существуют только во время hold, после возможного завершения одной пары в полёте рост прекращается. Не добавлять F6, драйверы или обещание совместимости с античитом.

- [ ] **Step 7: Commit**

Run: `git add tests/test_windows_integration.py README.txt && git commit -m "test: verify strict Windows hold sequence"`

### Task 5: Verification, build and delivery

**Files:** `AutoClicker.spec`, `dist/AutoClicker.exe` (build artifact only)

- [ ] **Step 1: Полная автоматическая проверка**

Run: `python -m unittest discover -s tests -v`

Expected: all tests PASS.

Run: `python -m py_compile auto_clicker.py tests/helpers.py tests/test_engine.py tests/test_winapi.py tests/test_windows_integration.py`

Expected: exit 0.

- [ ] **Step 2: Проверить git diff и историю**

Run: `git status --short && git diff main...HEAD --check && git log --oneline main..HEAD`

Expected: no uncommitted source changes, no whitespace errors, separate reversible commits.

- [ ] **Step 3: Собрать существующим spec**

Run: `python -m PyInstaller --noconfirm --clean AutoClicker.spec`

Expected: `dist/AutoClicker.exe` created without build errors.

- [ ] **Step 4: Проверить packaged runtime**

Run: `dist\AutoClicker.exe --selftest`

Expected: exit 0 and self-test success.

- [ ] **Step 5: Интегрировать в main и заменить только EXE**

После всех проверок fast-forward/merge commits into `main`; не удалять `dist/auto_clicker_config.json` и `dist/auto_clicker.log`. Пересобрать из main при необходимости и записать `Length`, `LastWriteTime`, SHA-256.

- [ ] **Step 6: Финальная физическая приёмка**

Передать новый EXE пользователю. Проверка Q и ЛКМ: удержание даёт непрерывные попытки, отпускание останавливает рост после максимум одной пары в полёте, второе нажатие не наследует первое. До ответа пользователя статус 95%; 100% — только после его успешного результата.
