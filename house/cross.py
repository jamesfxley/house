# SPDX-License-Identifier: MIT
"""Cross trees that build for two Arm cores with arm-none-eabi-gcc (AR-37).

A repository opts in with a `[[trees]]` table naming `house.cross:cortex_m33` or
`house.cross:cortex_m0plus`. A tree is disabled, never an error, where the
compiler is absent.
"""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TOOLCHAIN_FILE = (
    Path(__file__).resolve().parents[1] / "cxx" / "cmake" / "arm-none-eabi.cmake"
)
COMPILER = "arm-none-eabi-g++"
# Without -mfloat-abi GCC selects the soft float ABI for this core, and the
# image would be built without FPU code. It stays last, after -mcpu and -march.
CORTEX_M33_FLAGS = (
    "-mcpu=cortex-m33", "-mthumb", "-march=armv8-m.main+fp+dsp", "-mfloat-abi=softfp",
)
CORTEX_M0PLUS_FLAGS = ("-mcpu=cortex-m0plus", "-mthumb")
FLAG_VARIABLES = (
    "CMAKE_C_FLAGS",
    "CMAKE_CXX_FLAGS",
    "CMAKE_ASM_FLAGS",
    "CMAKE_EXE_LINKER_FLAGS",
)
SEARCH_LIST = re.compile(
    r"#include <\.\.\.> search starts here:\n(.*?)\nEnd of search list",
    re.DOTALL,
)


@dataclass(frozen=True)
class CrossTree:
    """A `TreeProfile` (`house.api`)."""

    name: str
    enabled: bool
    cmake_args: tuple[str, ...] = ()
    env: dict = field(default_factory=dict)
    sync_overlay: dict = field(default_factory=dict)


def system_includes(flags, run=subprocess.run, which=shutil.which):
    """Return clang-tidy arguments naming the cross compiler's system includes.

    Returns nothing for an absent compiler or an unreadable search list. The
    configure step reports a missing toolchain.
    """
    if which(COMPILER) is None:
        return []
    said = run(
        [COMPILER, "-std=c++20", *flags, "-x", "c++", "-E", "-v", "-"],
        input="", capture_output=True, text=True, check=False,
    ).stderr
    found = SEARCH_LIST.search(said)
    if found is None:
        return []
    return [f"--extra-arg=-isystem{line.strip()}" for line in found[1].splitlines()]


def cross_profile(name, flags, run=subprocess.run, which=shutil.which):
    """Return the Release tree for one core, enabled when the compiler exists."""
    if which(COMPILER) is None:
        return CrossTree(name, enabled=False)
    joined = " ".join(flags)
    return CrossTree(
        name,
        enabled=True,
        cmake_args=(
            f"-DCMAKE_TOOLCHAIN_FILE={TOOLCHAIN_FILE}",
            "-DCMAKE_BUILD_TYPE=Release",
            *(f"-D{variable}={joined}" for variable in FLAG_VARIABLES),
        ),
        env={"HOUSE_CLANG_TIDY_ARGS": json.dumps(system_includes(flags, run, which))},
    )


def trees(run=subprocess.run, which=shutil.which):
    """Return the Cortex-M33 and the Cortex-M0+ tree, in that order."""
    return (
        cross_profile("cross-m33", CORTEX_M33_FLAGS, run, which),
        cross_profile("cross-m0plus", CORTEX_M0PLUS_FLAGS, run, which),
    )


cortex_m33, cortex_m0plus = trees()
