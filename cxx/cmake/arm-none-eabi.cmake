# SPDX-License-Identifier: MIT
# Cross toolchain for arm-none-eabi-gcc, with no SDK (AR-37). The cross profiles
# in house/cross.py name this file and supply the core flags.
set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)

find_program(HOUSE_CXX_ARM_GCC arm-none-eabi-gcc REQUIRED)
find_program(HOUSE_CXX_ARM_GXX arm-none-eabi-g++ REQUIRED)
set(CMAKE_C_COMPILER "${HOUSE_CXX_ARM_GCC}")
set(CMAKE_CXX_COMPILER "${HOUSE_CXX_ARM_GXX}")

# No hosted runtime exists to link a test executable during compiler checks.
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)

# The profiles pass C and assembler flags. A project of C++ alone never reads
# them, and CMake then warns that they were not used; reading them here
# prevents that warning.
set(HOUSE_CXX_ARM_FLAGS_READ "${CMAKE_C_FLAGS}" "${CMAKE_ASM_FLAGS}")
