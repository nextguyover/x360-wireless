# The Firmware

This firmware makes a standard **ESP32 DevKit V1** act as the console side of the link. It maintains the 8 ms slot timing, transmits the console's packets, decodes the controller's replies, and forwards the
inputs over USB serial. The radio protocol itself is described in the [main README](../README.md#protocol-specification).

## Before you transmit

> [!WARNING]
> **Whether you may use this depends on the radio laws where you are, and you are responsible for that.**
>
> - An ESP32 board is approved for transmitting Wi-Fi and Bluetooth with the maker's software. This firmware sends **something else**, so that approval does not cover it. Many countries
>   do not allow transmitting with uncertified equipment, even at low power, or allow it only under conditions.
> - It sends a short packet **on two channels every 8 ms**, hopping over 2402 to 2482 MHz, for as long as it runs.
> - The transmitted power was **not measured**. By calculation it is below 4 mW.
> - The transmitter also makes weak **images 8 MHz above and below** the wanted signal, by calculation about 29 dB weaker. On 7 of the 41 channels one of them falls just outside 2400 to 2483.5 MHz.
> - It does not check whether a channel is in use before transmitting, and may interfere with Wi-Fi and Bluetooth nearby.
>
> If you are not sure, check the rules first, or test in a shielded box. The software comes without any warranty.

The radio stays off until a command starts it, so flashing or connecting the board does not cause any transmission.

## Flash

**You need** an ESP32 DevKit V1 or another board with the *original* ESP32 (tested: ESP32-D0WD-V3), 4 MB of flash and a 40 MHz crystal. An S2, S3, C3 or C6 has a different radio and the code in this repo will not work unmodified.

1. Download `x360-wireless-vX.Y-devkit-v1.bin` from the latest release.
2. Install the flashing tool:
   ```
   python -m pip install esptool
   ```
3. Write the image, substituting your own port and file name:
   ```
   python -m esptool --chip esp32 --port COM7 --baud 460800 write-flash 0x0 x360-wireless-v1.0-devkit-v1.bin
   ```
   If it does not connect, hold **BOOT** on the board while it says "Connecting".

To check the download, compare its SHA-256 with `SHA256SUMS.txt` from the release.

| File | Write to | For |
|---|---|---|
| `…-devkit-v1.bin` | `0x0` | A new board. Replaces everything and **forgets paired controllers** |
| `…-devkit-v1-update.bin` | `0x10000` | A board that already has this firmware. Keeps paired controllers |

## Status LED

The blue status LED is on GPIO 2 of a DevKit V1. Other boards may have it elsewhere, or not at all.

| LED | Meaning |
|---|---|
| Off | Not transmitting |
| Blinks once a second | Waiting for a controller |
| Pulses slowly | Pairing or connecting |
| On | Connected |
| Three quick blinks, then on | A new controller was remembered |

## How it works

![Core 0 does serial, saving and tuning. Core 1 does the radio slots](../docs/images/firmware.svg)

| File | Function |
|---|---|
| `radio.c` | Transmitter, receiver and watchdog: all access to the radio hardware |
| `modem.c` | Converts bits to samples and samples to bits |
| `console.c` | Builds the console's packets, hopping sequence included |
| `controller.c` | Reads, checks and repairs the controller's packets |
| `link.c` | Selects the next message: pairing, connection accept, vibration, switching off |
| `host.c` | The 8 ms loop on core 1 |
| `tuner.c` | Follows the controller's frequency, because crystal frequencies vary |
| `store.c`, `led.c`, `main.c` | Memory for eight controllers, status LED, serial commands |
| `reset.c`, `memory.c`, `memory_guard.ld` | A reset that fully switches the transmitter off, and memory kept free for recording |

`console.c`, `controller.c`, `link.c`, `modem.c`, `tuner.c` and `led.c` are plain C with no hardware dependencies, so the tests can run them on a PC.

### Transmitting with an ESP32

The ESP32 officially supports only Wi-Fi and Bluetooth transmission. **[ESPIQ](https://github.com/Andste82/espiq) by Andste82** demonstrated that it can transmit arbitrary signals, and the transmitter here uses that method and code
derived from it:

1. Espressif's radio test library initialises and tunes the radio, as for a certification test.
2. The digital modem is disconnected from the DAC (digital-to-analogue converter) that feeds the transmitter.
3. The processor writes the samples to the DAC directly: 10 bits I and 10 bits Q into one register, **every 30 clock cycles at 240 MHz, which is 8 million samples a second**, or 6 for each symbol.

This leaves no time for other work, including interrupts. Core 1 is therefore dedicated to the radio, with interrupts disabled, and core 0 handles everything else. The samples are not filtered between two writes, which causes the images described above.

Reception uses the chip's built-in capture engine, which writes raw samples to memory, 16 million a second, and `modem.c` finds the packet in them. The receiver is tuned 1 MHz away from the signal to separate the signal from the receiver's DC offset, which lies at the centre of its band.

### Four controllers

Each controller has its own section in the console packet and its own time. Between two of them there are 0.66 ms, in which the firmware can either read a packet or change the channel, but not both. So it copies the packets of controllers 2 and 3 aside and reads
them while the next one is being recorded. To leave enough time, the next A is prepared after the last controller, and the next B between A and B.

| Longest or least time in a test with four | |
|---|---|
| Changing the channel | 0.39 ms |
| Reading a packet | 0.52 ms |
| Left before a recording | 0.02 ms |
| Left in the whole slot | 0.11 ms |

### Safety

- After power-up, reset or a crash the transmitter is off. `START` is the first command that emits anything: short tones, by which the radio calibrates itself.
- A hardware watchdog resets the chip after one second. It is fed only while **both** cores make progress.
- A crash goes through the same reset. A normal restart could leave the carrier on.
- A live run stops 3 s after the PC stops sending.
- Pairing opens only on command, for 20 s.

### Saving while the radio runs

On the original ESP32, the set-up of Espressif's test library (`rf_rw_init`) writes tables for the Bluetooth controller to a fixed place in memory, 80 bytes from `0x3ffb0040`. Without Bluetooth the linker places system variables there, and the next flash write
crashes. `radio.c` wraps that function and restores the 80 bytes, which allows saving while the radio is on.

Writing to flash also stops both cores, usually for a fraction of a millisecond, but for 7 to 9 ms when a sector is erased. Core 1 therefore lets core 0 write only between two exchanges, and an erase can cost up to two slots.

## Serial commands

921600 baud, 8N1, one command per line. Each answer ends with `OK` or `ERR`. Leave DTR and RTS released, or the board resets. [`link.py`](../pc/link.py) handles all of this:

```
python pc/link.py ID
```

| Command | Effect | Transmits |
|---|---|---|
| `ID` | Version, remembered controllers, settings | No |
| `VECTOR` | Two example packets, before the radio starts | No |
| `START` | Starts and calibrates the radio | Short tones |
| `LIVE` or `LIVE seconds` | Lets controllers connect, and reports their inputs | **Yes** |
| `HOST ms mode` | A test run with a full record. Mode 0: pairing closed, 1: open, 2: open and answers `MINE`, 3: closed and answers `MINE` | **Yes** |
| `ONE MHz ms` | Console packets on one channel | **Yes** |
| `HANG MHz kind` | Triggers a hang (0) or crash (1, 2), to test the watchdog | **Yes** |
| `MINE identifier` | Remembers a controller, 16 hex digits | No |
| `FORGET` | Forgets all controllers and the tuning | No |
| `OFFER 0dxxxx` | Other bytes for the [open-pairing message](../README.md#pairing-and-connecting), until the next reset | No |
| `AMP 0…100` | Transmit level | No |
| `TRIM n`, `AUTO` | Fixed or automatic frequency correction, in 1/1024 MHz | No |
| `GAIN 28…72`, `LEAD µs`, `DC i q`, `MIRROR 0\|1` | Fine settings of the radio | No |
| `RESET` | Restarts the chip, radio off | No |

`START` comes before `LIVE`, `HOST`, `ONE` and `HANG`.

### During LIVE

The PC sends any line, even an empty one, at least every 3 s. `PAIR` opens pairing at the first free place, `V left right` sets the motors (0 to 255), `OFF` switches all controllers off, `STOP` ends the run. `AMP`, `OFFER`, `TRIM` and `AUTO` also work.

Up to four controllers can be connected. Lines about the second to the fourth carry the number after the letter, in both directions: `R2`, `L3`, `V4 left right`, `OFF2`. Those of the first one have none, as before. `OFF1` switches off only the first.

| Line from the ESP32 | Contents |
|---|---|
| `R slot state bytes` | An input report: the [first 12 body bytes](../README.md#the-input-report) |
| `C slot state bytes` | From a chatpad: the [five bytes](../README.md#the-chatpad) of its packet. The firmware starts a chatpad by itself and sets its lights |
| `I slot state item` | An [item](../README.md#items): number, then value |
| `L slot state identifier why` | The link changed. State 0 waiting, 1 pairing open, 2 answering, 3 accepted, 4 connecting, 5 connected. Why it left: 2 disconnect packet, 3 lost |
| `T slot state …` | Five times a second: the state of the controller that has come furthest, slots and packets so far, frequency, status LED |
| `O …`, `K …` | The tuning changed, something was saved |

> [!NOTE]
> `L`, and the `F` lines after a run, contain the controller's identifier. Remove it before you post them anywhere.

## Build

With [ESP-IDF **v6.1.1**](https://docs.espressif.com/projects/esp-idf/en/v6.1.1/esp32/get-started/):

```
cd firmware
idf.py set-target esp32
idf.py build
idf.py -p COM7 flash
```

Use this version. The firmware replaces a function inside Espressif's library and depends on fixed addresses, and other versions are untested. With `idf.py -D HOST_CONNECT=0 build` you get a firmware that never answers a controller.

The tests need Python with NumPy, and GCC. No board:

```
python tests/test_firmware.py
```

## Versions and releases

The version is in one place, [`version.txt`](version.txt). `ID` shows it. The first number changes when the serial commands or the way of use change in a way that breaks something, the second with every fix or addition: 1.0, 1.1, 1.2 and so on.

To make a release:

1. Raise `firmware/version.txt` and describe the change in [`CHANGELOG.md`](../CHANGELOG.md).
2. Commit, then push a tag of the same number:
   ```
   git tag v1.1
   git push origin v1.1
   ```

GitHub then runs the tests, builds the firmware, and publishes both images with their checksums. It refuses a tag that differs from `version.txt`.
