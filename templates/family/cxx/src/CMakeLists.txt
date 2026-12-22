# SPDX-License-Identifier: MIT
include(GNUInstallDirs)
set(SAMPLE_INCLUDE_DIR ${PROJECT_SOURCE_DIR}/include)

add_library(sample_value STATIC value.cpp)
add_library(sample::value ALIAS sample_value)
target_compile_features(sample_value PUBLIC cxx_std_20)
target_sources(sample_value PUBLIC FILE_SET HEADERS
    BASE_DIRS ${SAMPLE_INCLUDE_DIR}
    FILES ${SAMPLE_INCLUDE_DIR}/sample/value.hpp)
target_include_directories(sample_value PUBLIC
    $<BUILD_INTERFACE:${SAMPLE_INCLUDE_DIR}>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
target_link_libraries(sample_value PRIVATE sample_strict)
house_cxx_version_definitions(sample_value sample PRIVATE)

# The umbrella target alone installs the umbrella header.
add_library(sample_core INTERFACE)
add_library(sample::core ALIAS sample_core)
target_sources(sample_core INTERFACE FILE_SET HEADERS
    BASE_DIRS ${SAMPLE_INCLUDE_DIR}
    FILES ${SAMPLE_INCLUDE_DIR}/sample/sample.hpp)
target_include_directories(sample_core INTERFACE
    $<BUILD_INTERFACE:${SAMPLE_INCLUDE_DIR}>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
target_link_libraries(sample_core INTERFACE sample::value)
