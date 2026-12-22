// SPDX-License-Identifier: MIT
#pragma once

/// \file sample.hpp
/// Every public header of the sample, and its version. It leaves none out.

// misc-include-cleaner accepts these names from a file that includes only this
// header (CXX-13.1).
// IWYU pragma: begin_exports
#include "sample/value.hpp"

// IWYU pragma: end_exports

/// The synthetic sample API.
namespace sample {

/// \name Library version
/// The build fails unless these equal the version in CMakeLists.txt (AR-2).
/// \{

/// Major version component.
inline constexpr int VERSION_MAJOR = 0;
/// Minor version component.
inline constexpr int VERSION_MINOR = 1;
/// Patch version component.
inline constexpr int VERSION_PATCH = 0;

/// \}

}  // namespace sample
