# SPDX-License-Identifier: MIT
house_cxx_add_module_test(sample core SOURCES sample_test.cpp)
house_cxx_version_definitions(sample_core_tests sample PRIVATE)
house_cxx_add_module_test(sample value SOURCES value_test.cpp)

# The consumer gate builds this source against the installed package. Building it
# here as well gives lint its compile command.
add_executable(sample_consumer_source consumer/main.cpp)
target_link_libraries(sample_consumer_source PRIVATE sample::core sample_strict)
add_test(NAME sample.consumer_source COMMAND sample_consumer_source)
