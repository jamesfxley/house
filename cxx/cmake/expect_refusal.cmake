# SPDX-License-Identifier: MIT
# Builds one target and passes only if the build fails with the expected text
# after "error:" on a diagnostic line (AR-39). A failure for another reason
# does not pass. The text is matched literally.
#
#   cmake -DBUILD_DIR=<dir> -DTARGET=<target> -DEXPECT_FILE=<file holding the text>
#         -P expect_refusal.cmake
cmake_minimum_required(VERSION 3.24)
foreach(HOUSE_CXX_ER_INPUT IN ITEMS BUILD_DIR TARGET EXPECT_FILE)
    if(NOT DEFINED ${HOUSE_CXX_ER_INPUT} OR "${${HOUSE_CXX_ER_INPUT}}" STREQUAL "")
        message(FATAL_ERROR "expect_refusal: ${HOUSE_CXX_ER_INPUT} is not set")
    endif()
endforeach()
file(READ "${EXPECT_FILE}" EXPECT)
if(EXPECT STREQUAL "")
    message(FATAL_ERROR "expect_refusal: the expected text is empty")
endif()

# A compiler quotes by locale (curly quotes in a UTF-8 one), so the expected
# text is exact only in the C locale.
set(ENV{LC_ALL} C)
set(ENV{LANGUAGE} C)
execute_process(
    COMMAND "${CMAKE_COMMAND}" --build "${BUILD_DIR}" --target "${TARGET}"
    OUTPUT_VARIABLE OUT
    ERROR_VARIABLE OUT
    RESULT_VARIABLE STATUS)
if(STATUS EQUAL 0)
    message(FATAL_ERROR "${TARGET} compiled; it was expected to be refused")
endif()

# A build can force coloured diagnostics, whose codes split quoted text.
string(ASCII 27 HOUSE_CXX_ER_ESCAPE)
string(REGEX REPLACE "${HOUSE_CXX_ER_ESCAPE}\\[[0-9;]*[mK]" "" HOUSE_CXX_ER_REST
    "${OUT}")
# The output is walked as one string: a list would split at ';' and brackets.
while(NOT HOUSE_CXX_ER_REST STREQUAL "")
    string(FIND "${HOUSE_CXX_ER_REST}" "\n" HOUSE_CXX_ER_END)
    if(HOUSE_CXX_ER_END EQUAL -1)
        set(HOUSE_CXX_ER_LINE "${HOUSE_CXX_ER_REST}")
        set(HOUSE_CXX_ER_REST "")
    else()
        string(SUBSTRING "${HOUSE_CXX_ER_REST}" 0 ${HOUSE_CXX_ER_END}
            HOUSE_CXX_ER_LINE)
        math(EXPR HOUSE_CXX_ER_END "${HOUSE_CXX_ER_END} + 1")
        string(SUBSTRING "${HOUSE_CXX_ER_REST}" ${HOUSE_CXX_ER_END} -1
            HOUSE_CXX_ER_REST)
    endif()
    # The compiler's source excerpt is not a diagnostic.
    if(HOUSE_CXX_ER_LINE MATCHES "^ *[0-9]* \\|")
        continue()
    endif()
    string(FIND "${HOUSE_CXX_ER_LINE}" "error:" HOUSE_CXX_ER_ERROR)
    if(HOUSE_CXX_ER_ERROR EQUAL -1)
        continue()
    endif()
    # The path before "error:" is not part of the message.
    math(EXPR HOUSE_CXX_ER_ERROR "${HOUSE_CXX_ER_ERROR} + 6")
    string(SUBSTRING "${HOUSE_CXX_ER_LINE}" ${HOUSE_CXX_ER_ERROR} -1
        HOUSE_CXX_ER_MESSAGE)
    string(FIND "${HOUSE_CXX_ER_MESSAGE}" "${EXPECT}" HOUSE_CXX_ER_FOUND)
    if(NOT HOUSE_CXX_ER_FOUND EQUAL -1)
        return()
    endif()
endwhile()
message(FATAL_ERROR
    "${TARGET} failed, but no 'error:' message says '${EXPECT}':\n${OUT}")
