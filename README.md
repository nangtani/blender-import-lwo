[![Tests](https://github.com/nangtani/blender-import-lwo/actions/workflows/test_io_scene_lwo.yml/badge.svg)](https://github.com/nangtani/blender-import-lwo/actions/workflows/test_io_scene_lwo.yml)
[![codecov](https://codecov.io/gh/nangtani/blender-import-lwo/branch/master/graph/badge.svg)](https://codecov.io/gh/nangtani/blender-import-lwo)
# Download ADDON here:
What you see here is a project wrapped around an addon to enable testing, the addon itself is the subdirectory, `io_scene_lwo`.  If you just want the addon it is maintained in the release area:
[releases](https://github.com/nangtani/blender-import-lwo/releases)

# Blender LWO Importer

This is a [lightwave](https://www.lightwave3d.com/) importer addon for [Blender](https://www.blender.org/). 

It reads a lightwave object file, LWO, and converts it into a mesh with materials inside blender.

This design was forked from the blender-addons repo before it was removed from that [repo](https://github.com/nangtani/blender-addons/commit/31608d8ee37bd753573a10482a2514787b80f923).

* Support LWO, LWO2 and LWO3 format
* Support for cycles
* GUI navigation for missing images directory
* NGON support for keyhole NGONs
* Principled BSDF support
* LWO parsing is wholly in its own module, [lwo_strut](https://github.com/nangtani/lwo_strut), no blender elements, it can be used in other non blender projects.
* Regressable tests with checked in LWO examples

## blender-addon-tester 

Tests exist for this addon. Tests are written in `pytest` and are enabled using the [`blender-addon-tester`](https://pypi.org/project/blender-addon-tester).  

This allows testing to be completed on multiple versions of blender, including the nightly builds.  This flags any changes to the Blender Addon API that breaks the addon closer to when it happens.

Blender 4.2 is the oldest supported version. Tests run on Blender 4.2, 4.5, 5.2 and 5.3.

To run tests locally:

    `pip install "blender-addon-tester>=0.12.2"`
    `python scripts\test_addon.py io_scene_lwo 4.5`

## Code checks

The code is formatted with `black`, and checked with `pyflakes`, `ruff` and `mypy`. GitHub runs all four on every push. To run them locally:

    `pip install -r requirements-lint.txt`
    `make lint`

`make format` sorts the imports and formats the code. The settings are in `pyproject.toml`.

## Not supported (yet)

* Lightwave Scene files, LWS

## LWO parser

`io_scene_lwo/lwo_strut` is an unmodified copy of [lwo_strut](https://github.com/nangtani/lwo_strut), the commit it was copied from is in the file `COMMIT`. Make changes to the parser in that repo, then copy it from a clone with:

    `make lwo_strut LWO_STRUT=../lwo_strut`

## Questions or Issues

Please raise any issues or requests via the [github issues page](https://github.com/nangtani/blender-import-lwo/issues).

## LWO Specification

You can find the LWO2 format specification found [here](../../wiki/LWO2-file-format-(2001)).

# Old Addon

The original addon can be found in the official addon repos [here](https://github.com/nangtani/blender-addons-contrib/blob/b1a19799d2ec0dc320b8064d281ee81a1f018b9a/io_import_scene_lwo.py).
