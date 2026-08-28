# Hold-to-Click AutoClicker for Windows

> **Hold an enabled key or mouse button to repeat it. Release it to stop.**

This is not a toggle autoclicker. You do not click once to start an endless loop
and click again to stop it. The physical state of each enabled input is the
control:

```text
Hold input    -> repeated clicks or key presses
Release input -> repetition stops
```

## Why I made it

I built this tool because, in my experience, League of Legends can have a very
small or unreliable input buffer, and an unstable network connection can make
the problem feel even worse. Sometimes I know I pressed an ability key, but the
action never happens.

I wanted the program to make additional input attempts only while I was still
physically holding that key or mouse button. The autoclickers I found did not
fit what I needed for various reasons; many used a toggle model where one click
starts continuous input and another click stops it. I strongly prefer the
direct, predictable model used here: **hold to repeat, release to stop**.

## Download

Download `AutoClicker.exe` from the
[latest GitHub release](https://github.com/DeepDlueIV/hold-to-click-autoclicker/releases/latest).
The program is a portable 64-bit Windows executable and does not require
installation.

## How it works

1. Run `AutoClicker.exe` and press **START**.
2. Enable only the keys and mouse buttons you want to repeat.
3. Hold one of those physical inputs: the program sends additional attempts at
   the configured interval.
4. Release it: repetition stops. **STOP** disables all generated repeats.

The global START/STOP button in the visible application window arms or disarms
the autoclicker. It does not change the per-input hold-to-repeat behavior. There
is no F6 shortcut.

## Features

- Left, right, middle, X1, and X2 mouse buttons are supported.
- Default inputs: Left Mouse, Right Mouse, Q, W, E, R, A, S, D, F, and 1–4.
- Each input can be enabled or disabled independently.
- **Add button** captures the next physical keyboard key or supported mouse
  button and adds it to the list.
- The repeat interval can be set from 1 to 60,000 milliseconds.
- Scroll over the interval field to change it by 1 ms, or hold Ctrl while
  scrolling to change it by 10 ms.
- Repeating continues while the application runs in the background.
- Default entries are protected, so Left Mouse is restored if an older
  configuration removed it.
- Settings and the diagnostic log are stored next to the executable as
  `auto_clicker_config.json` and `auto_clicker.log`.

Synthetic clicks are suppressed while the AutoClicker window itself is in the
foreground so the program does not accidentally click its own interface.

## Build from source

The application runtime uses only the Python standard library. Building the
single-file Windows executable requires PyInstaller:

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean AutoClicker.spec
```

The executable will be created at `dist\AutoClicker.exe`.

## Tests

Run the complete unit suite:

```powershell
python -m unittest discover -s tests -v
python auto_clicker.py --selftest
```

Run the required interactive Windows integration suite:

```powershell
$env:AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION = "1"
python -m unittest tests.test_windows_integration -v
Remove-Item Env:AUTOCLICKER_REQUIRE_WINDOWS_INTEGRATION
```

For a physical keyboard and mouse check:

```powershell
python tests\manual_input_probe.py
```

Start AutoClicker, focus the probe, hold and release Q, then hold and release
Left Mouse over the probe's empty area. Generated input must stop after the
physical release.

## Limitations and responsible use

- The program uses standard Windows low-level hooks and `SendInput`. It does not
  install a driver, modify another process, or bypass anti-cheat software.
- Games and protected applications may reject synthetic input. Compatibility
  with League of Legends or any other specific game is not guaranteed.
- Follow the rules and terms that apply to every game or application where you
  use this tool. This project cannot guarantee protection from warnings,
  suspensions, bans, or other account penalties.
- If a target program runs as administrator, AutoClicker may also need to run as
  administrator because Windows restricts input across privilege levels.
- The release executable is not code-signed, so Windows or antivirus software
  may show a warning.

This is an independent personal project and is not affiliated with, endorsed
by, or sponsored by Riot Games.
