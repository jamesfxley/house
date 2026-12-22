// SPDX-License-Identifier: MIT
// The umbrella header's version constants equal the build system's version.
#include "sample/sample.hpp"

#include <gtest/gtest.h>

namespace {

// AR-2
TEST(Sample, VersionMatchesTheBuildSystem) {
    EXPECT_EQ(sample::VERSION_MAJOR, SAMPLE_CMAKE_VERSION_MAJOR);
    EXPECT_EQ(sample::VERSION_MINOR, SAMPLE_CMAKE_VERSION_MINOR);
    EXPECT_EQ(sample::VERSION_PATCH, SAMPLE_CMAKE_VERSION_PATCH);
}

}  // namespace
