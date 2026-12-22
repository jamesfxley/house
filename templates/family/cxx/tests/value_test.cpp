// SPDX-License-Identifier: MIT
// The sample value.
#include "sample/value.hpp"

#include <gtest/gtest.h>

namespace {

// AR-1
TEST(Value, IsOne) { EXPECT_EQ(sample::value(), 1); }

}  // namespace
