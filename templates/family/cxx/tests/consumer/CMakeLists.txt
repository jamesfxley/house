# SPDX-License-Identifier: MIT
cmake_minimum_required(VERSION 3.26)
project(sample_consumer LANGUAGES CXX)
include(house_consumer)
find_package(sample CONFIG REQUIRED)
add_executable(consumer main.cpp)
target_link_libraries(consumer PRIVATE sample::core)
house_cxx_strict_consumer(consumer)
