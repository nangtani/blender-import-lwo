BLENDER_VERSION ?= 4.5
BLENDER_ADDON ?= io_scene_lwo

default:
	@echo $(BLENDER_VERSION)
	$(MAKE) lint
	python scripts/test_addon.py $(BLENDER_ADDON) $(BLENDER_VERSION)

all:
	python scripts/test_addon.py $(BLENDER_ADDON) 4.2
	python scripts/test_addon.py $(BLENDER_ADDON) 4.5
	python scripts/test_addon.py $(BLENDER_ADDON) 5.2
	python scripts/test_addon.py $(BLENDER_ADDON) 5.3

# Update the copy of the LWO parser, https://github.com/nangtani/lwo_strut, from
# a clone of it. Make changes to the parser there, not in the copy.
LWO_STRUT ?= ../lwo_strut
.PHONY: lwo_strut
lwo_strut:
	test -f $(LWO_STRUT)/lwo_strut/lwoObject.py
	rm -rf $(BLENDER_ADDON)/lwo_strut
	mkdir $(BLENDER_ADDON)/lwo_strut
	cp $(LWO_STRUT)/lwo_strut/*.py $(BLENDER_ADDON)/lwo_strut
	git -C $(LWO_STRUT) describe --always --dirty --abbrev=40 --exclude '*' > $(BLENDER_ADDON)/lwo_strut/COMMIT

# get:
# # 	python3 scripts.old/get_blender.py 3.6.21
# # 	python3 scripts.old/get_blender.py 3.5
# 	python3 scripts.old/get_blender.py 3.3
# # 	python3 scripts.old/get_blender.py 3.2
# # 	python3 scripts.old/get_blender.py 3.0
# # 	python3 scripts.old/get_blender.py 2.82

# These leave out scripts.old, and the copy of lwo_strut, which is checked in its
# own repo. The settings are in pyproject.toml.
.PHONY: lint black pyflakes ruff mypy format
lint: black pyflakes ruff mypy

black:
	black --check --diff .

# pyflakes has no settings, so the files are listed here. It takes the text in
# Blender's properties for type hints, so __init__.py is left to ruff, which has
# the same checks.
pyflakes:
	pyflakes $(BLENDER_ADDON)/[!_]*.py scripts tests

ruff:
	ruff check .

mypy:
	mypy

format:
	ruff check --select I --fix .
	black .

# Build the zip for the GitHub release and https://extensions.blender.org, with
# Blender's own tool. It needs Blender 4.2 or later.
BLENDER ?= blender
.PHONY: package
package:
	$(BLENDER) --command extension build --source-dir $(BLENDER_ADDON) --output-filepath $(BLENDER_ADDON).zip
	$(BLENDER) --command extension validate $(BLENDER_ADDON).zip

GIT_TAG?=1.4.7
GIT_TAGX:=$(shell echo "$(GIT_TAG)" | sed 's/\./, /g')
release:
	echo "Release v${GIT_TAG}"
	git tag v${GIT_TAG} || { echo "make release GIT_TAG=${GIT_TAG}"; git tag ; exit 1; }
	sed -i '/^version/c\
version = "${GIT_TAG}"' io_scene_lwo/blender_manifest.toml
	sed -i '/\"version/c\
    "version": (${GIT_TAGX}),' io_scene_lwo/__init__.py
	sed -i '/^    \"blender\":/c\
    "blender": (4, 2, 0),' io_scene_lwo/__init__.py
	sed -i '/expect_version = (1/c\
    expect_version = (${GIT_TAGX})'  tests/basic/test_version.py
	git add io_scene_lwo/blender_manifest.toml io_scene_lwo/__init__.py tests/basic/test_version.py
	git commit --allow-empty -m "Update to version ${GIT_TAG}"
	git tag -f v${GIT_TAG}
	git push && git push --tags
# 	sed -i '/^version/c\
# version = "${GIT_TAG}"
# ' io_scene_lwo/blender_manifest.toml

xx:	
	sed -i '/^version/c\
version = "${GIT_TAG}"' io_scene_lwo/blender_manifest.toml
	sed -i '/\"version/c\
    "version": (${GIT_TAGX}),' io_scene_lwo/__init__.py
	sed -i '/^    \"blender\":/c\
    "blender": (4, 2, 0),' io_scene_lwo/__init__.py
	sed -i '/expect_version = (1/c\
    expect_version = (${GIT_TAGX})'  tests/basic/test_version.py
# 	sed -i 'expect_version//c\
#     expect_version = (${GIT_TAGX}),' tests/basic/test_version.py
