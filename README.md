![Dark blue, grainy waves spreading from both sides. Their spacing follows the symbols of a console packet and a controller packet](docs/images/cover.jpg)

# x360-wireless

A reverse-engineered specification for the radio protocol of the Xbox 360 wireless controller. Includes a working receiver based on a plain ESP32 that an unmodified controller can directly connect to. Does not require an Xbox, official receiver or salvaged radio module.

- **[Protocol Specification](#protocol-specification):** modulation, timing, channel hopping, packets, error correction, pairing.
- **[Python Reference](reference/x360_protocol.py):** builds and reads every packet described in the spec.
- **[Receiver Firmware](firmware/README.md):** turns an ESP32 DevKit V1 into a receiver that controllers can pair to.
- **[Gamepad Bridge](pc/README.md):** presents the controller to Windows games as a wired controller.

![The controller talks by radio to an ESP32, which talks over USB to Gamepad Bridge on a PC, which shows games a wired controller](docs/images/overview.svg)

> [!IMPORTANT]
> This is an independent, unofficial project. It is not made, endorsed or supported by Microsoft. Xbox and Xbox 360 are trademarks of
> Microsoft, used here only to say what the project works with.

> [!WARNING]
> **The firmware transmits at 2.4 GHz from hardware that was never certified for it.** Whether you may do that depends on where you are.
> Read [Before you transmit](firmware/README.md#before-you-transmit) first.

## Functionality

| Feature | Status | Notes |
|---|:---:|---|
| Controller pairing | ✅ | |
| Buttons, triggers and sticks | ✅ | Up to 125 updates a second |
| Vibration, player light, switching off, battery level | ✅ | 
| Pairing with the Sync button | ✅ | |
| Avoiding channels with interference | ❌ | See [Channel hopping](#channel-hopping) |
| Several controllers at once | ❌ | |
| Chatpad and headset | ❌ | |


✅ works  ·  ⚠️ works with limits  ·  ❌ not supported

Everything here was reverse engineered with one console and one controller, so multiple controllers are not supported yet. Reports from other hardware are very welcome.

## Quick start

1. Get an **ESP32 DevKit V1**: the original ESP32 with 4 MB of flash, not an S2, S3, C3 or C6.
2. Download the `.bin` file from the latest release and [flash it](firmware/README.md#flash).
3. On Windows, install the ViGEmBus driver and start [Gamepad Bridge](pc/README.md).
4. Click **Pair** and hold the Sync button on the controller.

## Repository contents

| Folder | Contents |
|---|---|
| [`firmware/`](firmware/README.md) | Source of the ESP32 firmware, how it works, how to flash and build it |
| [`pc/`](pc/README.md) | Gamepad Bridge for Windows, a viewer for the inputs, serial tools |
| [`reference/`](reference/x360_protocol.py) | The protocol in plain Python |
| [`tests/`](tests) | Firmware against reference, and Gamepad Bridge and the viewer against a simulated ESP32. No hardware needed |

## Contributing

- Feel free to try this with other controllers, consoles and boards, and report what happens.
- Record an Xbox with **two or more controllers**: when do they send, and what do sections 2 to 4 hold?
- Measure the transmitted power and spectrum.

Please avoid posting identifiers (e.g. the 8 byte ID of a controller).

## Protocol Specification

Statements below were measured unless specified otherwise. *Inferred* means it was deduced from the recordings, *unknown* means it is not known yet.

Symbols are counted from 0, and symbol 0 is the first one sent. Unless noted, the first symbol of a byte or number is its highest bit (MSB-first).

### Radio

| Property | Value |
|---|---|
| Band | 2402 to 2482 MHz, 41 channels, 2 MHz apart: channel `n` is at `2402 + 2n` MHz |
| Modulation | Binary GMSK. A 1 raises the frequency |
| Symbol rate | 1.3333 Msymbol/s, 0.75 µs per symbol |
| Deviation | About 333 kHz, modulation index 0.5 |
| Gaussian filter | BT about 0.5. This fits best, the exact value is not proven |
| Console packets | Unmodulated carrier for about 23 symbols before and 7 after the packet, at full level |

### One slot

![One slot: A at 0, B at 2736, C at 3561 microseconds, the next slot at 8000](docs/images/slot.svg)

Everything happens in slots of 8 ms, and the console sets the timing. It sends the same information twice, as packets A and B on two channels. A connected
controller answers with one packet, C.

- The console's own clock ran at 8000.16 to 8000.18 µs, seen from an ESP32 with an ordinary crystal.
- C is sent on the channel of the **next** A.
- C has the same length and timing whether or not a button changed, so only decoding it shows which. See [Reports and idle packets](#reports-and-idle-packets).

### Channel hopping

![Channels of 140 slots, computed](docs/images/hopping.svg)

The hopping sequence comes from a 19-bit linear-feedback shift register (LFSR) that every console packet carries unencrypted, in symbols 92 to 110. One packet is enough to know all later channels.

```python
channel_a = (register & 127) % 41
channel_b = (channel_a + 20) % 41

def next_slot(register):
    before = (register & 127) % 41
    while True:
        # XOR of the bits that entered 1, 3, 4, 5, 7, 10, 11, 13, 18 and 19 steps ago
        new = parity(register & 0b1011101001101000011)
        register = new << 18 | register >> 1
        if register & 127 < 123 and (register & 127) % 41 != before:
            return register
```

Symbol 92 is the highest bit. The register skips values from 123 up, which would favour the lowest channels, and never uses a channel twice in a row.

**Substitute channels.** The console avoids channels that are disturbed, a form of adaptive frequency hopping (AFH), and announces this in advance. Symbols 85 to 91 stand for the slots 2 to 8 ahead. A 1 means the
channel as computed. A 0 means: use the channel that packet A had three slots before that one.

- B then repeats its own channel from three slots before.
- *Inferred:* a channel stays excluded for about 600 slots, 4.8 s.
- *Unknown:* what exactly makes the console exclude a channel. Interference such as Wi-Fi is the likely reason.

A console does not have to use substitutes. This firmware never does: it always sends `1111111` in symbols 85 to 91, one bit for each of the seven slots.

### Console packets

![Layout of the console packet](docs/images/console-packet.svg)

| Symbols | Contents |
|---|---|
| 0–31 | Preamble: `01` sixteen times |
| 32–74 | Sync word `1101001100010100110110111110001100111000011` |
| 75–76 | `10`, `01`, `00` in turn, slot by slot |
| 77 | 0 in A, 1 in B |
| 78 | 1 while pairing is open |
| 79–83 | `01100`. *Unknown.* Symbol 81 was 0 for about a second when a controller left. Changing them one at a time did not disturb a connection |
| 84 | 1 while a controller is connected |
| 85–91 | Substitute channels, see above |
| 92–110 | Hop register |
| 111–430 | Four sections of ten bytes, under the [whitening sequence](#whitening-sequence) |
| 431–478 | [Parity](#error-correction) |
| 479–510 | `11000011` four times. Only in A |

*Inferred:* each section belongs to one of four controllers. Only the first was ever in use, with one controller. An empty section is `7F C0` and eight zero bytes.

**Messages.** The first two bytes name the message. `ID` is the controller's identifier, counted from byte 0. Sent by the ESP32, those marked ✓ did what the table says.

| Bytes | Meaning | |
|---|---|---|
| `7F C0` | Empty, no controller connected | ✓ |
| `2F C0 0D D3 43` | Pairing is open | ✓ |
| `2F C0 BC ID4 ID5 ID6 ID7` | Answer to a pairing request | ✓ |
| `6F C0 BB ID4 ID5 ID6 ID7` | Connection accept, the answer to a connection packet | ✓ |
| `0F C0` | Connected, no message | ✓ |
| `88 42` | Light of player 1. *Inferred:* other second bytes set other lights | ✓ |
| `9F C0 00 L R` | Vibration, left and right motor, 0 to 255 each. The console sends it every 2 to 3 slots, also with zeros | ✓ |
| `88 C0` | Switch off | ✓ |
| `8C 1E`, `8C 1F` | In turn, once a second. *Unknown* | |
| `6F C0 AB 03`, `6F C0 CD 03`, `6F C0 EE ID4 ID5 ID6 ID7` | One after another after a controller is lost, for about 60 slots. *Unknown* | |

**The acknowledgement (ACK) bit.** The highest bit of byte 0 tells the controller whether its packet in the previous slot was received: 1 if it was, 0 if it was lost.
For example, "connected, no message" is normally sent as `8F C0`, but as `0F C0` after a loss.

What a 0 does depends on the packet that was lost:

- **Input report:** the controller sends the same report again in the next slot, and keeps repeating it until the bit is 1. A button press is usually sent only once, so this is how a receiver recovers a lost one.
- **Idle packet:** no effect.

### Controller packets

![Layout of the controller packet](docs/images/controller-packet.svg)

| Symbols | Contents |
|---|---|
| 0–31 | Preamble: `01` sixteen times |
| 32–59 | Sync word `0001011001110101100111000011` |
| 60–63 | Opening: together with the type, the kind of packet |
| 64–71 | Zeros |
| 72–87 | Item: a 4-bit number and a 12-bit value. `F` and 0 when there is none |
| 88–95 | Type |
| 96–255 | Body of 20 bytes, under the [whitening sequence](#whitening-sequence) |
| 256–279 | Three zero bytes, under the same sequence |
| 280–327 | [Parity](#error-correction) |

About 13 more symbols follow before the power drops. They are weak and carry nothing known.

| Opening | Type | Kind | Body |
|---|---|---|---|
| `0001` | `28` | Input report | See below |
| `0000` | `3B` | Idle packet: controller present, no change | Zeros |
| `0110` | `90`, then `E5` | Pairing: request, then confirmation | Identifier, 8 bytes |
| `1111` | `91`, then `F7` | Connecting: first and second packet | Identifier. The second adds a list of items |
| `1111` | `D5` | Disconnect packet | Identifier |

#### The input report

| Body byte | Contents |
|---|---|
| 0 | `80` right stick click, `40` left stick click, `20` Back, `10` Start, `08` right, `04` left, `02` down, `01` up |
| 1 | `80` Y, `40` X, `20` B, `10` A, `08` unused, `04` Guide, `02` RB, `01` LB |
| 2, 3 | Left and right trigger, 0 to 255 |
| 4–5, 6–7 | Left stick X and Y, signed 16 bits, little-endian. Right and up are positive |
| 8–9, 10–11 | Right stick X and Y |
| 12–19 | Zeros |

Apart from the byte order of the buttons, these are the twelve bytes that Windows programs know from XInput.

#### Reports and idle packets

The controller sends a packet in every slot, but a report only when something has changed. An untouched controller sends almost nothing but idle packets (`filler` in the code).
While a stick or trigger moves, there is a report in most slots, with all buttons in it. Idle packets look the same whether a button is held or not. So a lost report can mean a lost press,
and the ACK bit is the only way to recover it.

#### Items

In the first packets after connecting, the controller describes itself, one item per packet. Item 1 comes again later.

| Item | Seen | Meaning |
|---|---|---|
| 0, 2, 3, 4 | `020`, `01D`, `003`, `001` | *Unknown* |
| 1 | `3E2`, `3E3`, and `3C2` when switching off | *Inferred:* bits 6 and 7 are the battery level, 3 is full |

### Whitening sequence

The same 62 symbols (`PATTERN` in the reference code) are applied by XOR to the sections of the console packet and the body of the controller packet. Remove them the same way before decoding. The second half is the first one inverted:

```
1100110100100001010111011000100
0011001011011110101000100111011
```

It starts at symbol 96 of a controller packet, and at symbol 119 of a console packet as if it had started earlier, so symbol 111 gets element 54. It repeats without a break.
This is not encryption: it never changes, and it keeps long runs of equal symbols off the air. It was the same in every recording, but all of them are from one pair of devices.

### Error correction

Both devices end their packets with six bytes of **Reed–Solomon parity**, the same code for both:

- Bytes are elements of GF(256) with the polynomial `0x171`, and *α* is the element `0x02`.
- Here the **first symbol of a byte is its lowest bit** (LSB-first), the opposite of the rest of this document.
- Take the coded bytes including the parity as a polynomial, the first byte being the constant term. Its values at *α*⁰ to *α*⁵ are the **syndromes**. In a plain Reed–Solomon code a good packet gives zeros. Here it gives the same six non-zero values every time:

| | Coded symbols | Bytes | Syndromes at *α*⁰ … *α*⁵ |
|---|---|---|---|
| Console | 7–478 | 59 | `E9 73 EB 5F 58 CC` |
| Controller | 32–327 | 37 | `19 D6 93 31 99 C4` |

The non-zero syndromes stand for something before these symbols that is not sent, or for a fixed start value. The parity covers the symbols as sent, with the whitening on. It can repair up to three damaged bytes.
The firmware repairs two, so that noise is not turned into packets.

Every recorded console packet fits this rule, and all controller packets except those with reception errors.
A controller ignored a console that sent zeros in place of the parity. *Unknown:* whether it checks every packet later on.

### Pairing and connecting

![A known controller connects](docs/images/connect.svg)

- **A controller asks any console it hears**, on that console's own hopping sequence. A console packet does not identify its console, so the controller cannot tell in advance which one sent it.
- The connection accept (`welcome` in the code) must be sent immediately. If it is not, the controller asks again a few slots later.
- After the first connection packets the light, the once-a-second message and the reports follow. *Unknown:* whether the controller needs the light or the once-a-second message. This firmware sends both.
- Leaving: the console sends `88 C0`. The controller answers with an item 1 of `3C2` and, 3 or 4 slots later, a disconnect packet. If its batteries are removed, it stops transmitting without one.
- An Xbox starts one more exchange about 230 slots after connecting, `BF C0`. It looks like an authentication. **Connections hold without it, this project does not implement it,
  and its contents are left out here on purpose.**

![Pairing with Sync](docs/images/pairing.svg)

- The controller waits for the console's offer before it sends anything.
- An Xbox keeps pairing open for about 20 s.
- `D3 43` comes from our test console. A controller remembers these two bytes. With arbitrary values it also pairs, but its connections drop after a few seconds. *Unknown:* what they mean, and whether every console sends the same two.
- After the pairing the controller connects like any other, and remembers this console instead of the last one.

### Test vectors

Whole packets with the highest bit first, filled up with zeros at the end. The identifier `11 22 33 44 55 66 77 88` is an example. `python reference/x360_protocol.py` prints these.

<details>
<summary>Six packets and a hop sequence</summary>

```
Console A, closed, nobody connected, slot 0: 511 symbols
  55555555d314dbe33870c7f54b6e881a42bb10cb7a89de69f56c432dea2779a42bb1f337a89de690aec432de5df79a42bb10cb7a89dfdad675673b4987878786
Console B of the same slot: 479 symbols
  55555555d314dbe33874c7f54b6e881a42bb10cb7a89de69f56c432dea2779a42bb1f337a89de690aec432de5df79a42bb10cb7a89df3e11c5ee3954
Console A, welcome for the identifier, slot 1: 511 symbols
  55555555d314dbe33868c7f2a5b6a81b3411dc246a89de69f56c432dea2779a42bb1f337a89de690aec432de5df79a42bb10cb7a89dfeb9c727958af87878786
Controller, first connection packet: 328 symbols
  5555555516759c3f00000091dc036ecc30db33673485762196f513bcd215d8865bd44e8f72b7019fad
Controller, filler: 328 symbols
  5555555516759c3000f0003bcd215d8865bd44ef3485762196f513bcd215d8865bd44e9e5ed7448f78
Controller, report: A and LB, LT 200, left stick fully left: 328 symbols
  5555555516759c3100f00028cd309588653d44ef3485762196f513bcd215d8865bd44e8c237ed9df38
Channels of A from register 2A5B7: 14 9 27 13 9 4 22 34 37 0 2 1
```

The parity of the idle packet (`filler` above), `9E 5E D7 44 8F 78`, is also what a real resting controller sends.
</details>

### How this was reverse engineered

The band, the 41 channels, the modulation and the data rate are in Microsoft's public test report for the FCC (receiver C3K1086), and were checked by measuring. Everything else was determined from recordings: an ESP32
with [ESP-SDR](https://github.com/ESPARGOS/esp-sdr) recorded short pieces of raw signal between a console and its controller, while various actions were triggered. Fields were found by comparing packets, forming hypotheses, and checking them against new recordings. The bulk of this reverse engineering work was performed by LLMs. No Microsoft firmware or drivers were disassembled in the course of this work.

## Credits

- [ESPIQ](https://github.com/Andste82/espiq) by Andste82 discovered how to send arbitrary signals with an original ESP32, by writing samples straight into the radio's DAC (digital-to-analogue converter). **This firmware's transmitter
  uses that method and code derived from ESPIQ.** See [NOTICE.md](NOTICE.md).
- [ESP-SDR](https://github.com/ESPARGOS/esp-sdr) by the ESPARGOS team made the recordings possible.
- [ViGEmBus](https://github.com/nefarius/ViGEmBus) by Nefarius is the driver behind the virtual controller.

## Licence

Copyright (C) 2026 nextguyover

[GPL-3.0-or-later](LICENSE), with an [additional permission](LICENSE-EXCEPTION.md) to link Espressif's binary radio libraries. Where each part comes from: [NOTICE.md](NOTICE.md).
