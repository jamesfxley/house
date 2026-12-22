# SPDX-License-Identifier: MIT
cmake_minimum_required(VERSION 3.24)
project(sample_consumer LANGUAGES CXX)
find_package(sample 0.1 CONFIG REQUIRED)
add_executable(consumer main.cpp)
target_link_libraries(consumer PRIVATE sample::value)
