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

import math

import bmesh
import bpy
import mathutils
import numpy as np

from .construct_stars import add_attribute, add_modifier, find_stars
from .construct_uv import add_uv_maps
from .gen_material import POSITION, get_existing, is_projected, lwo2cycles, scale_bumps
from .lwo_strut.lwoBase import _obj_surf

# The largest angle between triangles that are joined, for polygons with holes.
MAX_BEND = math.radians(0.1)


def create_mappack(data, map_name, map_type):
    """Match the map data to faces."""
    pack: dict[int, list] = {}

    def color_pointmap(map):
        for fi in range(len(data.pols)):
            if fi not in pack:
                pack[fi] = []
            for pnt in data.pols[fi]:
                if pnt in map:
                    pack[fi].append(map[pnt])
                else:
                    pack[fi].append((1.0, 1.0, 1.0))

    def color_facemap(map):
        for fi in range(len(data.pols)):
            if fi not in pack:
                pack[fi] = []
                for _ in data.pols[fi]:
                    pack[fi].append((1.0, 1.0, 1.0))
            if fi in map:
                for po in range(len(data.pols[fi])):
                    if data.pols[fi][po] in map[fi]:
                        pack[fi].insert(po, map[fi][data.pols[fi][po]])
                        del pack[fi][po + 1]

    if map_type == "COLOR":
        # Look at the first map, is it a point or face map
        if "PointMap" in data.colmaps[map_name]:
            color_pointmap(data.colmaps[map_name]["PointMap"])

        if "FaceMap" in data.colmaps[map_name]:
            color_facemap(data.colmaps[map_name]["FaceMap"])

    return pack


def build_armature(layer_data, bones):
    """Build an armature from the skelegon data in the mesh."""
    print("Building Armature")

    # New Armatures include a default bone, remove it.
    bones.remove(bones[0])

    # Now start adding the bones at the point locations.
    prev_bone = None
    for skb_idx in range(len(layer_data.bones)):
        if skb_idx in layer_data.bone_names:
            nb = bones.new(layer_data.bone_names[skb_idx])
        else:
            nb = bones.new("Bone")

        nb.head = layer_data.pnts[layer_data.bones[skb_idx][0]]
        nb.tail = layer_data.pnts[layer_data.bones[skb_idx][1]]

        if skb_idx in layer_data.bone_rolls:
            xyz = layer_data.bone_rolls[skb_idx].split(" ")
            vec = mathutils.Vector((float(xyz[0]), float(xyz[1]), float(xyz[2])))
            quat = vec.to_track_quat("Y", "Z")
            nb.roll = max(quat.to_euler("YZX"))
            if nb.roll == 0.0:
                nb.roll = min(quat.to_euler("YZX")) * -1
            # YZX order seems to produce the correct roll value.
        else:
            nb.roll = 0.0

        if prev_bone is not None:
            if nb.head == prev_bone.tail:
                nb.parent = prev_bone

        nb.use_connect = True
        prev_bone = nb


def build_material(surf, ch, has_pivot=False):
    m = get_existing(surf, ch.use_existing_materials)
    if m is None:
        m = lwo2cycles(surf, has_pivot)
    return m


def get_surf_names(lwo, layer_data):
    return {lwo.tags[i] for i in layer_data.surf_tags if 0 <= i < len(lwo.tags)}


def get_position_surfs(lwo, moved=False):
    """Return the names of the surfaces that need the attribute POSITION.

    Those have projected images, and are used on a layer with a pivot. If moved is
    set, the pivots of the layers will be changed later.
    """
    names = set()
    for layer_data in lwo.layers:
        if moved or any(layer_data.pivot):
            names |= get_surf_names(lwo, layer_data)
    return {n for n in names if n in lwo.surfs and is_projected(lwo.surfs[n])}


def add_positions(me, pivot):
    """Keep where the points are without the pivot, for projected images."""
    positions = me.attributes.new(POSITION, "FLOAT_VECTOR", "POINT")
    for vertex, value in zip(me.vertices, positions.data, strict=True):
        value.vector = vertex.co + mathutils.Vector(pivot)


def build_materials(lwo, ch, position_surfs):
    print(f"Adding {len(lwo.surfs)} Materials")

    # renderer = bpy.context.scene.render.engine
    for key, surf in lwo.surfs.items():
        lwo.materials[key] = build_material(surf, ch, key in position_surfs)


def get_surf_tags(layer_data):
    """Return {tag index: polygons}, with those that have no surface at -1."""
    surf_tags = dict(layer_data.surf_tags)
    tagged = set().union(*surf_tags.values())
    untagged = [i for i in range(len(layer_data.pols)) if i not in tagged]
    # Without any surface there are no materials to tell them apart from.
    if surf_tags and untagged:
        surf_tags[-1] = surf_tags.get(-1, []) + untagged
    return surf_tags


def get_material(lwo, ch, tag_index):
    """Return the material of the surface that a tag of the polygons names.

    Some files don't have that surface, or not even the tag. The polygons get a
    plain material then, without one they would show the first one of the mesh.
    """
    name = lwo.tags[tag_index] if 0 <= tag_index < len(lwo.tags) else None
    if name not in lwo.materials:
        print(f"WARNING: surface {name} (tag {tag_index}) is not in the file")
        surf = _obj_surf()
        surf.name = name or surf.name
        lwo.materials[name] = build_material(surf, ch)
    return lwo.materials[name]


def collapse_repeated_points(pols):
    """Drop points that repeat the previous point of the same polygon.

    They make an edge from a point to itself, which sends the triangulation into
    an endless loop in Blender 5.x. Keyhole NGONs also use a point twice, but
    never twice in a row, so they are left alone.
    """
    for i, pol in enumerate(pols):
        # pol[-1] precedes pol[0], as the polygon is closed.
        pnts = [pnt for j, pnt in enumerate(pol) if pnt != pol[j - 1]]
        if pnts and len(pnts) < len(pol):
            pols[i] = pnts


def drop_short_polygons(layer_data):
    """Take out the polygons with less than 3 points, and return those with 2.

    The stars of a star field are polygons with a single point, Blender crashes on
    those. Mesh.validate() would remove them, but also the keyhole NGONs. Call this
    after collapse_repeated_points, it changes the numbers of the polygons.
    """
    pols = layer_data.pols
    kept = [i for i, pol in enumerate(pols) if len(pol) > 2]
    if len(kept) == len(pols):
        return []

    numbers = {old: new for new, old in enumerate(kept)}
    # A surface that has no polygons left stays, as the stars have its number.
    layer_data.surf_tags = {
        tag: [numbers[i] for i in indices if i in numbers]
        for tag, indices in get_surf_tags(layer_data).items()
    }
    for maps in (layer_data.uvmaps_vmad, layer_data.colmaps):
        for data in maps.values():
            if "FaceMap" in data:
                data["FaceMap"] = {
                    numbers[i]: value
                    for i, value in data["FaceMap"].items()
                    if i in numbers
                }
    layer_data.pols = [pols[i] for i in kept]
    return [tuple(pol) for pol in pols if len(pol) == 2 and pol[0] != pol[1]]


def find_same_place(me):
    """Return lists of the polygons that have points at exactly the same places."""
    points = np.empty(3 * len(me.vertices), np.float32)
    me.vertices.foreach_get("co", points)
    points += 0.0  # There is a negative zero too
    _, places = np.unique(points.reshape(-1, 3), axis=0, return_inverse=True)
    places = places.ravel()
    if not len(places) or places.max() + 1 == len(places):
        return []  # Blender removes the ones that use the same points

    corners = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", corners)
    starts = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_start", starts)
    # The sum doesn't depend on the order, so that is the same for both sides.
    numbers = np.random.default_rng(0).integers(
        2**63, size=len(places), dtype=np.uint64
    )
    sums = np.add.reduceat(numbers[places[corners]], starts) if len(starts) else starts
    order = np.argsort(sums, kind="stable")
    first = np.flatnonzero(np.diff(sums[order], prepend=~sums[order[:1]]))
    counts = np.diff(first, append=len(order))
    return [
        order[start : start + count].tolist()
        for start, count in zip(first[counts > 1], counts[counts > 1], strict=True)
    ]


def remove_doubles(bm, groups):
    """Remove the polygons that are the same as another one, or its other side.

    LightWave only shows the front of a polygon, so objects often have a second one for
    the back. Blender shows both sides, and the two would be in each other's shadow in
    Cycles. The ones with another surface, or that a map can make different, stay. So
    do the points, as other things have their numbers.
    """
    loops = bm.loops.layers
    weights = list(bm.verts.layers.deform)
    shapes = list(bm.verts.layers.shape)

    def describe(face):
        return face.material_index, frozenset(
            (
                *(
                    tuple(round(x, 5) + 0.0 for x in loop[layer].uv)
                    for layer in loops.uv
                ),
                *(tuple(loop[x]) for x in (*loops.color, *loops.float_color)),
                *(tuple(sorted(loop.vert[x].items())) for x in weights),
                *(tuple(y + 0.0 for y in loop.vert[x]) for x in shapes),
                *(x + 0.0 for x in loop.vert.co),
            )
            for loop in face.loops
        )

    doubles = []
    for group in groups:
        found = set()
        for index in group:
            description = describe(bm.faces[index])
            if description in found:
                doubles.append(bm.faces[index])
            found.add(description)
    for face in doubles:
        # A polygon with a hole uses the edge to that hole twice.
        edges = set(face.edges)
        bm.faces.remove(face)
        for edge in edges:
            if not edge.link_faces:
                bm.edges.remove(edge)
    return len(doubles)


def cut_holes(bm, faces):
    """Cut NGONs with holes into a few polygons without.

    LightWave connects the edge of a hole to the outside, so the polygon uses some
    points twice. Blender's polygons can't do that. These are triangulated, and then
    the triangles are joined again until the next one would close around a hole.
    """
    keyholes = [face for face in faces if len(set(face.verts)) < len(face.verts)]
    for edge in bmesh.ops.triangulate(bm, faces=keyholes)["edges"]:
        if not edge.is_valid or len(edge.link_faces) != 2:
            continue
        a, b = edge.link_faces
        if len(set(a.verts) & set(b.verts)) == 2 and (
            a.normal.angle(b.normal, 0.0) < MAX_BEND
        ):
            bmesh.utils.face_join((a, b)).normal_update()


def apply_vertex_normals(me, vnorms):
    """Set custom normals from a map of vertex index to normal."""
    # Modo mirrors the normals it exports, but not the points: Z in the file, Y
    # here. Use whichever direction agrees with the faces.
    agree = mirrored = 0.0
    for vi, (x, y, z) in vnorms.items():
        normal = me.vertices[vi].normal
        agree += normal.dot((x, y, z))
        mirrored += normal.dot((x, -y, z))
    if mirrored > agree:
        vnorms = {vi: (x, -y, z) for vi, (x, y, z) in vnorms.items()}

    # A zero vector keeps the normal that Blender calculates.
    normals = [vnorms.get(v.index, (0.0, 0.0, 0.0)) for v in me.vertices]

    me.normals_split_custom_set_from_vertices(normals)


def apply_edge_weights(me, edge_weights):
    """Set edge creases from a map of "vertex vertex" to weight."""
    creases = me.edge_creases_ensure()
    for edge in me.edges:
        v0, v1 = edge.vertices
        weight = edge_weights.get(f"{v0} {v1}", edge_weights.get(f"{v1} {v0}"))
        if weight is None:
            continue
        creases.data[edge.index].value = min(max(weight, 0.0), 1.0)


def mark_sharp_edges(bm, angles):
    """Mark the edges that are too sharp to be smooth, by the angle of the surfaces.

    angles holds the largest angle that is smoothed, for each material slot. The
    smallest of the two counts between surfaces.
    """
    bm.normal_update()
    for edge in bm.edges:
        faces = edge.link_faces
        if len(faces) == 2 and faces[0].smooth and faces[1].smooth:
            limit = min(angles[face.material_index] for face in faces)
            # Angles are stored as floats, so allow for some rounding.
            edge.smooth = edge.calc_face_angle(0.0) <= limit + 1e-4


def build_layers(lwo, ch, moved=False):
    """Create an object for each layer, without parents.

    Return {layer index: [object, index of the parent]}.
    """
    ob_dict = {}

    # Other objects use the materials that are there already, so those can't change.
    old_materials = set(bpy.data.materials)
    position_surfs = get_position_surfs(lwo, moved)
    build_materials(lwo, ch, position_surfs)

    # Single layer objects use the object file's name instead.
    if len(lwo.layers) and lwo.layers[-1].name == "Layer 1":
        lwo.layers[-1].name = lwo.name
        print(f"Building '{lwo.name}' Object")
    else:
        print(f"Building {len(lwo.layers)} Objects")

    # Before adding any meshes or armatures go into Object mode.
    if bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode="OBJECT")

    for layer_data in lwo.layers:
        stars = find_stars(layer_data, get_surf_tags(layer_data))
        collapse_repeated_points(layer_data.pols)
        edges = drop_short_polygons(layer_data)

        me = bpy.data.meshes.new(layer_data.name)
        me.from_pydata(layer_data.pnts, edges, layer_data.pols)
        # me.validate()
        if position_surfs & get_surf_names(lwo, layer_data):
            add_positions(me, layer_data.pivot)

        ob = bpy.data.objects.new(layer_data.name, me)

        scn = bpy.context.collection
        scn.objects.link(ob)
        bpy.context.view_layer.objects.active = ob
        ob.select_set(state=True)

        ob_dict[layer_data.index] = [ob, layer_data.parent_index]

        # Move the object so the pivot is in the right place.
        ob.location = layer_data.pivot

        # Create the Material Slots and assign the MatIndex to the correct faces.
        mat_slot = 0
        angles = []  # The smoothing angle of each slot
        for surf_key, polygons in get_surf_tags(layer_data).items():
            material = get_material(lwo, ch, surf_key)
            me.materials.append(material.mat)
            surf = lwo.surfs.get(material.name)
            angles.append(surf.angle if surf else 0.0)

            for fi in polygons:
                me.polygons[fi].material_index = mat_slot
                me.polygons[fi].use_smooth = material.smooth

            mat_slot += 1

        #         # Create the Split Vertex Normals.
        #         print(len(layer_data.lnorms))
        #         print(len(layer_data.vnorms))
        # "tests/lwo_nasa/src/Wide Field Infrared Survey Telescope (WFIRST)/WFirst-2015-composite.lwo"
        if len(layer_data.lnorms) > 0 and len(layer_data.vnorms) > 0:
            pass
            # raise Exception

        # Create the Vertex Groups (LW's Weight Maps).
        if len(layer_data.wmaps) > 0:
            print(f"Adding {len(layer_data.wmaps)} Vertex Groups")
            for wmap_key in layer_data.wmaps:
                vgroup = ob.vertex_groups.new()
                vgroup.name = wmap_key
                wlist = layer_data.wmaps[wmap_key]
                for pvp in wlist:
                    vgroup.add((pvp[0],), pvp[1], "REPLACE")

        # Create the Shape Keys (LW's Endomorphs).
        if len(layer_data.morphs) > 0:
            print(f"Adding {len(layer_data.morphs)} Shapes Keys")
            ob.shape_key_add(name="Basis")  # Got to have a Base Shape.
            for morph_key in layer_data.morphs:
                skey = ob.shape_key_add(name=morph_key)
                skey.value = 0.0  # New ones are on in Blender 5.2 and later
                dlist = layer_data.morphs[morph_key]
                for pdp in dlist:
                    me.shape_keys.key_blocks[skey.name].data[pdp[0]].co = [
                        pdp[1],
                        pdp[2],
                        pdp[3],
                    ]

        # Create the Vertex Color maps.
        if len(layer_data.colmaps) > 0:
            print(f"Adding {len(layer_data.colmaps)} Vertex Color Maps")
            for cmap_key in layer_data.colmaps:
                map_pack = create_mappack(layer_data, cmap_key, "COLOR")
                vertexColorMap = me.vertex_colors.new(name=cmap_key)

                for poly in me.polygons:
                    if poly.index in map_pack:
                        colors = map_pack[poly.index]
                        for i, loop_index in enumerate(poly.loop_indices):
                            vertexColorMap.data[loop_index].color = colors[i] + (1.0,)

        # Create the UV Maps.
        if len(layer_data.uvmaps_vmad) > 0 or len(layer_data.uvmaps_vmap) > 0:
            allmaps = sorted({*layer_data.uvmaps_vmad, *layer_data.uvmaps_vmap})
            print(f"Adding {len(allmaps)} UV Textures")
            if len(allmaps) > 8:
                print(f"This mesh contains more than 8 UVMaps: {len(allmaps)}")

            for uvmap_key in allmaps:

                uvm = me.uv_layers.new()

                if uvm is None:
                    break
                uvm.name = uvmap_key

            vertloops: dict[int, list[int]] = {}
            for v in me.vertices:
                vertloops[v.index] = []
            for k in me.loops:
                vertloops[k.vertex_index].append(k.index)
            for uvmap_key in layer_data.uvmaps_vmap.keys():
                uvcoords = layer_data.uvmaps_vmap[uvmap_key]["PointMap"]
                uvm = me.uv_layers.get(uvmap_key)
                if uvm is None:
                    continue
                for pnt_id, (u, v) in uvcoords.items():
                    for li in vertloops[pnt_id]:
                        uvm.data[li].uv = [u, v]
            # These replace the UVs of the points, but only in their own polygon. It's
            # how a seam is stored, so they have to be set last.
            for uvmap_key in layer_data.uvmaps_vmad.keys():
                uvcoords = layer_data.uvmaps_vmad[uvmap_key]["FaceMap"]
                uvm = me.uv_layers.get(uvmap_key)
                if uvm is None:
                    continue
                for pol_id in uvcoords.keys():
                    for pnt_id, (u, v) in uvcoords[pol_id].items():
                        for li in me.polygons[pol_id].loop_indices:
                            if pnt_id == me.loops[li].vertex_index:
                                uvm.data[li].uv = [u, v]
                                break

        for slot, surf_key in enumerate(get_surf_tags(layer_data)):
            scale_bumps(get_material(lwo, ch, surf_key), me, slot)

        # Apply the Edge Weighting.
        if len(layer_data.edge_weights) > 0:
            apply_edge_weights(me, layer_data.edge_weights)

        add_subd = layer_data.has_subds and ch.add_subd_mod

        bm = bmesh.new()
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        doubles = remove_doubles(bm, find_same_place(me))
        print(f"{doubles} doubled polygons")

        ngons = [face for face in bm.faces if len(face.verts) > 4]
        print(f"{len(ngons)} NGONs")
        if ch.triangulate_ngons:
            bmesh.ops.triangulate(bm, faces=ngons)
        else:
            cut_holes(bm, ngons)

        # The edges aren't as sharp once they are subdivided, the Edge Split
        # modifier takes care of those.
        if angles and not add_subd:
            mark_sharp_edges(bm, angles)

        # Finish up, write the bmesh back to the mesh
        bm.to_mesh(me)
        bm.free()

        # We may have some invalid mesh data, See: [#27916]
        # Keep this after everything that changes the geometry.
        print(f"Validating mesh: {me.name}...")
        me.validate()

        # Create the Vertex Normals. This has to follow the validation, which
        # clears custom normals.
        if len(layer_data.vnorms) > 0:
            print("Adding Vertex Normals")
            apply_vertex_normals(me, layer_data.vnorms)

        # Unfortunately we can't exlude certain faces from the subdivision.
        if add_subd:
            ob.modifiers.new(name="Subsurf", type="SUBSURF")
        modifier = ob.modifiers.new(name="Edge Split", type="EDGE_SPLIT")
        # Without subdivision the edges to split are already marked as sharp.
        modifier.use_edge_angle = add_subd
        if add_subd:
            # There is a single angle here for all of the surfaces.
            modifier.split_angle = min(max(angles, default=0.0), math.pi)

        if stars:
            add_attribute(me, stars)
            add_modifier(ob)

        # Should we build an armature from the embedded rig?
        if len(layer_data.bones) > 0 and ch.skel_to_arm:
            bpy.ops.object.armature_add()
            arm_object = bpy.context.active_object
            arm_object.name = "ARM_" + layer_data.name
            arm_object.data.name = arm_object.name
            arm_object.location = layer_data.pivot
            bpy.ops.object.mode_set(mode="EDIT")
            build_armature(layer_data, arm_object.data.edit_bones)
            bpy.ops.object.mode_set(mode="OBJECT")

        # Clear out the dictionaries for this layer.
        layer_data.bone_names.clear()
        layer_data.bone_rolls.clear()
        layer_data.wmaps.clear()
        layer_data.colmaps.clear()
        layer_data.uvmaps_vmad.clear()
        layer_data.uvmaps_vmap.clear()
        layer_data.morphs.clear()
        layer_data.surf_tags.clear()

        print("done!")

    if ch.projections_to_uv:
        materials = [x.mat for x in lwo.materials.values()]
        materials = [x for x in materials if x not in old_materials]
        add_uv_maps([ob.data for ob, _ in ob_dict.values()], materials)

    return ob_dict


def build_objects(lwo, ch):
    """Using the gathered data, create the objects."""
    ob_dict = build_layers(lwo, ch)

    # With the objects made, setup the parents and re-adjust the locations.
    if len(ob_dict.keys()) > 1:
        empty = bpy.data.objects.new(name=lwo.name + "_empty", object_data=None)

        bpy.context.collection.objects.link(empty)

    # The pivots are all from the origin, so keep them before any object is moved.
    pivots = {ob_key: ob_dict[ob_key][0].location.copy() for ob_key in ob_dict}
    for ob_key in ob_dict:
        if ob_dict[ob_key][1] != -1 and ob_dict[ob_key][1] in ob_dict:
            parent_ob = ob_dict[ob_dict[ob_key][1]]
            ob_dict[ob_key][0].parent = parent_ob[0]
            ob_dict[ob_key][0].location -= pivots[ob_dict[ob_key][1]]
        elif len(ob_dict.keys()) > 1:
            ob_dict[ob_key][0].parent = empty

    bpy.context.view_layer.update()

    print("Done Importing LWO File")
