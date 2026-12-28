# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 nextguyover
cmake_minimum_required(VERSION 3.22)
# 1: a normal build. 0: it can only broadcast and never answers a controller.
set(HOST_CONNECT 1 CACHE STRING "May the host answer a controller?")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
idf_build_set_property(COMPILE_DEFINITIONS "HOST_CONNECT=${HOST_CONNECT}" APPEND)
project(x360_wireless)
