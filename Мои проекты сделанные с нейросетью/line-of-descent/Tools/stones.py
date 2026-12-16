"""Blender 5.0, processed meshes for the three CC0 rock scans in ../materials."""
import bpy, bmesh, struct
from pathlib import Path
src=Path(__file__).resolve().parents[1]
output=src/'Unity'/'Assets'/'Resources'/'stones.bytes'
with output.open('wb') as f:
    for key in ('boulder_01','rock_07','mountainside'):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(filepath=str(src/'materials'/(key+'.fbx')),use_image_search=False)
        obj=bpy.data.objects[key+'_LOD1']
        data=obj.data
        data.transform(obj.matrix_world)
        obj.matrix_world.identity()
        bm=bmesh.new()
        bm.from_mesh(data)
        bmesh.ops.remove_doubles(bm,verts=bm.verts[:],dist=.000001)
        edges=[e for e in bm.edges if e.is_boundary]
        if edges:bmesh.ops.holes_fill(bm,edges=edges,sides=0)
        bmesh.ops.recalc_face_normals(bm,faces=bm.faces[:])
        bmesh.ops.triangulate(bm,faces=bm.faces[:])
        bm.to_mesh(data)
        bm.free()
        data.update()
        import mathutils
        lo=mathutils.Vector(min(v.co[i] for v in data.vertices) for i in range(3))
        hi=mathutils.Vector(max(v.co[i] for v in data.vertices) for i in range(3))
        mid=(lo+hi)*.5
        span=hi-lo
        for v in data.vertices:
            v.co=tuple((v.co[i]-mid[i])*2/span[i] for i in range(3))
        data.update()
        mod=obj.modifiers.new('Collapse','DECIMATE')
        mod.use_collapse_triangulate=True
        for goal in [3560,382,56]:
            mod.ratio=min(1.,goal/len(data.polygons))
            dg=bpy.context.evaluated_depsgraph_get()
            dg.update()
            ev=obj.evaluated_get(dg)
            mesh=ev.to_mesh()
            mesh.calc_loop_triangles()
            f.write(struct.pack('<ii',len(mesh.vertices),len(mesh.loop_triangles)))
            for v in mesh.vertices:
                f.write(struct.pack('<ffffff',v.co.x,v.co.z,v.co.y,v.normal.x,v.normal.z,v.normal.y))
            for tri in mesh.loop_triangles:
                a,b,c=tri.vertices
                f.write(struct.pack('<HHH',a,c,b))
            print(key,len(mesh.vertices),len(mesh.loop_triangles))
            ev.to_mesh_clear()

