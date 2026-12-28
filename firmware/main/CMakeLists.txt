# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
# reset.c, memory.c and memory_guard.ld come from ESPIQ, radio.* is derived from it (see NOTICE.md).
idf_component_register(SRCS "main.c" "host.c" "link.c" "console.c" "controller.c" "tuner.c" "store.c" "led.c" "radio.c" "modem.c" "reset.c"
                            "memory.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES esp_phy esp_hw_support esp_rom esp_timer esp_hal_wdt esp_hal_uart
                                     esp_driver_uart esp_driver_ledc nvs_flash heap soc hal freertos
                       WHOLE_ARCHIVE)
target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra -Werror)
# One place for the version: firmware/version.txt. ESP-IDF watches this file itself.
set(version_file "${CMAKE_CURRENT_LIST_DIR}/../version.txt")
file(STRINGS "${version_file}" version LIMIT_COUNT 1)
target_compile_definitions(${COMPONENT_LIB} PRIVATE FIRMWARE_VERSION="${version}")
target_linker_script(${COMPONENT_LIB} INTERFACE "${CMAKE_CURRENT_LIST_DIR}/memory_guard.ld")
# Every way to restart has to go through the reset that switches the transmitter off.
foreach(way esp_restart panicHandler xt_unhandled_exception esp_system_abort)
  target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=${way}")
endforeach()
# Keeps the test library from overwriting variables of the system, see radio.c.
target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=rf_rw_init")
