# SPDX-License-Identifier: MIT
# Build context and dependency helpers shared by one build. Part of house.cmake,
# which includes it and is the only supported entry point: the helpers call
# definitions made there. Include is definition-only, including before
# project().
#
# Global properties:
#   HOUSE_CXX_ROOT, HOUSE_CXX_REVISION, HOUSE_CXX_VERSION
#       The one House context a build selects: its root directory, the bare
#       commit the root is at (empty when the root is not a Git checkout) and
#       its release version. Whether the root is clean, dirty or unversioned
#       appears only in messages.
#   HOUSE_CXX_DECLARED_<name>
#       The dependency registry: one property per dependency, named with the
#       lowercase dependency name, holding "<revision>;<declaring owner>". The
#       owner is the project name, or the source directory before project().
#       Other wrappers around the FetchContent declaration share it by reading
#       and writing the same names.
if(NOT COMMAND _house_cxx_no_extra_arguments)
    message(FATAL_ERROR "house_context.cmake is part of house.cmake: include "
        "house.cmake from the same directory instead")
endif()
include_guard(GLOBAL)

# The directory of the House module loaded last, which defines the functions in
# effect. Internal. include_guard(GLOBAL) is keyed by file path, so each House
# copy loads once and the last load wins.
set_property(GLOBAL PROPERTY _HOUSE_CXX_MODULE_DIR "${CMAKE_CURRENT_LIST_DIR}")

# The revision a directory is at and its state: clean, dirty (uncommitted
# changes) or unversioned (no revision). A directory is versioned only when it
# is the top level of its own Git working tree; a copy inside another
# repository is unversioned, because that repository's revision says nothing
# about the copy.
function(_house_cxx_directory_state HOUSE_CXX_DS_DIR HOUSE_CXX_DS_REV_OUT
        HOUSE_CXX_DS_STATE_OUT)
    execute_process(COMMAND git -C "${HOUSE_CXX_DS_DIR}" rev-parse
        --show-toplevel
        OUTPUT_VARIABLE HOUSE_CXX_DS_TOP OUTPUT_STRIP_TRAILING_WHITESPACE
        RESULT_VARIABLE HOUSE_CXX_DS_FAILED ERROR_QUIET)
    if(NOT HOUSE_CXX_DS_FAILED)
        get_filename_component(HOUSE_CXX_DS_TOP_REAL "${HOUSE_CXX_DS_TOP}"
            REALPATH)
        get_filename_component(HOUSE_CXX_DS_DIR_REAL "${HOUSE_CXX_DS_DIR}"
            REALPATH)
        if(NOT HOUSE_CXX_DS_TOP_REAL STREQUAL HOUSE_CXX_DS_DIR_REAL)
            set(HOUSE_CXX_DS_FAILED TRUE)
        endif()
    endif()
    if(NOT HOUSE_CXX_DS_FAILED)
        execute_process(COMMAND git -C "${HOUSE_CXX_DS_DIR}" rev-parse HEAD
            OUTPUT_VARIABLE HOUSE_CXX_DS_REVISION
            OUTPUT_STRIP_TRAILING_WHITESPACE
            RESULT_VARIABLE HOUSE_CXX_DS_FAILED ERROR_QUIET)
    endif()
    if(HOUSE_CXX_DS_FAILED)
        set(${HOUSE_CXX_DS_REV_OUT} "" PARENT_SCOPE)
        set(${HOUSE_CXX_DS_STATE_OUT} "unversioned" PARENT_SCOPE)
        return()
    endif()
    execute_process(COMMAND git -C "${HOUSE_CXX_DS_DIR}" status --porcelain
        OUTPUT_VARIABLE HOUSE_CXX_DS_CHANGES OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_QUIET)
    set(${HOUSE_CXX_DS_REV_OUT} "${HOUSE_CXX_DS_REVISION}" PARENT_SCOPE)
    if(HOUSE_CXX_DS_CHANGES)
        set(${HOUSE_CXX_DS_STATE_OUT} "dirty" PARENT_SCOPE)
    else()
        set(${HOUSE_CXX_DS_STATE_OUT} "clean" PARENT_SCOPE)
    endif()
endfunction()

# Words for a directory's revision and state, for messages.
function(_house_cxx_describe HOUSE_CXX_DE_REVISION HOUSE_CXX_DE_STATE
        HOUSE_CXX_DE_OUT)
    if(HOUSE_CXX_DE_STATE STREQUAL "unversioned")
        set(${HOUSE_CXX_DE_OUT} "an unversioned directory" PARENT_SCOPE)
    elseif(HOUSE_CXX_DE_STATE STREQUAL "dirty")
        set(${HOUSE_CXX_DE_OUT}
            "${HOUSE_CXX_DE_REVISION} with uncommitted changes" PARENT_SCOPE)
    else()
        set(${HOUSE_CXX_DE_OUT} "${HOUSE_CXX_DE_REVISION}" PARENT_SCOPE)
    endif()
endfunction()

function(_house_cxx_describe_directory HOUSE_CXX_DD_DIR HOUSE_CXX_DD_OUT)
    _house_cxx_directory_state("${HOUSE_CXX_DD_DIR}"
        HOUSE_CXX_DD_REVISION HOUSE_CXX_DD_STATE)
    _house_cxx_describe("${HOUSE_CXX_DD_REVISION}" "${HOUSE_CXX_DD_STATE}"
        HOUSE_CXX_DD_TEXT)
    set(${HOUSE_CXX_DD_OUT} "${HOUSE_CXX_DD_TEXT}" PARENT_SCOPE)
endfunction()

# The name a message gives the caller: the project, or the source directory
# before project().
function(_house_cxx_owner HOUSE_CXX_OW_OUT)
    if(PROJECT_NAME)
        set(${HOUSE_CXX_OW_OUT} "${PROJECT_NAME}" PARENT_SCOPE)
    else()
        set(${HOUSE_CXX_OW_OUT} "${CMAKE_CURRENT_SOURCE_DIR}" PARENT_SCOPE)
    endif()
endfunction()

# Select one House context per build, recording the commit the root is at and
# its release version. The first caller wins. The selected root must hold the
# House module loaded last, so every caller's functions come from the selected
# context. Every caller's version must be in
# the selected release line (same major, and same minor while the major is 0)
# and at or below the selected version.
function(house_cxx_context HOUSE_CXX_CTX_ROOT HOUSE_CXX_CTX_REVISION
        HOUSE_CXX_CTX_VERSION)
    _house_cxx_no_extra_arguments("house_cxx_context" ${ARGN})
    if(NOT HOUSE_CXX_CTX_ROOT OR NOT HOUSE_CXX_CTX_REVISION)
        message(FATAL_ERROR
            "house_cxx_context: ROOT and REVISION must not be empty")
    endif()
    # REVISION is the caller's pin, whatever the selected root is at. CMake
    # regular expressions have no repetition counts; check the length.
    string(LENGTH "${HOUSE_CXX_CTX_REVISION}" HOUSE_CXX_CTX_LENGTH)
    if(NOT HOUSE_CXX_CTX_REVISION MATCHES "^[0-9a-f]+$"
            OR NOT (HOUSE_CXX_CTX_LENGTH EQUAL 40 OR
                HOUSE_CXX_CTX_LENGTH EQUAL 64))
        message(FATAL_ERROR "house_cxx_context: REVISION must be a full "
            "lowercase commit object ID, got '${HOUSE_CXX_CTX_REVISION}'")
    endif()
    set(HOUSE_CXX_CTX_PATTERN "^([0-9]+)\\.([0-9]+)\\.[0-9]+$")
    if(NOT HOUSE_CXX_CTX_VERSION MATCHES "${HOUSE_CXX_CTX_PATTERN}")
        message(FATAL_ERROR
            "house_cxx_context: VERSION must be MAJOR.MINOR.PATCH, got "
            "'${HOUSE_CXX_CTX_VERSION}'")
    endif()
    _house_cxx_owner(HOUSE_CXX_CTX_OWNER)
    get_property(HOUSE_CXX_CTX_SELECTED GLOBAL PROPERTY HOUSE_CXX_ROOT)
    if(NOT HOUSE_CXX_CTX_SELECTED)
        _house_cxx_directory_state("${HOUSE_CXX_CTX_ROOT}"
            HOUSE_CXX_CTX_AT HOUSE_CXX_CTX_STATE)
        _house_cxx_describe("${HOUSE_CXX_CTX_AT}" "${HOUSE_CXX_CTX_STATE}"
            HOUSE_CXX_CTX_EFFECTIVE)
        set_property(GLOBAL PROPERTY HOUSE_CXX_ROOT "${HOUSE_CXX_CTX_ROOT}")
        set_property(GLOBAL PROPERTY HOUSE_CXX_REVISION "${HOUSE_CXX_CTX_AT}")
        set_property(GLOBAL PROPERTY HOUSE_CXX_VERSION
            "${HOUSE_CXX_CTX_VERSION}")
        if(HOUSE_CXX_CTX_STATE STREQUAL "clean" AND
                HOUSE_CXX_CTX_AT STREQUAL HOUSE_CXX_CTX_REVISION)
            message(STATUS "house: context ${HOUSE_CXX_CTX_EFFECTIVE} "
                "(version ${HOUSE_CXX_CTX_VERSION}) at ${HOUSE_CXX_CTX_ROOT}")
        else()
            message(STATUS "house: context override "
                "${HOUSE_CXX_CTX_EFFECTIVE} "
                "(version ${HOUSE_CXX_CTX_VERSION}) at ${HOUSE_CXX_CTX_ROOT}; "
                "${HOUSE_CXX_CTX_OWNER} pins ${HOUSE_CXX_CTX_REVISION}")
        endif()
    endif()
    get_property(HOUSE_CXX_CTX_ACTIVE_ROOT GLOBAL PROPERTY HOUSE_CXX_ROOT)
    get_property(HOUSE_CXX_CTX_ACTIVE_REVISION GLOBAL PROPERTY HOUSE_CXX_REVISION)
    get_property(HOUSE_CXX_CTX_ACTIVE_VERSION GLOBAL PROPERTY HOUSE_CXX_VERSION)
    get_property(HOUSE_CXX_CTX_LOADED GLOBAL PROPERTY _HOUSE_CXX_MODULE_DIR)
    get_filename_component(HOUSE_CXX_CTX_LOADED_REAL
        "${HOUSE_CXX_CTX_LOADED}" REALPATH)
    get_filename_component(HOUSE_CXX_CTX_ACTIVE_REAL
        "${HOUSE_CXX_CTX_ACTIVE_ROOT}/cxx/cmake" REALPATH)
    if(NOT HOUSE_CXX_CTX_LOADED_REAL STREQUAL HOUSE_CXX_CTX_ACTIVE_REAL)
        message(FATAL_ERROR
            "house_cxx_context: the selected root ${HOUSE_CXX_CTX_ACTIVE_ROOT} "
            "holds ${HOUSE_CXX_CTX_ACTIVE_ROOT}/cxx/cmake, but this build "
            "loaded House from ${HOUSE_CXX_CTX_LOADED}. Include house.cmake "
            "from the selected root only.")
    endif()
    _house_cxx_directory_state("${HOUSE_CXX_CTX_ACTIVE_ROOT}"
        HOUSE_CXX_CTX_ACTIVE_AT HOUSE_CXX_CTX_ACTIVE_STATE)
    _house_cxx_describe("${HOUSE_CXX_CTX_ACTIVE_AT}"
        "${HOUSE_CXX_CTX_ACTIVE_STATE}" HOUSE_CXX_CTX_ACTIVE_WORDS)
    string(REGEX MATCH "${HOUSE_CXX_CTX_PATTERN}" HOUSE_CXX_CTX_IGNORED
        "${HOUSE_CXX_CTX_ACTIVE_VERSION}")
    set(HOUSE_CXX_CTX_SELECTED_MAJOR "${CMAKE_MATCH_1}")
    set(HOUSE_CXX_CTX_SELECTED_MINOR "${CMAKE_MATCH_2}")
    string(REGEX MATCH "${HOUSE_CXX_CTX_PATTERN}" HOUSE_CXX_CTX_IGNORED
        "${HOUSE_CXX_CTX_VERSION}")
    if(NOT HOUSE_CXX_CTX_SELECTED_MAJOR EQUAL CMAKE_MATCH_1 OR
            (HOUSE_CXX_CTX_SELECTED_MAJOR EQUAL 0 AND
                NOT HOUSE_CXX_CTX_SELECTED_MINOR EQUAL CMAKE_MATCH_2))
        message(FATAL_ERROR
            "house: ${HOUSE_CXX_CTX_OWNER} pins version "
            "${HOUSE_CXX_CTX_VERSION} (${HOUSE_CXX_CTX_REVISION} at "
            "${HOUSE_CXX_CTX_ROOT}), but this build selected version "
            "${HOUSE_CXX_CTX_ACTIVE_VERSION} (${HOUSE_CXX_CTX_ACTIVE_WORDS} "
            "at ${HOUSE_CXX_CTX_ACTIVE_ROOT}). Align the House pins or supply "
            "a compatible context from the parent.")
    endif()
    if(HOUSE_CXX_CTX_ACTIVE_VERSION VERSION_LESS HOUSE_CXX_CTX_VERSION)
        message(FATAL_ERROR
            "house: ${HOUSE_CXX_CTX_OWNER} needs version "
            "${HOUSE_CXX_CTX_VERSION} (${HOUSE_CXX_CTX_REVISION} at "
            "${HOUSE_CXX_CTX_ROOT}), but this build selected the older "
            "version ${HOUSE_CXX_CTX_ACTIVE_VERSION} "
            "(${HOUSE_CXX_CTX_ACTIVE_WORDS} at ${HOUSE_CXX_CTX_ACTIVE_ROOT}). "
            "Raise the parent's House pin to version ${HOUSE_CXX_CTX_VERSION} "
            "or later within the compatible line.")
    endif()
    if(HOUSE_CXX_CTX_SELECTED AND
            (NOT HOUSE_CXX_CTX_ACTIVE_STATE STREQUAL "clean" OR
                NOT HOUSE_CXX_CTX_ACTIVE_AT STREQUAL HOUSE_CXX_CTX_REVISION))
        message(STATUS "house: ${HOUSE_CXX_CTX_OWNER} pins "
            "${HOUSE_CXX_CTX_REVISION}; reusing selected context "
            "${HOUSE_CXX_CTX_ACTIVE_WORDS}")
    endif()
endfunction()

# Declare a dependency for FetchContent. The first declaration in the build
# wins; a later different pin is reported, never silently used.
# FETCHCONTENT_SOURCE_DIR_<NAME> is the explicit override; sibling directories
# are never discovered. Names are case-insensitive, as in FetchContent. Fetches
# skip submodules: FetchContent_Declare treats GIT_SUBMODULES "" as no
# submodules from CMake 3.16, whatever policy CMP0097 says (cmake-policies(7)).
function(house_cxx_dependency HOUSE_CXX_DEP_NAME)
    cmake_parse_arguments(HOUSE_CXX_DEP "" "REPOSITORY;REVISION" "" ${ARGN})
    _house_cxx_check_arguments(HOUSE_CXX_DEP
        "house_cxx_dependency(${HOUSE_CXX_DEP_NAME})")
    if(NOT HOUSE_CXX_DEP_REPOSITORY OR NOT HOUSE_CXX_DEP_REVISION)
        message(FATAL_ERROR "house_cxx_dependency(${HOUSE_CXX_DEP_NAME}): "
            "REPOSITORY and REVISION are required")
    endif()
    # CMake regular expressions have no repetition counts; check the length.
    string(LENGTH "${HOUSE_CXX_DEP_REVISION}" HOUSE_CXX_DEP_LENGTH)
    if(NOT HOUSE_CXX_DEP_REVISION MATCHES "^[0-9a-f]+$"
       OR NOT (HOUSE_CXX_DEP_LENGTH EQUAL 40 OR HOUSE_CXX_DEP_LENGTH EQUAL 64))
        message(FATAL_ERROR "house_cxx_dependency(${HOUSE_CXX_DEP_NAME}): "
            "REVISION must be a full commit object ID, got "
            "'${HOUSE_CXX_DEP_REVISION}'")
    endif()
    if(CMAKE_VERSION VERSION_LESS 3.16)
        message(FATAL_ERROR "house_cxx_dependency requires CMake 3.16 or "
            "later: earlier versions treat GIT_SUBMODULES \"\" as all "
            "submodules")
    endif()
    string(TOLOWER "${HOUSE_CXX_DEP_NAME}" HOUSE_CXX_DEP_LOWER)
    set(HOUSE_CXX_DEP_KEY "HOUSE_CXX_DECLARED_${HOUSE_CXX_DEP_LOWER}")
    _house_cxx_owner(HOUSE_CXX_DEP_OWNER_NOW)
    get_property(HOUSE_CXX_DEP_DECLARED GLOBAL PROPERTY "${HOUSE_CXX_DEP_KEY}")
    if(HOUSE_CXX_DEP_DECLARED)
        string(FIND "${HOUSE_CXX_DEP_DECLARED}" ";" HOUSE_CXX_DEP_SEPARATOR)
        string(SUBSTRING "${HOUSE_CXX_DEP_DECLARED}" 0
            ${HOUSE_CXX_DEP_SEPARATOR} HOUSE_CXX_DEP_SELECTED)
        math(EXPR HOUSE_CXX_DEP_START "${HOUSE_CXX_DEP_SEPARATOR} + 1")
        string(SUBSTRING "${HOUSE_CXX_DEP_DECLARED}" ${HOUSE_CXX_DEP_START} -1
            HOUSE_CXX_DEP_OWNER)
        if(NOT HOUSE_CXX_DEP_SELECTED STREQUAL HOUSE_CXX_DEP_REVISION)
            message(STATUS "house: ${HOUSE_CXX_DEP_NAME} selected "
                "${HOUSE_CXX_DEP_SELECTED} from ${HOUSE_CXX_DEP_OWNER}; "
                "${HOUSE_CXX_DEP_OWNER_NOW} pins ${HOUSE_CXX_DEP_REVISION}, "
                "which is not used")
        endif()
        return()
    endif()
    set_property(GLOBAL PROPERTY "${HOUSE_CXX_DEP_KEY}"
        "${HOUSE_CXX_DEP_REVISION};${HOUSE_CXX_DEP_OWNER_NOW}")
    string(TOUPPER "${HOUSE_CXX_DEP_NAME}" HOUSE_CXX_DEP_UPPER)
    set(HOUSE_CXX_DEP_OVERRIDE "${FETCHCONTENT_SOURCE_DIR_${HOUSE_CXX_DEP_UPPER}}")
    if(HOUSE_CXX_DEP_OVERRIDE)
        _house_cxx_describe_directory("${HOUSE_CXX_DEP_OVERRIDE}"
            HOUSE_CXX_DEP_DESCRIPTION)
        message(STATUS "house: ${HOUSE_CXX_DEP_NAME} override "
            "${HOUSE_CXX_DEP_OVERRIDE} at ${HOUSE_CXX_DEP_DESCRIPTION}; "
            "${HOUSE_CXX_DEP_OWNER_NOW} pins ${HOUSE_CXX_DEP_REVISION}")
    else()
        message(STATUS "house: ${HOUSE_CXX_DEP_NAME} pinned "
            "${HOUSE_CXX_DEP_REVISION} by ${HOUSE_CXX_DEP_OWNER_NOW}")
    endif()
    include(FetchContent)
    FetchContent_Declare(${HOUSE_CXX_DEP_NAME}
        GIT_REPOSITORY "${HOUSE_CXX_DEP_REPOSITORY}"
        GIT_TAG "${HOUSE_CXX_DEP_REVISION}"
        GIT_SUBMODULES "")
endfunction()

# Fail when a helper gets no names or prefixes.
function(_house_cxx_require_arguments HOUSE_CXX_RA_CALL HOUSE_CXX_RA_WHAT)
    list(LENGTH ARGN HOUSE_CXX_RA_COUNT)
    if(HOUSE_CXX_RA_COUNT EQUAL 0)
        message(FATAL_ERROR "${HOUSE_CXX_RA_CALL}: no ${HOUSE_CXX_RA_WHAT} given")
    endif()
endfunction()

# Populate the dependencies declared with house_cxx_dependency. A macro so that
# the <name>_SOURCE_DIR and <name>_BINARY_DIR variables FetchContent sets are
# visible to the caller, as with FetchContent_MakeAvailable.
macro(house_cxx_make_available)
    _house_cxx_require_arguments("house_cxx_make_available" "dependency names"
        ${ARGN})
    include(FetchContent)
    FetchContent_MakeAvailable(${ARGN})
endmacro()

# Installing a library installs the dependencies its export names. Each prefix
# names the <PREFIX>_ENABLE_INSTALL option of house_cxx_declare_install_option.
function(house_cxx_propagate_install HOUSE_CXX_PI_PREFIX)
    _house_cxx_require_arguments(
        "house_cxx_propagate_install(${HOUSE_CXX_PI_PREFIX})"
        "dependency prefixes" ${ARGN})
    if(${HOUSE_CXX_PI_PREFIX}_ENABLE_INSTALL)
        foreach(HOUSE_CXX_PI_DEP IN LISTS ARGN)
            set(${HOUSE_CXX_PI_DEP}_ENABLE_INSTALL ON CACHE BOOL
                "Generate install/export rules" FORCE)
        endforeach()
    endif()
endfunction()
