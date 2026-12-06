# Future work

## FW-1: shared cross-target build files

The `arm-none-eabi` CMake toolchain file and the Cortex-M tree profiles live in
a consuming repository. House may take them, so that several repositories reuse
one copy instead of each keeping its own. House declares only the
`arm-none-eabi` tools that `toolchain install` provides (AR-26).
