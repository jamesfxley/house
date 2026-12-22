# Requirements

**AR-1** — The sample returns one. The sample test passes exactly when its
result is one. Replace this synthetic requirement and test together when
starting the product.

**AR-2** — The version constants in the umbrella header equal the version in
`CMakeLists.txt`. A `static_assert` in the library and a host test check them.

| ID | Test | Criterion |
|---|---|---|
| AR-1 | `Value.IsOne` | The result is one |
| AR-2 | `static_assert` in `src/value.cpp`; `Sample.VersionMatchesTheBuildSystem` | Major, minor and patch are equal |
