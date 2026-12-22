// SPDX-License-Identifier: MIT
#include "sample/value.hpp"

#include "sample/sample.hpp"

static_assert(sample::VERSION_MAJOR == SAMPLE_CMAKE_VERSION_MAJOR);
static_assert(sample::VERSION_MINOR == SAMPLE_CMAKE_VERSION_MINOR);
static_assert(sample::VERSION_PATCH == SAMPLE_CMAKE_VERSION_PATCH);

namespace sample {
int value() { return 1; }
}  // namespace sample
