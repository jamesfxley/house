// SPDX-License-Identifier: MIT
// The umbrella header alone supplies the public API of the installed package.
#include "sample/sample.hpp"

int main() {
    return sample::value() == 1 && sample::VERSION_MAJOR >= 0 ? 0 : 1;
}
