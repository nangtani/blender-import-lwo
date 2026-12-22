import os
import platform
import sys

try:
    import blender_addon_tester as BAT
    from blender_addon_tester import get_blender
except Exception as e:
    print(e)
    sys.exit(1)


def patch_addon_tester():
    """Work around two faults in blender-addon-tester 0.12.0."""
    # Its wheel lacks the requirements files that it installs into Blender's
    # Python, so pytest is never installed there.
    for name, packages in (
        ("blender_requirements.txt", ["pytest", "coverage", "pytest-cov"]),
        ("requirements.txt", []),
    ):
        path = os.path.join(get_blender.CURRENT_MODULE_DIRECTORY, name)
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write("\n".join(packages) + "\n")

    # It ignores the CPU type, and picks the Windows ARM build where there is one.
    get_suffix = get_blender.getSuffix

    def get_suffix_for_cpu(*args, **kwargs):
        url, nightly = get_suffix(*args, **kwargs)
        if platform.machine().lower() in ("amd64", "x86_64"):
            url = url.replace("-windows-arm64", "-windows-x64")
        return url, nightly

    get_blender.getSuffix = get_suffix_for_cpu


def main():
    if len(sys.argv) > 1:
        addon = sys.argv[1]
    else:
        addon = "io_scene_lwo"
    if len(sys.argv) > 2:
        blender_rev = sys.argv[2]
    else:
        blender_rev = "4.5"

    if os.path.isdir("scripts"):
        os.environ["ADDON_TEST_HELPER"] = os.path.join(os.getcwd(), "scripts")
        # This needs to be removed when bug in run_blender is identified
        # This is needed for linux, doesn't seem to work for windows
        sys.path.append(os.environ["ADDON_TEST_HELPER"])

    extra_cmd = "--ignore=tests/lwo_nasa"
    if "TRAVIS_BRANCH" in os.environ.keys():
        if (
            "master" == os.environ["TRAVIS_BRANCH"]
            or "main" == os.environ["TRAVIS_BRANCH"]
            or "develop" == os.environ["TRAVIS_BRANCH"]
        ):
            # if "master" == os.environ["TRAVIS_BRANCH"]:
            extra_cmd = ""

    config = {"coverage": True, "pytest_args": extra_cmd}
    config = {"coverage": False}
    #     config = {
    #         "coverage": False,
    #         "tests": "tests/basic/test_load_lwo.py",
    #     }
    #     config = {
    #         "coverage": True,
    #         "pytest_args": "--ignore=tests/lwo_nasa",
    #     }
    patch_addon_tester()
    try:
        exit_val = BAT.test_blender_addon(
            addon_path=addon, blender_revision=blender_rev, config=config
        )
    except Exception as e:
        print(e)
        exit_val = 1
    sys.exit(exit_val)


if __name__ == "__main__":
    main()
