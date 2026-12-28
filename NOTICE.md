# Origins

Licence: GPL-3.0-or-later ([LICENSE](LICENSE)), with the additional permission in [LICENSE-EXCEPTION.md](LICENSE-EXCEPTION.md) for Espressif's binary radio libraries. That text comes from ESPIQ. The
authors of this project grant the same permission for their own code.

| Files | Origin |
|---|---|
| `firmware/main/reset.c`, `memory.c`, `memory_guard.ld` | [ESPIQ](https://github.com/Andste82/espiq) 0.1.0 (`62111b8`), Copyright (C) 2026 Andste82, shortened |
| `firmware/main/radio.c`, `radio.h` | Derived from ESPIQ's `radio.c`, `tx.c`, `capture.c` and its hardware notes, Copyright (C) 2026 Andste82. Changes Copyright (C) 2026 nextguyover |
| Everything else in `firmware/`, `pc/`, `reference/`, `tests/`, `docs/` | Copyright (C) 2026 nextguyover |
| `pc/virtual_pad.py` | Written for this project. Request codes and structures follow the public header of [ViGEmClient](https://github.com/nefarius/ViGEmClient), Copyright (c) Nefarius Software Solutions, MIT licence |

The method of transmitting, writing samples into the DAC's register from the CPU, is ESPIQ's finding.

Facts about the radio hardware, such as register addresses, also come from [ESP-SDR](https://github.com/ESPARGOS/esp-sdr), [esp32-iq-tx](https://github.com/whstudio123/esp32-iq-tx) and
[zsdr](https://github.com/cyber-murmel/zsdr), partly through ESPIQ. No code was copied from them.

## In the released images

| Part | Licence |
|---|---|
| This project's firmware | GPL-3.0-or-later. Its source is the repository at the release's tag |
| [ESP-IDF](https://github.com/espressif/esp-idf) v6.1.1 | Apache-2.0, with parts under other licences, listed in [its documentation](https://docs.espressif.com/projects/esp-idf/en/v6.1.1/esp32/COPYRIGHT.html) |
| Espressif's radio libraries, [esp-phy-lib](https://github.com/espressif/esp-phy-lib) | Apache-2.0, published only as binaries |

## Names

Xbox and Xbox 360 are trademarks of Microsoft, ESP32 of Espressif Systems. Neither company has anything to do with this project.
