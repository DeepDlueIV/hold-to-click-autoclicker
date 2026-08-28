"""Общие тестовые помощники без реальной отправки ввода."""

import ctypes

from auto_clicker import INPUT_KEYBOARD


class RecordingSendApi:
    def __init__(self):
        self.calls = []
        self.call_args = []

    def __call__(self, count, packets, struct_size):
        self.call_args.append({"count": count, "struct_size": struct_size})
        copied = []
        for index in range(count):
            packet = packets[index]
            if packet.type == INPUT_KEYBOARD:
                data = packet.union.ki
                copied.append(
                    {
                        "kind": "key",
                        "wVk": data.wVk,
                        "wScan": data.wScan,
                        "flags": data.dwFlags,
                        "extra": data.dwExtraInfo,
                    }
                )
            else:
                data = packet.union.mi
                copied.append(
                    {
                        "kind": "mouse",
                        "mouseData": data.mouseData,
                        "flags": data.dwFlags,
                        "extra": data.dwExtraInfo,
                    }
                )
        self.calls.append(copied)
        return count


class SequencedSendApi(RecordingSendApi):
    def __init__(self, responses):
        super().__init__()
        self.responses = iter(responses)

    def __call__(self, count, packets, struct_size):
        super().__call__(count, packets, struct_size)
        sent, win_error = next(self.responses)
        ctypes.set_last_error(win_error)
        return sent


class RecordingLogger:
    def __init__(self):
        self.records = []

    def error(self, message, *args):
        self.records.append(message % args if args else message)


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def set(self, now):
        self.now = now


class RecordingSender:
    def __init__(self, click_error=None, release_error=None, pulse_error=None):
        self.clicks = []
        self.pulses = []
        self.presses = []
        self.releases = []
        self.calls = []
        self.click_error = click_error
        self.release_error = release_error
        self.pulse_error = pulse_error

    def click(self, input_id):
        self.calls.append(("click", input_id))
        if self.click_error is not None:
            raise self.click_error
        self.clicks.append(input_id)

    def pulse_while_held(self, input_id):
        self.calls.append(("pulse", input_id))
        if self.pulse_error is not None:
            raise self.pulse_error
        self.pulses.append(input_id)

    def press(self, input_id):
        self.calls.append(("press", input_id))
        self.presses.append(input_id)

    def release(self, input_id):
        self.calls.append(("release", input_id))
        self.releases.append(input_id)
        if self.release_error is not None:
            raise self.release_error
