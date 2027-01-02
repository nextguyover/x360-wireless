# Changes

The numbers are those of the firmware and of the release.

## Not released yet

- Documentation and reference: when four controllers send, sections 2 to 4, the number of the first free place, and what differs from console to console: its identifier and its hopping feedback, which the pairing message carries. Measured with a second console and four controllers.
- Up to four controllers at once, each with its own light and vibration, in the firmware and in Gamepad Bridge. Lines about controllers 2 to 4 carry their number, those of the first one are unchanged.
- Chatpad: how it is started and what its keys send. The firmware starts it, sets its lights and passes its keys on.
- Controllers that are far off in frequency are read: one of four was 150 kHz away, and lost a quarter of its packets. The receiver is also more sensitive.
- Gamepad Bridge runs on Linux too, through `uinput`, and with `--no-window` without a desktop. It needs about a quarter of the processor time it did, on Linux. A chatpad is a keyboard there.
- Reading and preparing packets takes about half the time. The frequency estimate no longer has a bias, and the tuning reaches twice as far: one board needed it.

## 1.0

First release.

- Documentation of the radio protocol, with a reference in Python.
- Firmware for the ESP32 DevKit V1: connects one controller, remembers eight.
- Gamepad Bridge for Windows, with vibration, and a viewer.
