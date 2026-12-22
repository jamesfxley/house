# SPDX-License-Identifier: MIT
"""Run the build context and dependency helpers in actual CMake projects (AR-25)."""

import json
import shutil

import pytest

from house.sync import BOOTSTRAP_TEXT
from tests.cmake_support import Project
from tests.conftest import ROOT, commit, git, init

CXX = ROOT / "cxx"
PIN = "a" * 40
OTHER_PIN = "b" * 40


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path / "project")


@pytest.fixture
def places(tmp_path):
    """Return a function that makes a committed directory and gives its commit."""

    def make(name):
        root = init(tmp_path / name)
        (root / "file.txt").write_text(name + "\n", encoding="utf-8")
        return root, commit(root)

    return make


@pytest.fixture
def houses(tmp_path):
    """Return a function that makes a committed House copy and gives its commit."""

    def make(name):
        root = house_copy(init(tmp_path / name))
        (root / "name.txt").write_text(name + "\n", encoding="utf-8")
        return root, commit(root)

    return make


def house_copy(destination):
    shutil.copytree(CXX / "cmake", destination / "cxx/cmake")
    return destination


def module(root):
    return root / "cxx/cmake/house.cmake"


def configure(project, body, *args, module=None, minimum=None, **keywords):
    """Configure with another House copy or minimum CMake version."""
    if module:
        project.module = module
    if minimum:
        project.minimum = minimum
    return project.configure(body, *args, **keywords)


def context(root, revision, version):
    return f'house_cxx_context("{root}" "{revision}" "{version}")\n'


SHOW = """
get_property(root GLOBAL PROPERTY HOUSE_CXX_ROOT)
get_property(revision GLOBAL PROPERTY HOUSE_CXX_REVISION)
get_property(version GLOBAL PROPERTY HOUSE_CXX_VERSION)
message(STATUS "selected root=${root} revision=[${revision}] version=${version}")
"""


def flat(output):
    return " ".join(output.split())


def test_the_first_context_wins_and_records_its_properties(
    project, houses, places,
):
    first, first_commit = houses("first")
    second, second_commit = places("second")
    output = flat(
        configure(
            project,
            context(first, first_commit, "0.4.1")
            + context(second, second_commit, "0.4.1")
            + SHOW,
            module=module(first),
        ),
    )
    assert f"selected root={first} revision=[{first_commit}] version=0.4.1" in output
    assert f"house: context {first_commit} (version 0.4.1) at {first}" in output
    assert f"pins {second_commit}; reusing selected context {first_commit}" in output
    assert str(second) not in output.split("selected root=")[1]


@pytest.mark.parametrize(
    ("selected", "requested"),
    [("0.5.2", "0.5.1"), ("0.5.2", "0.5.2"), ("1.4.0", "1.2.0"), ("2.0.0", "2.0.0")],
)
def test_a_compatible_older_pin_reuses_the_selected_context(
    project, houses, places, selected, requested,
):
    first, first_commit = houses("first")
    second, second_commit = places("second")
    output = configure(
        project,
        context(first, first_commit, selected)
        + context(second, second_commit, requested)
        + SHOW,
        module=module(first),
    )
    assert f"selected root={first} revision=[{first_commit}]" in flat(output)
    assert f"version={selected}" in flat(output)


@pytest.mark.parametrize(
    ("selected", "requested"),
    [
        ("1.2.0", "2.0.0"),
        ("1.2.0", "0.9.0"),
        ("0.5.0", "0.4.9"),
        ("0.5.0", "0.6.0"),
        ("0.5.3", "1.5.3"),
    ],
)
def test_an_incompatible_release_line_fails_naming_both_pins(
    project, houses, places, selected, requested,
):
    first, first_commit = houses("first")
    second, second_commit = places("second")
    configure(
        project,
        context(first, first_commit, selected)
        + context(second, second_commit, requested),
        module=module(first),
        expected=(
            f"pins version {requested} ({second_commit} at {second}), but this "
            f"build selected version {selected} ({first_commit} at {first})"
        ),
    )


@pytest.mark.parametrize(
    ("selected", "requested"), [("0.5.0", "0.5.1"), ("1.2.0", "1.3.0")],
)
def test_a_request_newer_than_the_selected_version_fails(
    project, houses, places, selected, requested,
):
    first, first_commit = houses("first")
    second, second_commit = places("second")
    configure(
        project,
        context(first, first_commit, selected)
        + context(second, second_commit, requested),
        module=module(first),
        expected=(
            f"needs version {requested} ({second_commit} at {second}), but this "
            f"build selected the older version {selected} ({first_commit} at {first})"
        ),
    )


@pytest.mark.parametrize("version", ["", "1.2", "v1.2.3", "1.2.3-rc1"])
def test_a_malformed_version_is_refused(project, houses, version):
    first, first_commit = houses("first")
    configure(
        project,
        context(first, first_commit, version),
        module=module(first),
        expected="VERSION must be MAJOR.MINOR.PATCH",
    )


def test_an_empty_root_or_revision_is_refused(project, houses):
    first, first_commit = houses("first")
    configure(
        project,
        context("", first_commit, "0.4.1"),
        module=module(first),
        expected="ROOT and REVISION must not",
    )
    configure(
        project,
        context(first, "", "0.4.1"),
        module=module(first),
        expected="ROOT and REVISION must not",
    )


def test_the_revision_property_is_the_bare_commit_whatever_the_state(
    project, houses,
):
    clean, clean_commit = houses("clean")
    dirty, dirty_commit = houses("dirty")
    (dirty / "cxx/cmake/house.cmake").write_text(
        module(dirty).read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8",
    )
    plain = house_copy(project.root.parent / "plain")
    for root, expected in ((clean, clean_commit), (dirty, dirty_commit), (plain, "")):
        output = flat(
            configure(
                project,
                context(root, PIN, "0.4.1") + SHOW, module=module(root),
            ),
        )
        assert f"selected root={root} revision=[{expected}] version=0.4.1" in output
        shutil.rmtree(project.build)


@pytest.fixture
def nested_house(tmp_path):
    """Return a House copy inside an unrelated repository with changes."""
    outer = init(tmp_path / "outer")
    (outer / "tracked.txt").write_text("outer\n", encoding="utf-8")
    commit(outer)
    (outer / "tracked.txt").write_text("edited\n", encoding="utf-8")
    return house_copy(outer / "vendor/house")


def test_a_copy_inside_another_repository_is_unversioned(project, nested_house):
    output = flat(
        configure(
            project,
            context(nested_house, PIN, "0.4.1") + SHOW,
            module=module(nested_house),
        ),
    )
    assert f"selected root={nested_house} revision=[] version=0.4.1" in output
    assert "context override an unversioned directory" in output
    assert "uncommitted" not in output


def test_a_dependency_override_inside_another_repository_is_unversioned(
    project, nested_house,
):
    (nested_house / "CMakeLists.txt").write_text("", encoding="utf-8")
    output = flat(
        configure(
            project,
            "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
            f"REVISION {PIN})",
            f"-DFETCHCONTENT_SOURCE_DIR_ALPHA={nested_house}",
        ),
    )
    assert f"house: alpha override {nested_house} at an unversioned directory" in output


def test_a_root_reached_through_a_symlink_is_versioned(project, houses, tmp_path):
    real, real_commit = houses("real")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    output = flat(
        configure(
            project,
            context(link, real_commit, "0.4.1") + SHOW,
            module=module(real),
        ),
    )
    assert f"revision=[{real_commit}]" in output
    assert "context override" not in output


def test_an_override_is_reported_with_its_state(project, houses):
    clean, clean_commit = houses("clean")
    dirty, dirty_commit = houses("dirty")
    (dirty / "cxx/cmake/house.cmake").write_text(
        module(dirty).read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8",
    )
    plain = house_copy(project.root.parent / "plain")
    cases = [
        (clean, "context override " + clean_commit),
        (dirty, "context override " + dirty_commit + " with uncommitted changes"),
        (plain, "context override an unversioned directory"),
    ]
    for root, expected in cases:
        output = flat(
            configure(project, context(root, PIN, "0.4.1"), module=module(root)),
        )
        assert expected in output
        assert f"synthetic pins {PIN}" in output
        shutil.rmtree(project.build)
    output = flat(
        configure(
            project,
            context(clean, clean_commit, "0.4.1"), module=module(clean),
        ),
    )
    assert "context override" not in output
    assert f"house: context {clean_commit}" in output


def test_a_dirty_root_at_the_pinned_commit_is_still_an_override(project, houses):
    dirty, dirty_commit = houses("dirty")
    (dirty / "cxx/cmake/house.cmake").write_text(
        module(dirty).read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8",
    )
    other = "d" * 40
    output = flat(
        configure(
            project,
            context(dirty, dirty_commit, "0.4.1")
            + context("/elsewhere", dirty_commit, "0.4.1")
            + context("/elsewhere", other, "0.4.1"),
            module=module(dirty),
        ),
    )
    assert (
        f"context override {dirty_commit} with uncommitted changes "
        f"(version 0.4.1) at {dirty}; synthetic pins {dirty_commit}"
    ) in output
    assert (
        f"synthetic pins {dirty_commit}; reusing selected context {dirty_commit} "
        "with uncommitted changes"
    ) in output
    assert (
        f"synthetic pins {other}; reusing selected context {dirty_commit} "
        "with uncommitted changes"
    ) in output


def test_the_selected_root_must_be_the_loaded_house_module(project, houses):
    loaded, loaded_commit = houses("loaded")
    other, other_commit = houses("other")
    configure(
        project,
        context(other, other_commit, "0.4.1"),
        module=module(loaded),
        expected=(
            f"the selected root {other} holds {other}/cxx/cmake, but this build "
            f"loaded House from {loaded}/cxx/cmake"
        ),
    )
    configure(project, context(loaded, loaded_commit, "0.4.1"), module=module(loaded))


def test_a_later_caller_may_name_another_house_copy(project, houses):
    loaded, loaded_commit = houses("loaded")
    other, other_commit = houses("other")
    output = flat(
        configure(
            project,
            context(loaded, loaded_commit, "0.4.1")
            + context(other, other_commit, "0.4.1")
            + SHOW,
            module=module(loaded),
        ),
    )
    assert f"selected root={loaded} " in output
    assert f"reusing selected context {loaded_commit}" in output


def test_before_project_the_source_directory_names_the_caller(project, houses):
    first, _ = houses("first")
    project.write(
        "CMakeLists.txt",
        "cmake_minimum_required(VERSION 3.24)\n"
        f"include({json.dumps(module(first).as_posix())})\n"
        + context(first, PIN, "0.4.1")
        + context(first, OTHER_PIN, "0.4.1")
        + "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
        f"REVISION {PIN})\n"
        "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
        f"REVISION {OTHER_PIN})\n"
        "get_property(registry GLOBAL PROPERTY HOUSE_CXX_DECLARED_alpha)\n"
        'message(STATUS "registry=${registry}")\n'
        "project(synthetic LANGUAGES NONE)\n",
    )
    output = run(project)
    here = project.root.as_posix()
    assert f"{here} pins {PIN}" in output
    assert f"{here} pins {OTHER_PIN}; reusing" in output
    assert f"house: alpha pinned {PIN} by {here}" in output
    assert f"alpha selected {PIN} from {here}; {here} pins {OTHER_PIN}" in output
    assert f"registry={PIN};{here}" in output


def test_dependencies_declare_once_and_report_a_later_pin(project):
    output = flat(
        configure(
            project,
            f"""
house_cxx_dependency(alpha REPOSITORY https://example.invalid/alpha.git
    REVISION {PIN})
house_cxx_dependency(alpha REPOSITORY https://example.invalid/alpha.git
    REVISION {PIN})
house_cxx_dependency(alpha REPOSITORY https://example.invalid/alpha.git
    REVISION {OTHER_PIN})
get_property(registry GLOBAL PROPERTY HOUSE_CXX_DECLARED_alpha)
message(STATUS "registry=${{registry}}")
""",
        ),
    )
    assert f"house: alpha pinned {PIN} by synthetic" in output
    assert output.count("house: alpha pinned") == 1
    assert (
        f"house: alpha selected {PIN} from synthetic; synthetic pins {OTHER_PIN}, "
        "which is not used" in output
    )
    assert output.count("which is not used") == 1
    assert f"registry={PIN};synthetic" in output


def test_a_sha256_revision_is_accepted(project):
    configure(
        project,
        "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
        f"REVISION {'c' * 64})",
    )


@pytest.mark.parametrize(
    "revision", ["main", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 63],
)
def test_a_malformed_revision_fails(project, revision):
    configure(
        project,
        "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
        f"REVISION {revision})",
        expected="REVISION must be a full commit object ID",
    )


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (f"REVISION {PIN}", "REPOSITORY and REVISION are required"),
        ("REPOSITORY https://example.invalid/a.git", "are required"),
        (f"REPOSITORY u REVISION {PIN} EXTRA", "unrecognised arguments"),
        ("REPOSITORY REVISION", "no value given for"),
    ],
)
def test_dependency_arguments_are_checked(project, arguments, expected):
    configure(project, f"house_cxx_dependency(alpha {arguments})", expected=expected)


def test_dependency_names_are_case_insensitive(project):
    output = flat(
        configure(
            project,
            f"""
house_cxx_dependency(Alpha REPOSITORY https://example.invalid/a.git
    REVISION {PIN})
house_cxx_dependency(ALPHA REPOSITORY https://example.invalid/a.git
    REVISION {PIN})
house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git
    REVISION {OTHER_PIN})
get_property(registry GLOBAL PROPERTY HOUSE_CXX_DECLARED_alpha)
get_property(mixed GLOBAL PROPERTY HOUSE_CXX_DECLARED_Alpha SET)
message(STATUS "registry=${{registry}} mixed-case-set=${{mixed}}")
""",
        ),
    )
    assert output.count("pinned") == 1
    assert (
        f"house: alpha selected {PIN} from synthetic; synthetic pins {OTHER_PIN}"
        in output
    )
    assert f"registry={PIN};synthetic mixed-case-set=" in output


def test_dependencies_need_cmake_3_16_for_empty_submodules(project):
    configure(
        project,
        "set(CMAKE_VERSION 3.15.0)\n"
        "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
        f"REVISION {PIN})",
        expected="requires CMake 3.16 or later",
    )


@pytest.fixture
def with_submodule(tmp_path, monkeypatch):
    """Return a committed repository whose commit has a submodule."""
    # Git refuses file transport for submodules unless allowed; keep it local.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")

    def make(name, files):
        inner = init(tmp_path / (name + "-inner"))
        (inner / "marker.txt").write_text("inner\n", encoding="utf-8")
        commit(inner)
        outer = init(tmp_path / name)
        for path, text in files.items():
            (outer / path).parent.mkdir(parents=True, exist_ok=True)
            (outer / path).write_text(text, encoding="utf-8")
        git(outer, "submodule", "--quiet", "add", inner.as_uri(), "sub")
        return outer, commit(outer)

    return make


PROBE = (
    'if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/sub/marker.txt")\n'
    '    message(STATUS "alpha: submodule present")\n'
    "else()\n"
    '    message(STATUS "alpha: submodule absent")\n'
    "endif()\n"
)


@pytest.mark.parametrize("minimum", ["3.10", "3.24", "3.30"])
@pytest.mark.parametrize("caller", ["unset", "NEW"])
def test_a_fetched_dependency_gets_no_submodules_whatever_the_policy(
    project, with_submodule, minimum, caller,
):
    # FetchContent_Declare treats GIT_SUBMODULES "" as NEW whatever CMP0097 is
    # where the helper was defined or called (cmake-policies(7), CMP0097).
    # Policy version 3.10 leaves CMP0097 (3.16) unset, which selects its OLD
    # behaviour without the deprecation warning that SET OLD draws.
    outer, revision = with_submodule("alpha", {"CMakeLists.txt": PROBE})
    policy = (
        "cmake_policy(VERSION 3.10)\n"
        if caller == "unset"
        else "cmake_policy(SET CMP0097 NEW)\n"
    )
    output = flat(
        configure(
            project,
            policy
            + f"house_cxx_dependency(alpha REPOSITORY {outer.as_uri()} "
            f"REVISION {revision})\nhouse_cxx_make_available(alpha)\n",
            languages="NONE",
            minimum=minimum,
        ),
    )
    assert "alpha: submodule absent" in output
    assert not (project.build / "_deps/alpha-src/sub/marker.txt").exists()


def test_the_submodule_fixture_really_has_a_submodule(project, with_submodule):
    # A control: populating by hand with submodules finds the marker, so the
    # absence above is the helper's doing.
    outer, revision = with_submodule("alpha", {"CMakeLists.txt": PROBE})
    configure(
        project,
        "include(FetchContent)\n"
        f'FetchContent_Declare(alpha GIT_REPOSITORY "{outer.as_uri()}" '
        f'GIT_TAG "{revision}")\n'
        "FetchContent_MakeAvailable(alpha)\n",
        languages="NONE",
    )
    assert (project.build / "_deps/alpha-src/sub/marker.txt").exists()


def test_a_source_directory_override_is_reported_and_made_available(
    project, places,
):
    clean, _ = places("clean")
    (clean / "CMakeLists.txt").write_text(
        'message(STATUS "alpha configured")\n', encoding="utf-8",
    )
    commit(clean)
    clean_revision = git(clean, "rev-parse", "HEAD").strip()
    output = flat(
        configure(
            project,
            "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
            f"REVISION {PIN})\nhouse_cxx_make_available(alpha)\n",
            f"-DFETCHCONTENT_SOURCE_DIR_ALPHA={clean}",
        ),
    )
    assert (
        f"house: alpha override {clean} at {clean_revision}; synthetic pins {PIN}"
        in output
    )
    assert "alpha configured" in output
    (clean / "CMakeLists.txt").write_text("# edited\n", encoding="utf-8")
    shutil.rmtree(project.build)
    output = flat(
        configure(
            project,
            "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
            f"REVISION {PIN})",
            f"-DFETCHCONTENT_SOURCE_DIR_ALPHA={clean}",
        ),
    )
    assert f"at {clean_revision} with uncommitted changes" in output
    plain = project.root.parent / "plain"
    plain.mkdir()
    shutil.rmtree(project.build)
    output = flat(
        configure(
            project,
            "house_cxx_dependency(alpha REPOSITORY https://example.invalid/a.git "
            f"REVISION {PIN})",
            f"-DFETCHCONTENT_SOURCE_DIR_ALPHA={plain}",
        ),
    )
    assert f"house: alpha override {plain} at an unversioned directory" in output


def test_installing_a_library_installs_the_dependencies_it_names(project):
    output = flat(
        configure(
            project,
            """
house_cxx_declare_install_option(ALPHA)
house_cxx_propagate_install(ALPHA BETA GAMMA)
message(STATUS "beta=${BETA_ENABLE_INSTALL} gamma=${GAMMA_ENABLE_INSTALL}")
""",
            "-DBETA_ENABLE_INSTALL=OFF",
        ),
    )
    assert "beta=ON gamma=ON" in output
    shutil.rmtree(project.build)
    output = flat(
        configure(
            project,
            """
house_cxx_declare_install_option(ALPHA)
house_cxx_propagate_install(ALPHA BETA)
message(STATUS "beta=${BETA_ENABLE_INSTALL}")
""",
            "-DALPHA_ENABLE_INSTALL=OFF",
            "-DBETA_ENABLE_INSTALL=OFF",
        ),
    )
    assert "beta=OFF" in output


def test_propagating_install_needs_dependency_prefixes(project):
    configure(
        project,
        "house_cxx_propagate_install(ALPHA)", expected="no dependency prefixes",
    )


def test_propagating_install_leaks_no_variables(project):
    output = flat(
        configure(
            project,
            """
house_cxx_declare_install_option(ALPHA)
house_cxx_propagate_install(ALPHA BETA)
get_cmake_property(names VARIABLES)
list(FILTER names INCLUDE REGEX "^HOUSE_CXX_PI_")
message(STATUS "leaked=[${names}]")
""",
        ),
    )
    assert "leaked=[]" in output


def test_making_nothing_available_is_refused(project):
    configure(
        project,
        "house_cxx_make_available()",
        expected="house_cxx_make_available: no dependency names given",
    )


def test_house_context_is_not_an_entry_point(project):
    # The helpers call definitions made in house.cmake, so the file refuses to
    # load alone and names the entry point.
    configure(
        project,
        "",
        module=CXX / "cmake/house_context.cmake",
        expected="house_context.cmake is part of house.cmake: include "
        "house.cmake from the same directory instead",
    )


@pytest.mark.parametrize(
    "revision",
    ["a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 63, "main", "a" * 40 + ";x"],
)
def test_a_malformed_context_revision_is_refused(project, houses, revision):
    first, _ = houses("first")
    configure(
        project,
        context(first, revision, "0.4.1"),
        module=module(first),
        expected="house_cxx_context: REVISION must be a full lowercase commit "
        f"object ID, got '{revision}'",
    )


def test_a_64_digit_context_revision_is_accepted_and_is_not_the_roots(
    project, houses,
):
    first, first_commit = houses("first")
    sha256 = "c" * 64
    output = flat(
        configure(
            project, context(first, sha256, "0.4.1") + SHOW, module=module(first),
        ),
    )
    # The caller's pin is only compared in messages; the property is the root's.
    assert f"revision=[{first_commit}]" in output
    assert f"synthetic pins {sha256}" in output


def bootstrap_text(source, revision, version):
    return BOOTSTRAP_TEXT.format(
        platform="infra",
        repository=source.as_posix(),
        revision=revision,
        version=version,
    )


def top_level(project, source, revision, version, body):
    """Write a project that includes the bootstrap before project()."""
    project.write(
        "cmake/house_bootstrap.cmake",
        bootstrap_text(source, revision, version),
    )
    project.write(
        "CMakeLists.txt",
        "cmake_minimum_required(VERSION 3.24)\n"
        "include(cmake/house_bootstrap.cmake)\n"
        "project(synthetic LANGUAGES NONE)\n" + body,
    )


def run(project, expected=None):
    return flat(
        project.command(
            "cmake", "-S", str(project.root), "-B", str(project.build),
            "-G", "Ninja", expected=expected,
        ),
    )


def nested(project, parent, child_version, child_pin_root):
    """Write a parent that selects `parent` and a child that bootstraps."""
    project.write(
        "child/cmake/house_bootstrap.cmake",
        bootstrap_text(child_pin_root, PIN, child_version),
    )
    project.write(
        "child/CMakeLists.txt",
        "include(cmake/house_bootstrap.cmake)\nproject(child LANGUAGES NONE)\n" + SHOW,
    )
    project.write(
        "CMakeLists.txt",
        "cmake_minimum_required(VERSION 3.24)\n"
        f"include({json.dumps(module(parent).as_posix())})\n"
        + context(parent.as_posix(), PIN, "0.4.3")
        + "project(parent LANGUAGES NONE)\nadd_subdirectory(child)\n",
    )


def pyproject(version, section="project"):
    return (
        '[build-system]\nrequires = ["x"]\n\n'
        f'[{section}]\nname = "house"\nversion = "{version}"\n'
    )


def test_the_bootstrap_uses_the_checkouts_infra_before_fetching(project, tmp_path):
    house_copy(project.root / "infra")
    project.write("infra/pyproject.toml", pyproject("0.4.1"))
    top_level(project, tmp_path / "absent", PIN, "0.4.1", SHOW)
    output = run(project)
    assert f"selected root={project.root}/cmake/../infra " in output
    assert "version=0.4.1" in output


def test_the_parent_context_wins_over_the_bootstrap(project, tmp_path):
    parent = house_copy(tmp_path / "parent-house")
    house_copy(project.root / "child/infra")
    nested(project, parent, "0.4.2", tmp_path / "absent")
    output = run(project)
    assert f"selected root={parent} " in output
    assert "version=0.4.3" in output


def test_a_bootstrap_pin_newer_than_the_parent_fails(project, tmp_path):
    parent = house_copy(tmp_path / "parent-house")
    nested(project, parent, "0.4.4", tmp_path / "absent")
    run(project, expected="needs version 0.4.4")


def test_the_bootstrap_fetches_the_pinned_house_and_no_submodules(
    project, with_submodule,
):
    source, _ = with_submodule(
        "house-source",
        {
            "pyproject.toml": pyproject("0.4.1"),
            "cxx/cmake/house.cmake": (CXX / "cmake/house.cmake").read_text(
                encoding="utf-8",
            ),
            "cxx/cmake/house_context.cmake": (
                CXX / "cmake/house_context.cmake"
            ).read_text(encoding="utf-8"),
            "cxx/cmake/house_warnings.cmake": (
                CXX / "cmake/house_warnings.cmake"
            ).read_text(encoding="utf-8"),
        },
    )
    pinned = git(source, "rev-parse", "HEAD").strip()
    (source / "later.txt").write_text("after the pin\n", encoding="utf-8")
    head = commit(source)
    assert head != pinned
    top_level(
        project,
        source,
        pinned,
        "0.4.1",
        SHOW
        + 'foreach(name sub/marker.txt later.txt)\n'
        '    if(EXISTS "${root}/${name}")\n'
        '        message(STATUS "present ${name}")\n'
        "    else()\n"
        '        message(STATUS "absent ${name}")\n'
        "    endif()\n"
        "endforeach()\n",
    )
    output = run(project)
    root = f"{project.build}/_deps/house_bootstrap_platform-src"
    assert f"selected root={root} revision=[{pinned}]" in output
    assert "version=0.4.1" in output
    assert "absent sub/marker.txt" in output
    assert "absent later.txt" in output


def test_a_later_house_copy_loaded_beside_the_selected_one_fails(project, houses):
    selected, selected_commit = houses("selected")
    later, later_commit = houses("later")
    configure(
        project,
        context(selected, selected_commit, "0.4.1")
        + f"include({json.dumps(module(later).as_posix())})\n"
        + context(later, later_commit, "0.4.1"),
        module=module(selected),
        expected=(
            f"the selected root {selected} holds {selected}/cxx/cmake, but this "
            f"build loaded House from {later}/cxx/cmake"
        ),
    )


def test_the_bootstrap_accepts_a_chosen_root_at_the_pinned_version(project, tmp_path):
    house_copy(project.root / "infra")
    project.write("infra/pyproject.toml", pyproject("0.4.1"))
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (pyproject("0.4.2"), "is House version 0.4.2, but the pin " + PIN
            + " is version 0.4.1 (HOUSE_CXX_PIN_VERSION)"),
        (pyproject("0.4.1", section="tool.other"), "no readable [project] version"),
        ('[project]\nname = "house"\n', "no readable [project] version"),
        ("[project]\nversion = 0.4.1\n", "no readable [project] version"),
        ("not toml ;[", "no readable [project] version"),
        (pyproject("v0.4.1"), "is House version v0.4.1, but the pin"),
        (None, "no readable [project] version"),
    ],
)
def test_the_bootstrap_refuses_a_chosen_root_that_is_not_the_pinned_version(
    project, tmp_path, content, expected,
):
    house_copy(project.root / "infra")
    if content is not None:
        project.write("infra/pyproject.toml", content)
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    output = run(project, expected=expected)
    assert str(project.root) in output
    assert PIN in output


def test_a_fetched_root_at_another_version_is_refused(project, with_submodule):
    source, _ = with_submodule(
        "house-source",
        {
            "pyproject.toml": pyproject("0.4.9"),
            "cxx/cmake/house.cmake": (CXX / "cmake/house.cmake").read_text(
                encoding="utf-8",
            ),
            "cxx/cmake/house_context.cmake": (
                CXX / "cmake/house_context.cmake"
            ).read_text(encoding="utf-8"),
            "cxx/cmake/house_warnings.cmake": (
                CXX / "cmake/house_warnings.cmake"
            ).read_text(encoding="utf-8"),
        },
    )
    top_level(
        project, source, git(source, "rev-parse", "HEAD").strip(), "0.4.1", "",
    )
    run(project, expected="is House version 0.4.9, but the pin")


def test_the_version_check_leaves_a_parents_context_alone(project, tmp_path):
    parent = house_copy(tmp_path / "parent-house")
    house_copy(project.root / "child/infra")
    project.write("child/infra/pyproject.toml", pyproject("9.9.9"))
    nested(project, parent, "0.4.2", tmp_path / "absent")
    output = run(project)
    assert f"selected root={parent} " in output


def test_the_fetch_cannot_collide_with_a_parent_dependency_named_house(
    project, with_submodule, tmp_path,
):
    source, _ = with_submodule(
        "house-source",
        {
            "pyproject.toml": pyproject("0.4.1"),
            "cxx/cmake/house.cmake": (CXX / "cmake/house.cmake").read_text(
                encoding="utf-8",
            ),
            "cxx/cmake/house_context.cmake": (
                CXX / "cmake/house_context.cmake"
            ).read_text(encoding="utf-8"),
            "cxx/cmake/house_warnings.cmake": (
                CXX / "cmake/house_warnings.cmake"
            ).read_text(encoding="utf-8"),
        },
    )
    other = house_copy(tmp_path / "unrelated")
    (other / "CMakeLists.txt").write_text(
        'message(STATUS "unrelated house configured")\n', encoding="utf-8",
    )
    top_level(
        project,
        source,
        git(source, "rev-parse", "HEAD").strip(),
        "0.4.1",
        "",
    )
    text = (project.root / "CMakeLists.txt").read_text(encoding="utf-8")
    project.write(
        "CMakeLists.txt",
        text.replace(
            "include(cmake/house_bootstrap.cmake)\n",
            "include(FetchContent)\n"
            f"FetchContent_Declare(house SOURCE_DIR {other.as_posix()})\n"
            "include(cmake/house_bootstrap.cmake)\n",
        )
        + "get_property(registered GLOBAL PROPERTY HOUSE_CXX_DECLARED_house)\n"
        'message(STATUS "registered=[${registered}]")\n'
        "FetchContent_MakeAvailable(house)\n",
    )
    output = run(project)
    assert "unrelated house configured" in output
    assert "registered=[]" in output
    assert (
        project.build / "_deps/house_bootstrap_platform-src/pyproject.toml"
    ).exists()


def test_the_bootstrap_leaves_no_variables_behind(project, tmp_path):
    house_copy(project.root / "infra")
    project.write("infra/pyproject.toml", pyproject("0.4.1"))
    top_level(
        project,
        tmp_path / "absent",
        PIN,
        "0.4.1",
        "get_cmake_property(names VARIABLES)\n"
        'list(FILTER names INCLUDE REGEX "^(HOUSE_CXX_PIN_|_house_cxx_)")\n'
        'message(STATUS "left=[${names}]")\n',
    )
    assert "left=[]" in run(project)


# A doubled CR is not a CRLF pair: file(READ) leaves one CR in the line.
@pytest.mark.parametrize("newline", ["\r\n", "\r\r\n", "\n"])
def test_the_bootstrap_reads_a_pyproject_with_either_line_ending(
    project, tmp_path, newline,
):
    house_copy(project.root / "infra")
    text = pyproject("0.4.1").replace("\n", newline)
    (project.root / "infra/pyproject.toml").write_bytes(text.encode())
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project)


def test_a_semicolon_elsewhere_in_pyproject_does_not_hide_the_version(
    project, tmp_path,
):
    house_copy(project.root / "infra")
    project.write(
        "infra/pyproject.toml",
        '[project]\nname = "house"\ndescription = "a; b ] c [ d"\n'
        'version = "0.4.1"\n',
    )
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project)


def test_a_comment_after_the_project_header_is_accepted(project, tmp_path):
    house_copy(project.root / "infra")
    project.write("infra/pyproject.toml", '[project] # metadata\nversion = "0.4.1"\n')
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project)


def test_a_semicolon_in_another_section_cannot_forge_the_project_header(
    project, tmp_path,
):
    house_copy(project.root / "infra")
    project.write(
        "infra/pyproject.toml",
        '[tool.other]\nnote = "a;[project]"\nversion = "0.4.1"\n',
    )
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project, expected="no readable [project] version")


@pytest.mark.parametrize(
    "content",
    [
        "[project]\nversion = '0.4.1'\n",
        '[project]\nversion = "0.4.1" # pinned\n',
        '[project]\n  version = "0.4.1"\n',
        '[ project ]\nversion = "0.4.1"\n',
        '[project]\ndynamic = ["version"]\n',
    ],
)
def test_other_valid_toml_forms_of_the_version_fail_closed(
    project, tmp_path, content,
):
    house_copy(project.root / "infra")
    project.write("infra/pyproject.toml", content)
    top_level(project, tmp_path / "absent", PIN, "0.4.1", "")
    run(project, expected="no readable [project] version")
