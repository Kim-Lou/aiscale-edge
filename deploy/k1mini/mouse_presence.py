"""Detect real mice from live Linux input devices, excluding touch and virtual input."""
from pathlib import Path


def mouse_present(sysinput=Path('/sys/class/input'), udev=Path('/run/udev/data')):
    for event in sysinput.glob('event*'):
        try:
            # Match live device numbers, not potentially stale by-id/udev records.
            number = (event / 'dev').read_text().strip()
            properties = set((udev / ('c' + number)).read_text().splitlines())
            device = (event / 'device').resolve()
            if 'virtual' in device.parts:
                continue
            if ('E:ID_INPUT_MOUSE=1' in properties and
                    not properties.intersection({'E:ID_INPUT_TOUCHPAD=1', 'E:ID_INPUT_TOUCHSCREEN=1'})):
                return True
        except OSError:
            continue
    return False
