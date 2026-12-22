# SPDX-License-Identifier: MIT
# For a consumer project that compiles installed headers as a strict consumer
# does (AR-40). Include is definition-only; it needs neither house.cmake nor a
# build context.
include_guard(GLOBAL)

include("${CMAKE_CURRENT_LIST_DIR}/house_warnings.cmake")

# Compile <target>'s own sources with the strict warnings and -Werror, and
# search the include directories of imported targets as ordinary ones: a
# compiler reports nothing in a system directory. Sources that reach the target
# through a link interface keep their own options.
function(house_cxx_strict_consumer HOUSE_CXX_ARG_TARGET)
    if(ARGC GREATER 1)
        message(FATAL_ERROR
            "house_cxx_strict_consumer(${HOUSE_CXX_ARG_TARGET}): unrecognised "
            "arguments '${ARGN}'")
    endif()
    if(NOT TARGET "${HOUSE_CXX_ARG_TARGET}")
        message(FATAL_ERROR
            "house_cxx_strict_consumer(${HOUSE_CXX_ARG_TARGET}): no such target")
    endif()
    set_target_properties(${HOUSE_CXX_ARG_TARGET} PROPERTIES
        NO_SYSTEM_FROM_IMPORTED ON)
    # Applied at the end of the directory, so that sources added later and
    # options set later are both seen.
    cmake_language(EVAL CODE "
        cmake_language(DEFER CALL
            _house_cxx_strict_consumer_sources [[${HOUSE_CXX_ARG_TARGET}]])")
endfunction()

function(_house_cxx_strict_consumer_sources HOUSE_CXX_SC_TARGET)
    get_target_property(HOUSE_CXX_SC_SOURCES ${HOUSE_CXX_SC_TARGET} SOURCES)
    if(NOT HOUSE_CXX_SC_SOURCES)
        message(FATAL_ERROR
            "house_cxx_strict_consumer(${HOUSE_CXX_SC_TARGET}): the target has "
            "no sources")
    endif()
    _house_cxx_warning_flags(HOUSE_CXX_SC_COMMON HOUSE_CXX_SC_CXX)
    # A source file's options apply in its whole directory, so each names the
    # targets that asked for them.
    set(HOUSE_CXX_SC_STRICT
        "$<BOOL:$<TARGET_PROPERTY:HOUSE_CXX_STRICT_CONSUMER>>")
    set(HOUSE_CXX_SC_FLAGS "")
    foreach(HOUSE_CXX_SC_FLAG IN LISTS HOUSE_CXX_SC_COMMON ITEMS -Werror)
        list(APPEND HOUSE_CXX_SC_FLAGS
            "$<$<AND:${HOUSE_CXX_SC_STRICT},$<COMPILE_LANGUAGE:C,CXX>>:${HOUSE_CXX_SC_FLAG}>")
    endforeach()
    foreach(HOUSE_CXX_SC_FLAG IN LISTS HOUSE_CXX_SC_CXX)
        list(APPEND HOUSE_CXX_SC_FLAGS
            "$<$<AND:${HOUSE_CXX_SC_STRICT},$<COMPILE_LANGUAGE:CXX>>:${HOUSE_CXX_SC_FLAG}>")
    endforeach()
    set_property(TARGET ${HOUSE_CXX_SC_TARGET}
        PROPERTY HOUSE_CXX_STRICT_CONSUMER ON)

    get_target_property(HOUSE_CXX_SC_DIR ${HOUSE_CXX_SC_TARGET} SOURCE_DIR)
    foreach(HOUSE_CXX_SC_SOURCE IN LISTS HOUSE_CXX_SC_SOURCES)
        if(HOUSE_CXX_SC_SOURCE MATCHES "\\$<")
            message(FATAL_ERROR
                "house_cxx_strict_consumer(${HOUSE_CXX_SC_TARGET}): cannot apply "
                "the warnings to the generator-expression source "
                "'${HOUSE_CXX_SC_SOURCE}'")
        endif()
        cmake_path(ABSOLUTE_PATH HOUSE_CXX_SC_SOURCE
            BASE_DIRECTORY "${HOUSE_CXX_SC_DIR}" NORMALIZE
            OUTPUT_VARIABLE HOUSE_CXX_SC_PATH)
        set_property(SOURCE "${HOUSE_CXX_SC_PATH}"
            TARGET_DIRECTORY ${HOUSE_CXX_SC_TARGET}
            APPEND PROPERTY COMPILE_OPTIONS ${HOUSE_CXX_SC_FLAGS})
    endforeach()
endfunction()
