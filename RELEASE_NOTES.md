# Hold-to-Click AutoClicker v1.0.0

**Hold an enabled key or mouse button to repeat it. Release it to stop.**

This is not a toggle autoclicker: you do not press once to start and press again
to stop. Repetition follows the physical input state and ends when you release
the corresponding control.

I built it after repeatedly experiencing missed League of Legends inputs, where
limited input buffering and an unstable connection could leave me certain that
I had pressed a key even though the action did not happen. Other autoclickers did
not provide the interaction I wanted.

## Highlights

- Hold-to-repeat keyboard keys and mouse buttons.
- Independent enable/disable controls for every input.
- Custom key and mouse-button capture.
- Adjustable 1–60,000 ms interval with mouse-wheel control.
- No F6 shortcut; START/STOP is controlled from the visible application window.
- Strict release handling prevents repetition from remaining latched after the
  physical input is released.

The downloadable `AutoClicker.exe` is a portable, unsigned Windows build. The
project uses standard Windows input APIs, does not bypass anti-cheat, and cannot
guarantee compatibility or protection from account penalties. Follow the rules
of every game or application where you use it.
