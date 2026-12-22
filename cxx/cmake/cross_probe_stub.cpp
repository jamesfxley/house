// SPDX-License-Identifier: MIT
// The linker binds libnosys syscall names to this stub in a cross probe (AR-37).
// The probe is freestanding and never runs. The stub provides definitions
// without link-time warnings or C++ declarations of C library names.
#include <cerrno>

extern "C" int house_cxx_probe_unsupported() {
    errno = ENOSYS;
    return -1;
}
