# SPDX-License-Identifier: MIT
# The strict warning set (AR-8, AR-40). house.cmake and house_consumer.cmake
# include this file. Include is definition-only.
include_guard(GLOBAL)

# Set <common> to the warnings for C and C++, and <cxx> to those for C++ alone.
# The project's C++ compiler selects the GNU-only ones.
function(_house_cxx_warning_flags HOUSE_CXX_WF_COMMON HOUSE_CXX_WF_CXX)
    set(HOUSE_CXX_WF_WARNINGS
        -Wall
        -Wextra
        -Wpedantic
        -Wshadow
        -Wconversion
        -Wsign-conversion
        -Wformat=2
        -Werror=format-security
        -Wimplicit-fallthrough
        -Wnull-dereference
        -Wdouble-promotion
        -Wcast-qual
        -Wcast-align
        -Wundef
        -Wunused
        -Wmisleading-indentation
    )

    set(HOUSE_CXX_WF_WARNINGS_CXX
        -Wold-style-cast
        -Woverloaded-virtual
        -Wnon-virtual-dtor
        -Wextra-semi
    )

    if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
        list(APPEND HOUSE_CXX_WF_WARNINGS
            -Wduplicated-cond
            -Wduplicated-branches
            -Wlogical-op
            -Wtrampolines
        )
        list(APPEND HOUSE_CXX_WF_WARNINGS_CXX -Wuseless-cast)
    endif()

    set(${HOUSE_CXX_WF_COMMON} "${HOUSE_CXX_WF_WARNINGS}" PARENT_SCOPE)
    set(${HOUSE_CXX_WF_CXX} "${HOUSE_CXX_WF_WARNINGS_CXX}" PARENT_SCOPE)
endfunction()
