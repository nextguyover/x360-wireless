# Gamepad Bridge

> [!WARNING]
> The ESP32 **transmits** while `gamepad.py` or `viewer.py` is running. Read [Before you transmit](../firmware/README.md#before-you-transmit).

![Gamepad Bridge with a connected controller](../docs/images/gamepad.png)

## Set up

Gamepad Bridge presents up to four wireless controllers to games as wired Xbox 360 controllers, with vibration. It requires Windows 10 or 11, or [Linux](#linux).

1. Install [Python](https://www.python.org/downloads/) 3.10 or later, and then, in this folder:
   ```
   python -m pip install -r requirements.txt
   ```
2. Install the driver [ViGEmBus 1.22.0](https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0). It is no longer maintained, but it remains functional and is signed.
3. [Flash the ESP32](../firmware/README.md#flash) and connect it to the PC.
4. Double-click **Start gamepad.cmd**. Gamepad Bridge finds the ESP32 automatically.

### Connect a controller

**Pair**, for any controller:

1. Click **Pair**.
2. Switch the controller on and hold its Sync button until its lights spin.
3. The ESP32 remembers it. From then on, pressing Guide is enough to connect.

This replaces the controller's pairing with its Xbox. To use it there again, pair it with the Xbox.

**Add controller**, for one that should stay paired with its Xbox:

1. Disconnect the Xbox from power, so that it does not answer first.
2. Click **Add controller**, and switch the controller on with Guide, near the ESP32.

After that, the controller connects to whichever of the two is on and answers first.

> [!NOTE]
> The firmware was tested with four real controllers. Gamepad Bridge was tested with four real ones on Linux, and on Windows with one real controller and four simulated ones so far. Please report your results.

| Button | Effect |
|---|---|
| Add controller | See above |
| Pair | Opens pairing for 20 s, see above |
| Vibrate | Both motors for half a second, on every controller |
| Controller off | Switches all controllers off |
| Clear paired | The ESP32 forgets all controllers |
| Stop | Radio off |

The ESP32 remembers eight controllers. Four can be connected at a time. To pair another one while some are connected, click **Pair** again.

## Linux

Linux needs no driver: `virtual_pad_linux.py` uses the kernel's own `uinput`. Games see wired Xbox 360 controllers, as on Windows.

1. Install the packages, in this folder: `python3 -m pip install -r requirements.txt`. For the window also `python3-tk`, or how your distribution calls it.
2. Allow your user to use `uinput`, and the serial port. Log in again afterwards:
   ```
   echo 'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/60-uinput.rules
   sudo usermod -aG dialout $USER
   ```
3. Start it with `python3 gamepad.py`. On a system without a desktop:
   ```
   python3 gamepad.py --no-window
   ```
   Enter opens pairing for 20 s, for new controllers. Ctrl+C or SIGTERM ends it, and switches the radio off.

A chatpad becomes a keyboard, as soon as it has been started:

- It presses the keys of a US keyboard, so choose a US layout for it. Green and Orange give the characters printed on a US chatpad, as far as a US keyboard has them. Accented letters and `£` do nothing.
- Shift and Orange together are Caps Lock, as printed. People is Escape, which the chatpad does not have.
- With several controllers, each chatpad is a keyboard of its own.

On a MiSTer it runs too: use `--no-window`, and put the folder `serial` of pyserial next to `gamepad.py`, because there is no `pip`. Tested with four real controllers and the Python 3.9 that is on it.

Without `--port`, it asks every USB serial chip of the usual kinds whether it is the ESP32. If other devices with such a chip are connected, name the port.

## Viewer

The viewer displays the controller's inputs in real time. It does not require a driver.

![The viewer with a connected controller](../docs/images/viewer.png)

```
python viewer.py
```

## What is stored

The serial port last used, in `%LOCALAPPDATA%\x360-wireless\`. On Linux in `~/.config/x360-wireless/`. Nothing leaves the PC. `gamepad.py --log FOLDER` writes a log of every run, without the controller's identifier and without what is typed on a chatpad. The ESP32 itself does store the identifiers of its controllers.

## Tests

From the top of the repository. They use a simulated ESP32 and transmit nothing. The first two open windows and need Windows, the last one needs Linux.

```
python tests/test_gamepad.py
python tests/test_viewer.py
python tests/test_link.py
python tests/test_linux.py
```

`python tests/check_virtual_pad.py` checks the real driver. It briefly connects a virtual controller, so do not run it during a game. `tests/check_virtual_pad_linux.py` does the same on Linux.
