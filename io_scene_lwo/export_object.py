# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""Write Blender objects to a LightWave object file, LWO2.

Each object becomes a layer, with its origin as the pivot. The writing itself is done
by lwo_strut, this only fills its objects. Those have the axes of Blender.
"""

import math
from contextlib import contextmanager
from typing import Any

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from .export_material import build_surface
from .lwo_strut.lwoBase import _obj_layer, _obj_surf
from .lwo_strut.lwoObject import lwoObject

# The objects that have polygons, or can be turned into those.
TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "META"}

# The format has no room for polygons with more points.
MAX_POINTS = 1023

# The surface of polygons without a material
NO_MATERIAL = "Default"

# Edges that are this flat look the same with and without smoothing.
FLAT = math.radians(0.1)


class Problems:
    """What couldn't be exported, with the names of what it was on."""

    def __init__(self):
        self.found = {}

    def add(self, text, name):
        names = self.found.setdefault(text, [])
        if name not in names:
            names.append(name)


def get_values(items, name, size=1, kind=np.float32):
    """Return an attribute of all items of a mesh, as an array."""
    values = np.empty(len(items) * size, kind)
    items.foreach_get(name, values)
    return values.reshape(-1, size) if size > 1 else values


def find_subdivision(ob):
    """Return the modifier that can be left to LightWave, or None.

    That has to be the last one, except for an Edge Split. The import adds that.
    """
    for modifier in reversed(ob.modifiers):
        if modifier.type == "EDGE_SPLIT" or not modifier.show_viewport:
            continue
        if modifier.type == "SUBSURF" and modifier.subdivision_type == "CATMULL_CLARK":
            return modifier
        break
    return None


@contextmanager
def prepare(context, ob, apply_modifiers, subdivision):
    """Turn off the modifiers that aren't applied, and show all of the shape keys."""
    # Edge Split would cut the mesh, the surface has an angle for that instead.
    off = [
        modifier
        for modifier in ob.modifiers
        if modifier.show_viewport
        and (
            not apply_modifiers
            or modifier == subdivision
            or modifier.type == "EDGE_SPLIT"
        )
    ]
    keys = getattr(ob.data, "shape_keys", None) if ob.type == "MESH" else None
    muted = [key for key in keys.key_blocks if key.mute] if keys else []
    old = ob.show_only_shape_key, ob.active_shape_key_index
    try:
        for modifier in off:
            modifier.show_viewport = False
        if keys:
            for key in muted:
                key.mute = False
            ob.show_only_shape_key = True
            ob.active_shape_key_index = 0
        context.view_layer.update()
        yield keys
    finally:
        for modifier in off:
            modifier.show_viewport = True
        for key in muted:
            key.mute = True
        if keys:
            ob.show_only_shape_key, ob.active_shape_key_index = old
        context.view_layer.update()


def make_mesh(context, ob):
    """Return a new mesh with the object as it is now."""
    depsgraph = context.evaluated_depsgraph_get()
    return bpy.data.meshes.new_from_object(
        ob.evaluated_get(depsgraph), preserve_all_data_layers=True, depsgraph=depsgraph
    )


def cut_large_polygons(me):
    """Cut the polygons that have too many points for the format into triangles."""
    if not len(me.polygons) or max(p.loop_total for p in me.polygons) <= MAX_POINTS:
        return
    bm = bmesh.new()
    bm.from_mesh(me)
    faces = [face for face in bm.faces if len(face.verts) > MAX_POINTS]
    bmesh.ops.triangulate(bm, faces=faces)
    bm.to_mesh(me)
    bm.free()


class Corners:
    """The corners of the polygons, to split their values as LightWave has them."""

    def __init__(self, me):
        self.verts = get_values(me.loops, "vertex_index", kind=np.int32)
        totals = get_values(me.polygons, "loop_total", kind=np.int32)
        self.pols = np.repeat(np.arange(len(totals)), totals)
        self.used, self.first = np.unique(self.verts, return_index=True)

    def split(self, values):
        """Return {point: value}, and {polygon: {point: value}} where that differs."""
        points = np.zeros((int(self.verts.max(initial=-1)) + 1, values.shape[1]))
        points[self.used] = values[self.first]
        other = np.flatnonzero((abs(points[self.verts] - values) > 1e-6).any(axis=1))
        found = map(tuple, values[self.first].tolist())
        point_map = dict(zip(self.used.tolist(), found, strict=True))
        face_map: dict[int, dict] = {}
        for pol, vert, value in zip(
            self.pols[other].tolist(),
            self.verts[other].tolist(),
            values[other].tolist(),
            strict=True,
        ):
            face_map.setdefault(pol, {})[vert] = tuple(value)
        return point_map, face_map


def add_uv_maps(layer, me, corners):
    for uvs in me.uv_layers:
        points, faces = corners.split(get_values(uvs.data, "uv", 2))
        layer.uvmaps_vmap[uvs.name] = {"PointMap": points}
        if faces:
            layer.uvmaps_vmad[uvs.name] = {"FaceMap": faces}


def add_colors(layer, me, corners):
    for colors in me.color_attributes:
        values = get_values(colors.data, "color_srgb", 4)
        if colors.domain == "POINT":
            values = values[corners.verts]
        elif colors.domain != "CORNER":
            continue
        points, faces = corners.split(values)
        maps: dict[str, dict] = {"PointMap": {k: v[:3] for k, v in points.items()}}
        alphas: dict[str, dict] = {"PointMap": {k: v[3] for k, v in points.items()}}
        if faces:
            maps["FaceMap"] = {
                pol: {k: v[:3] for k, v in found.items()}
                for pol, found in faces.items()
            }
            alphas["FaceMap"] = {
                pol: {k: v[3] for k, v in found.items()} for pol, found in faces.items()
            }
        layer.colmaps[colors.name] = maps
        if (values[:, 3] < 1.0).any():
            layer.colalphas[colors.name] = alphas


def add_weights(layer, ob, me):
    names = [group.name for group in ob.vertex_groups]
    if not names:
        return
    for vertex in me.vertices:
        for element in vertex.groups:
            if element.group < len(names):
                weights = layer.wmaps.setdefault(names[element.group], [])
                weights.append([vertex.index, element.weight])


def add_morphs(context, layer, ob, keys, matrix, problems):
    """Add the shape keys, each as a separate shape. prepare() has to be active."""
    base = np.array(layer.pnts, np.float32).reshape(-1, 3)
    for index, key in enumerate(keys.key_blocks):
        if key == keys.reference_key:
            continue
        ob.active_shape_key_index = index
        context.view_layer.update()
        me = make_mesh(context, ob)
        me.transform(matrix)
        points = get_values(me.vertices, "co", 3)
        bpy.data.meshes.remove(me)
        if points.shape != base.shape:
            problems.add("shape keys that a modifier gives other points", ob.name)
            continue
        moved = np.flatnonzero((abs(points - base) > 1e-7).any(axis=1))
        layer.morphs[key.name] = [
            [i, *point]
            for i, point in zip(moved.tolist(), points[moved].tolist(), strict=True)
        ]


def add_creases(layer, me):
    creases = me.edge_creases
    if creases is None:
        return
    values = get_values(creases.data, "value")
    for i in np.flatnonzero(values).tolist():
        a, b = me.edges[i].vertices
        # The polygons on both sides have it, each one in its own direction.
        layer.edge_weights[f"{a} {b}"] = float(values[i])
        layer.edge_weights[f"{b} {a}"] = float(values[i])


class Smoothing:
    """Finds the smoothing angle of a surface, LightWave has no other setting."""

    def __init__(self):
        self.edges = {}  # {surface: [(angles, whether they are sharp)]}
        self.smooth = set()  # The surfaces with polygons that are smooth

    def add(self, ob, me, names):
        """Add the edges of a mesh, names has the surface of each material slot."""
        smooth = get_values(me.polygons, "use_smooth", kind=bool)
        slots = get_values(me.polygons, "material_index", kind=np.int32)
        slots = np.minimum(slots, len(names) - 1)
        for slot in np.unique(slots[smooth]).tolist():
            self.smooth.add(names[slot])

        # The two polygons of each edge
        totals = get_values(me.polygons, "loop_total", kind=np.int32)
        pols = np.repeat(np.arange(len(totals)), totals)
        edges = get_values(me.loops, "edge_index", kind=np.int32)
        order = np.argsort(edges, kind="stable")
        counts = np.bincount(edges, minlength=len(me.edges))
        starts = np.cumsum(counts) - counts
        pairs = np.flatnonzero(counts == 2)
        a, b = pols[order[starts[pairs]]], pols[order[starts[pairs] + 1]]

        normals = get_values(me.polygons, "normal", 3).astype(np.float64)
        angles = np.arccos(np.clip((normals[a] * normals[b]).sum(axis=1), -1.0, 1.0))
        sharp = get_values(me.edges, "use_edge_sharp", kind=bool)[pairs]
        sharp |= ~(smooth[a] & smooth[b])
        for modifier in ob.modifiers:
            if modifier.type == "EDGE_SPLIT" and modifier.use_edge_angle:
                sharp |= angles > modifier.split_angle
        # Between two surfaces the smallest angle counts. If one of those is flat that
        # is enough, it says nothing about the other one.
        used = (angles > FLAT) & (
            (slots[a] == slots[b]) | (smooth[a] & smooth[b]) | ~(smooth[a] | smooth[b])
        )
        for slot in np.unique(np.concatenate((slots[a], slots[b]))).tolist():
            chosen = ((slots[a] == slot) | (slots[b] == slot)) & used
            found = self.edges.setdefault(names[slot], [])
            found.append((angles[chosen], sharp[chosen]))

    def get_angle(self, name, problems):
        """Return the angle in radians that fits the edges of a surface best."""
        if name not in self.smooth:
            return 0.0
        found = self.edges.get(name, [])
        angles = np.concatenate([x for x, _ in found]) if found else np.empty(0)
        sharp = np.concatenate([x for _, x in found]) if found else np.empty(0, bool)
        hard, soft = np.sort(angles[sharp]), np.sort(angles[~sharp])
        if not len(hard):
            return math.pi
        # Everything up to the limit is smooth, find the one with the fewest mistakes.
        limits = np.concatenate(([0.0], np.unique(angles)))
        wrong = np.searchsorted(hard, limits, "right").astype(np.int64)
        wrong += len(soft) - np.searchsorted(soft, limits, "right")
        best = int(np.argmin(wrong))
        if wrong[best]:
            problems.add("some sharp or smooth edges", name)
        if best + 1 == len(limits):
            return math.pi
        return float(limits[best] + limits[best + 1]) / 2


def add_polygons(layer, me, names, lwo, flip, is_subdivided):
    """Add the polygons with their surfaces, and the edges without a polygon."""
    corners = get_values(me.loops, "vertex_index", kind=np.int32).tolist()
    for polygon in me.polygons:
        start = polygon.loop_start
        points = corners[start : start + polygon.loop_total]
        layer.pols.append(points[::-1] if flip else points)
    count = len(layer.pols)
    layer.pol_types = [("SUBD" if is_subdivided else "FACE", 0, count)]

    slots = get_values(me.polygons, "material_index", kind=np.int32).tolist()
    loose = np.ones(len(me.edges), bool)
    loose[get_values(me.loops, "edge_index", kind=np.int32)] = False
    edges = get_values(me.edges, "vertices", 2, np.int32)[loose].tolist()
    if edges:
        layer.pols += edges
        layer.pol_types.append(("FACE", count, len(edges)))
        slots += [0] * len(edges)
    for i, slot in enumerate(slots):
        name = names[min(slot, len(names) - 1)]
        if name not in lwo.tags:
            lwo.tags.append(name)
        layer.surf_tags.setdefault(lwo.tags.index(name), []).append(i)


def get_materials(ob, me):
    """Return the material of each slot, as (name of the surface, material)."""
    slots = [slot.material for slot in ob.material_slots] or list(me.materials)
    materials = [(x.name if x else NO_MATERIAL, x) for x in slots]
    return materials or [(NO_MATERIAL, None)]


def get_shared(ob):
    """Return what is the same for the objects that can use the same layer."""
    if ob.type != "MESH" or ob.data.shape_keys:
        return ob
    if any(x.show_viewport for x in ob.modifiers):
        return ob
    materials = tuple(slot.material for slot in ob.material_slots)
    return ob.data, materials, tuple(group.name for group in ob.vertex_groups)


class Exporter:
    """Write objects to a file.

    A scene has the places of the objects, for that is_placed is False. The layers are
    in their own coordinates then, and copies of an object share one.
    """

    def __init__(self, context, apply_modifiers=True, subpatches=True, is_placed=True):
        self.context = context
        self.is_placed = is_placed
        self.layers = {}  # {object: its layer}
        self.apply_modifiers = apply_modifiers
        self.subpatches = subpatches
        self.problems = Problems()
        self.smoothing = Smoothing()
        self.materials = {}  # {name of the surface: material}
        self.bump_sizes = {}  # {(surface, UV map): size of the image on the object}
        self.uv_maps = {}  # {surface: the UV map that images use by default}
        self.uv_names = {}  # {surface: names of the UV maps on its objects}

    def export(self, objects, path):
        """Write the objects, and return how many there were."""
        new = lwoObject(path)
        used = [ob for ob in objects if ob.type in TYPES]
        for ob in objects:
            if ob.type not in TYPES:
                self.problems.add("objects without polygons", ob.name)
        layers = self.layers
        shared: dict[Any, Any] = {}
        for ob in used:
            key = ob if self.is_placed else get_shared(ob)
            if key in shared:
                layers[ob] = shared[key]
                continue
            layer = self.build_layer(ob, new.lwo)
            if layer is None:
                if self.is_placed:
                    self.problems.add("objects without polygons", ob.name)
                continue
            layer.index = len(new.layers)
            layers[ob] = shared[key] = layer
            new.layers.append(layer)
        for ob, layer in layers.items() if self.is_placed else ():
            parent = ob.parent
            while parent and parent not in layers:
                parent = parent.parent
            if parent:
                layer.parent_index = layers[parent].index
        if not layers:
            return 0

        surf: Any
        for name in new.tags:
            material = self.materials.get(name)
            if material:
                surf = build_surface(material, new.lwo, self)
            else:
                surf = _obj_surf()
                surf.side = 3
            surf.name = name
            surf.angle = self.smoothing.get_angle(name, self.problems)
            new.surfs[name] = surf
        new.write()
        return len(layers)

    def build_layer(self, ob, lwo):
        """Return a layer with an object, or None if there is nothing in it."""
        subdivision = None
        if self.apply_modifiers and self.subpatches:
            subdivision = find_subdivision(ob)
        layer = _obj_layer()
        layer.name = ob.name
        with prepare(self.context, ob, self.apply_modifiers, subdivision) as keys:
            depsgraph = self.context.evaluated_depsgraph_get()
            matrix = Matrix()
            if self.is_placed:
                matrix = ob.evaluated_get(depsgraph).matrix_world.copy()
            layer.pivot = list(matrix.translation)
            # The pivot has no rotation or scale, so those go into the points.
            matrix.translation = (0.0, 0.0, 0.0)
            me = make_mesh(self.context, ob)
            try:
                if not len(me.vertices):
                    return None
                me.transform(matrix)
                flip = matrix.determinant() < 0.0
                self.fill_layer(layer, ob, me, lwo, flip, subdivision is not None)
            finally:
                bpy.data.meshes.remove(me)
            if keys:
                add_morphs(self.context, layer, ob, keys, matrix, self.problems)
        return layer

    def fill_layer(self, layer, ob, me, lwo, flip, is_subdivided):
        cut_large_polygons(me)
        materials = get_materials(ob, me)
        names = [name for name, _ in materials]
        self.materials.update(x for x in materials if x[1])

        layer.pnts = get_values(me.vertices, "co", 3).tolist()
        add_polygons(layer, me, names, lwo, flip, is_subdivided)
        if len(me.polygons):
            corners = Corners(me)
            add_uv_maps(layer, me, corners)
            add_colors(layer, me, corners)
            self.smoothing.add(ob, me, names)
            self.measure_uv_maps(me, names)
        add_weights(layer, ob, me)
        if is_subdivided:
            add_creases(layer, me)
        if getattr(me, "has_custom_normals", False):
            self.problems.add("custom normals", ob.name)

    def measure_uv_maps(self, me, names):
        """Keep how large an image is on the object, the height of bumps needs it."""
        if not len(me.uv_layers):
            return
        # This is the one that is used for rendering.
        default = next((x.name for x in me.uv_layers if x.active_render), None)
        slots = get_values(me.polygons, "material_index", kind=np.int32)
        slots = np.minimum(slots, len(names) - 1)
        areas = get_values(me.polygons, "area")
        totals = get_values(me.polygons, "loop_total", kind=np.int32)
        starts = get_values(me.polygons, "loop_start", kind=np.int32)
        following = np.arange(len(me.loops)) + 1
        following[starts + totals - 1] = starts
        for uvs in me.uv_layers:
            values = get_values(uvs.data, "uv", 2)
            others = values[following]
            cross = values[:, 0] * others[:, 1] - values[:, 1] * others[:, 0]
            uv_areas = abs(np.add.reduceat(cross, starts)) / 2
            for slot in np.unique(slots).tolist():
                chosen = slots == slot
                uv_area = float(uv_areas[chosen].sum())
                if uv_area:
                    size = math.sqrt(float(areas[chosen].sum()) / uv_area)
                    self.bump_sizes.setdefault((names[slot], uvs.name), size)
        for slot in np.unique(slots).tolist():
            self.uv_maps.setdefault(names[slot], default)
            found = self.uv_names.setdefault(names[slot], set())
            found.update(uvs.name for uvs in me.uv_layers)
