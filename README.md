[![Tests](https://github.com/nangtani/blender-import-lwo/actions/workflows/test_io_scene_lwo.yml/badge.svg)](https://github.com/nangtani/blender-import-lwo/actions/workflows/test_io_scene_lwo.yml)
[![codecov](https://codecov.io/gh/nangtani/blender-import-lwo/branch/master/graph/badge.svg)](https://codecov.io/gh/nangtani/blender-import-lwo)

# Blender LWO Importer

This is a [LightWave](https://www.lightwave3d.com/) importer addon for [Blender](https://www.blender.org/).

It reads a LightWave object file, LWO, and converts it into a mesh with materials inside Blender. It also imports [scenes](#scenes), LWS, and [exports](#export) objects to LWO and scenes to LWS. All three versions of the object format can be imported:

| Format | LightWave version |
| --- | --- |
| LWOB | before 6 |
| LWO2 | 6 and later |
| LWO3 | 2018 and later |

## Install

Blender 4.2 or later is needed. For an older Blender use [release 1.4.8](https://github.com/nangtani/blender-import-lwo/releases/tag/v1.4.8) or earlier.

1. Download `io_scene_lwo.zip` from the [releases](https://github.com/nangtani/blender-import-lwo/releases) page. Don't unzip it.
2. In Blender open Edit > Preferences > Add-ons, and choose Install from Disk in the menu at the top right.

The rest of this repo is a project wrapped around the addon to enable testing, the addon itself is the subdirectory `io_scene_lwo`.

## Use

Choose File > Import > LightWave Object (.lwo), or drag files into the 3D View. To import a whole folder, press A in the file browser to select all of its files. A file that can't be read is left out, with a warning.

These options are available:

* **Content Folder:** a folder to look for the images in, with all of the folders inside it. This is usually LightWave's content folder
* **Apply SubD Modifier:** adds a Subdivision Surface modifier to layers with subpatches
* **Load Hidden Layers:** also imports the layers that are hidden in the file. In files of LightWave 5 these are the background layers
* **Create Armature:** makes an armature from skelegons
* **Use Existing Materials:** uses a material that is already in the scene, if it has the same name as the surface
* **Triangulate NGons:** splits polygons with more than 4 points into triangles
* **Projections to UV Maps:** makes UV maps for the images that are projected on the object, see [below](#images)

LWO files store the path that each image had on the computer the file was saved on. The addon uses the image at that path if there is one. Otherwise it looks for an image with the same name in the folder of the object, and the folders below it. After that it looks in the Content Folder. If that isn't set, it uses up to four folders above the object, and the whole project if the object is in a folder with a name like "Objects".

If some images aren't found, the import goes on without them and shows a warning. Their surfaces have the plain color from LightWave. The easiest way to fix this is to import the file again with the Content Folder set. The nodes of a missing image are also in the material, without a connection to the Principled BSDF. So you can use File > External Data > Find Missing Files, which is part of Blender, and connect the last node yourself.

## What is imported

* Layers, with their names, pivots and parents
* Polygons, including NGons. Blender can't have holes in a polygon, so the ones with holes are cut into a few polygons
* UV maps, vertex colors, weight maps, morphs, edge weights and vertex normals
* Polygons that are in a file twice at the same place, for example to have a back, are imported once if nothing about them is different. Cycles would render them black
* Subpatches and skelegons
* Materials, as a Principled BSDF with the color of the surface, and the images that are used for it. LWO3 files also have roughness, metallic, specular and luminosity

### Images

Images on the color of a surface are connected to Base Color. They are placed with their UV map, or with the planar, cylindrical, spherical or cubic projection that is set in LightWave. If there is more than one image they are mixed, with the opacity of each one.

Images on other channels of the older materials are used as well. The Principled BSDF works in another way than LightWave, so these are close, not the same:

* Bump: a Bump node. LightWave's height isn't known, change Distance in the Bump node if it is too strong or too weak
* Specular: Specular IOR Level
* Glossiness: Roughness, for a highlight of about the same size
* Luminosity: Emission Strength, with the color of the surface
* Diffuse: the color is multiplied by it
* Transparency: Alpha, without refraction

A surface without an image for one of these has the plain value from LightWave. An image with the opacity type Alpha cuts out the image just below it, and the alpha image of a LightWave 5 texture cuts out that texture.

Some things can look different from LightWave:

* Cubic projections can be turned on the top and bottom of an object
* Projections use the pivot of a layer as their origin
* The seam of cylindrical and spherical projections can be at another side

Other programs can't use the projections, so turn on Projections to UV Maps if you want to export the object. The UV maps are called Projection 1, Projection 2 and so on. For planar and cubic projections they give the same result. Images around a cylinder or sphere can be distorted on large polygons, and on those at the ends. An image stays projected, with a warning in the console, if the mesh would get more than 8 UV maps, or if it has to be repeated around the object but not along it. Procedural textures don't get a UV map. Don't combine this with Use Existing Materials, as the meshes that are imported later don't get the UV maps.

Images that wrap around a cylinder or sphere more than once use a node group, LightWave Cylinder or LightWave Sphere, that has the number of times.

IFF images of the Amiga (ILBM) can be used too. Blender can't open those, so they are stored in the .blend file.

Front projections, and images that are missing or that Blender can't open, are added to the material but not connected.

### Gradients

Gradient layers on the channels of the older materials are used if their input is one of these:

* Previous Layer: how bright the layers below are
* Incidence Angle: the angle to the camera, such as for a reflection that is stronger at the edges
* Slope: how steep the surface is. LightWave's values between level and upright aren't documented, so those are approximate
* Distance to Camera
* Weight Map: the vertex group with that name. Blender has no weights below 0, they are 0

The others need something that a material doesn't have: Bump, Light Incidence and the distance to an object. The import prints which ones it left out. Keys that are reached with a spline start and end slowly, it isn't exactly the same curve.

### LWO3

LWO3 files import in the same way as the older formats. The difference is in the surfaces, which LightWave 2018 and later store as a network of nodes:

* The color is taken from the material node that is connected to the surface
* Color images that are connected to a Standard, Principled BSDF or Dielectric material are used, as above
* The roughness, metallic, specular and luminosity of a Principled BSDF are used, and the images that are connected to them. A Principled BSDF that is transparent is glass if it has a refraction index above 1
* A Dielectric is glass, with its color, roughness and refraction index. The color that light gets on its way through it, the transmittance, isn't used
* A normal map that is connected to the material, or to the surface, is used with its strength
* A Standard material has the values and images of the older materials, they are used in the same way
* For any other type of material only the color and the normal map are used

LWO2 files can have nodes as well. A Dielectric material is used as above. Images that are connected to the color, normal, bump, specular, glossiness, luminosity, transparency or diffuse value of the surface are used, also with an Invert node in between, and so are the images and plain colors in a Color Layer node. An image that gets its colors from a Gradient node, and is mixed with a color by a Mixer node, is used as well. The color is multiplied by an image or a Turbulence node on the diffuse value. Blender makes another noise pattern than LightWave, only the size and the colors are the same.

## Scenes

Choose File > Import > LightWave Scene (.lws), or drag a file into the 3D View. The scene is imported into a new collection:

* Objects, from their LWO files. Objects that are used more than once share their mesh
* Nulls, parents, pivots and targets
* Cameras, with their zoom
* Lights, with their color, and the cone of spot lights
* Bones, as an armature for each object that has them. They move the mesh with the weights that LightWave has, from weight maps or the distance to the bones
* The background: a color, a gradient, or images around the scene. The ambient light is separate from it, as in LightWave
* Fog
* The animation of all of these: position, rotation, scale, zoom, and the color, brightness and cone of lights. An object is hidden while it is fully dissolved

These options are available, the others are the same as for objects:

* **Content Folder:** the folder to look for the objects and images in, with all of the folders inside it
* **Animation:** imports the animation. Without it the scene is as it was at the frame that it was saved on
* **Scene Settings:** uses the resolution, frame rate, frames, camera, background, ambient light and color spaces of the file for the Blender scene

LightWave stores the paths of the objects from its content folder, or from the computer that the scene was saved on. The addon looks for those paths in the folder of the scene and up to four folders above it. After that it looks for files with the same name in the folder of the project, that is the one that has the `Scenes` folder. Set the Content Folder if the files are somewhere else. An object that isn't found is replaced by an empty, and there is a warning with the names.

The animation has the same keys as in LightWave, with handles that give the same curve. Curves that repeat have a Cycles modifier. The rotation of a camera or light that has a bank is an exception, that has a key in each frame. Blender's Track To constraint is used for targets.

Expressions become drivers. If they use a slider (a master channel), there is an empty called Sliders with a custom property for each of them. Move these to move the parts that depend on them, for example to turn the nacelles of a ship. If an expression uses something that isn't imported, such as a surface, the keys are used and there is a warning.

Items that follow another one with the Follower plugin have drivers as well, so they still follow it if you move that one. If the follower has a delay, or its leader is moved by IK, it has a key in each frame. The random part of the delay is left out, and so are followers with a path delay.

The morphs of an object are shape keys, with the values that MorphMixer has for them in the scene. If an object morphs into another one, the shape of that one is a shape key as well. Only the points are morphed, not the surfaces.

Values that are run by another item with the Cycler plugin, for example to open the landing gear of a ship with a null, have drivers too.

Items that get to a goal with inverse kinematics (IK) have a key in each frame, and there is no IK in Blender to change that with. LightWave's own method isn't known, so the angles can be different if there is more than one way to reach the goal.

In Cycles the lights get weaker with the distance as they do in LightWave, with nodes in the light. EEVEE doesn't use those, there the brightness only matches at one distance: the middle of the scene, or closer if the light doesn't get that far. In scenes of LightWave 2019 and later a light with falloff always gets weaker with the square of the distance.

LightWave 11 and older don't convert the colors of images and renders, and newer scenes are often set to do the same. For those the images are set to Non-Color and the view transform to Raw, so a render has the colors of LightWave. Turn off Scene Settings to keep the ones of Blender. Only the materials and the background of the scene change, not what was there before.

The background doesn't light the scene, unless it uses radiosity. In Cycles the background shows in reflections, as it does in LightWave. EEVEE can't separate those from the ambient light, so it reflects the ambient light. How LightWave blends the colors of a gradient isn't known exactly, so that is approximate.

Objects that are mostly single points, like the stars of a star field, get a modifier called Stars. It keeps them as many pixels wide as they are in LightWave, for the camera of the scene. Change its Size to make them larger or smaller. Partly dissolved stars need Blender 4.5 or later in Cycles.

Objects that are partly dissolved have a custom property called Dissolve, that their materials use. Change it to fade an object in or out.

Fog is part of the materials of the objects, as Blender's own fog can't fade into a background like LightWave's does. It is only on what the camera sees directly, not in reflections. The nonlinear types of fog are linear, with a warning.

## Export

Select the objects, and choose File > Export > LightWave Object (.lwo). This makes one LWO2 file, for LightWave 6 and later. The export of objects and scenes is experimental: LightWave itself hasn't been used to test it yet, only this importer. Please report anything that looks wrong there.

These options are available:

* **Selected Only:** without it all visible objects are exported
* **Apply Modifiers:** exports the objects as they look with their modifiers
* **Subdivide in LightWave:** exports an object as Catmull-Clark polygons if its last modifier is a Subdivision Surface, instead of applying that. The edge creases become edge weights. Older versions of LightWave don't have these polygons, turn this off for those

What is exported:

* Each object as a layer, with its name and parent. Its origin becomes the pivot, the rotation and scale are applied to the points. Text, curves and metaballs become polygons
* Polygons, including NGons, and edges without a polygon. Polygons with more than 1023 points are cut into triangles, as the format can't have those
* UV maps, color attributes, vertex groups and shape keys
* Smoothing. LightWave has one angle for each surface, so this is the angle that fits the sharp and smooth edges best
* Materials, from the Principled BSDF: the color, specular, roughness as glossiness, emission as luminosity, and alpha and transmission as transparency. A metal gets a reflection in its own color instead of a diffuse part, which the import turns back into metallic
* Images with a UV map that are connected to one of these, or to a Bump or Normal Map node. The file has the path of the image, not the image itself

There is a warning for what is left out, such as coat, the alpha of an image, procedural textures, projected images and custom normals. The whole list is in the console. Projected images that were imported from LightWave can be exported if you import the object with Projections to UV Maps.

### Scenes

Choose File > Export > LightWave Scene (.lws). This exports everything that is visible, with its animation. The objects are in a second file next to the scene, with the same name and `_objects.lwo`. Keep the two files together, and set the content directory of LightWave to their folder. An older export with the same name is replaced, both files of it. The options are the same as for objects, and there is one more:

* **Animation:** exports how everything changes from the start to the end frame of the scene. Without it the scene is as it is at the current frame

What is exported:

* Objects with their place, rotation, size and parent. Copies that share a mesh share a layer as well. Empties and armatures become nulls
* Lights, with their color, strength, cone and the size of an area light. LightWave has no soft shadows for the other lights
* Cameras, with the same view, and the resolution, frame rate and frames of the scene
* Movement, whatever causes it: keys, constraints, drivers or parents. It is written as straight lines between keys, with only the frames that are needed for that. So the curves of Blender aren't in the file
* Changes of the strength, color and cone of lights, the size of area lights, the zoom of cameras, the values of shape keys, and whether objects are hidden
* A background with one color, as the backdrop and the ambient light. Images in the background are left out
* Images are set to sRGB in the scene, unless the View Transform is Raw. LightWave uses that for every image, so set normal, roughness and metallic images to Linear in its Image Editor

## Not supported (yet)

* Export of armatures, materials that change, switching between cameras, and LWO3 files. An object that is deformed by an armature has the shape of the current frame
* Movement by plugins other than Follower, joint compensation and muscle flexing of bones, SkyTracer and procedural textures in the background, and surfaces or displacement that are set in the scene
* The translucency, refraction and other values of the older materials, with or without an image. The parser reads these, but they aren't used in the Blender material
* Reflections of only the background: in Blender the other objects are reflected too, unless the surface has a reflection image
* Procedural textures other than Fractal Noise, Turbulence, Crumple, Crust, Wood, Grid and Value, and [some gradients](#gradients). The import prints which ones it left out. The noises have their size and colors from LightWave, but the pattern itself is that of Blender

## LWO parser

LWO parsing is wholly in its own module, [lwo_strut](https://github.com/nangtani/lwo_strut). It has no Blender elements, so it can be used in other projects.

`io_scene_lwo/lwo_strut` is an unmodified copy of it, the commit it was copied from is in the file `COMMIT`. Make changes to the parser in that repo, then copy it from a clone with:

    make lwo_strut LWO_STRUT=../lwo_strut

## Tests

The tests import the LWO examples that are checked in, and compare the results with saved Blender files. They are written in `pytest`, and run with [`blender-addon-tester`](https://pypi.org/project/blender-addon-tester). This allows testing on multiple versions of Blender, and flags changes to the Blender API that break the addon closer to when they happen.

GitHub runs the tests on Blender 4.2, 4.5, 5.2 and 5.3. To run them locally:

    pip install -r blender_requirements.txt
    python scripts/test_addon.py io_scene_lwo 4.5

## Code checks

The code is formatted with `black`, and checked with `pyflakes`, `ruff` and `mypy`. GitHub runs all four on every push. To run them locally:

    pip install -r requirements-lint.txt
    make lint

`make format` sorts the imports and formats the code. The settings are in `pyproject.toml`.

## Making a release

On an up-to-date `main`:

    make release GIT_TAG=1.6.0

This sets the version, commits it, and pushes the commit and the tag. Then publish a release for the tag on GitHub, with the release notes. GitHub runs the tests, builds `io_scene_lwo.zip`, attaches it to the release, and sends it with the notes to [extensions.blender.org](https://extensions.blender.org). Pre-releases aren't sent. If a step fails, choose "Re-run failed jobs" on the Actions page.

The site takes up to 1024 characters of notes, longer ones are cut and end with a link to the release.

Sending needs a token from your profile on extensions.blender.org, saved in this repo as an Actions secret with the name `BLENDER_EXTENSIONS_TOKEN`.

To build the zip yourself, with Blender's own tool:

    make package BLENDER=/path/to/blender

## Questions or Issues

Please raise any issues or requests via the [github issues page](https://github.com/nangtani/blender-import-lwo/issues).

## LWO Specification

The LWO2 format is described in [docs/lwo2-file-format.md](docs/lwo2-file-format.md), and in the [wiki](../../wiki/LWO2-file-format-(2001)).

## History

The original addon was written by Ken Nign, and came with Blender. This design was forked from the blender-addons repo before it was removed from that [repo](https://github.com/nangtani/blender-addons/commit/31608d8ee37bd753573a10482a2514787b80f923). The original can still be found in the official addon repos [here](https://github.com/nangtani/blender-addons-contrib/blob/b1a19799d2ec0dc320b8064d281ee81a1f018b9a/io_import_scene_lwo.py).

## License

GPL 3 or later, see [LICENSE](LICENSE).
