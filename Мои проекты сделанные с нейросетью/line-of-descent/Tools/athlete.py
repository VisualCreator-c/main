# Blender 5.0.1. Run in background, --factory-startup --python work/Tools/athlete.py
# Geometry authored in metres, with Y up, Z forward in the game coordinate system.
import bpy, math, mathutils, struct
import sys
from math import sin, cos, pi, sqrt
from mathutils import Vector as V, Matrix
from mathutils.bvhtree import BVHTree
from pathlib import Path
bpy.ops.wm.read_factory_settings(use_empty=True)
out=Path(__file__).resolve().parents[1]
assets=out/'Unity'/'Assets'/'Resources'
assets.mkdir(parents=True,exist_ok=True)
palette={}
geometries=[]
def paint(hex,shine=28):
    key=(hex,shine)
    if key not in palette:
        mat=bpy.data.materials.new(name=f'#{hex:06x} s{shine}')
        rgb=tuple(((hex>>k)&255) for k in (16,8,0))
        mat.diffuse_color=tuple((c/255.)**2.2 for c in rgb)+(1,)
        mat.roughness=1-shine/280
        mat.use_nodes=True
        bsdf=mat.node_tree.nodes.get('Principled BSDF')
        bsdf.inputs['Base Color'].default_value=mat.diffuse_color
        bsdf.inputs['Roughness'].default_value=mat.roughness
        if shine==255:
            bsdf.inputs['Emission Color'].default_value=mat.diffuse_color
            bsdf.inputs['Emission Strength'].default_value=1.5
        mat['rgba']=[*rgb,shine]
        palette[key]=mat
    return palette[key]
navy=paint(0x152338)
dark=paint(0x101928,70)
deep=paint(0x080f19,24)
slate=paint(0x364459)
denim=paint(0x233349)
grey=paint(0x697b87)
web=paint(0x18202d)
white=paint(0xfff6e1)
shell=paint(0xf4f5ef,138)
fire=paint(0xf04a19)
ruby=paint(0xb22f19)
warm=paint(0xff7822)
orange=paint(0xff962d,96)
gold=paint(0xf8cf45,132)
metal=paint(0x93a7b3,164)
titan=paint(0x465167,180)
cyan=paint(0x50cfc5)
sea=paint(0x0b7579)
jade=paint(0x104952)
frost=paint(0xbde9ed,160)
lens=paint(0xff8a26,236)
smoke=paint(0x273c59,208)
runner=paint(0x151f2d,114)
lacquer=paint(0xe6421b,139)
snow=paint(0xfffcdd,255)
redlamp=paint(0xfa3016,255)
blueled=paint(0x69fffa,255)

# Y-up to Z-up rotation when handing the meshes to Blender.
def to_b(p): return (p[0],-p[2],p[1])
def to_u(p): return (p.x,p.z,-p.y)
class Part:
    def __init__(self,name,home=(0,0,0)):
        self.name=name
        self.home=home
        self.p=[]
        self.faces=[]
        self.mats=[]
        self.indices=[]
        self.shading=[]
    def points(self,ps):
        begin=len(self.p)
        self.p.extend(to_b(p) for p in ps)
        return list(range(begin,len(self.p)))
    def face(self,ids,mat,smooth=True):
        self.faces.append(ids)
        if mat not in self.mats: self.mats.append(mat)
        self.indices.append(self.mats.index(mat))
        self.shading.append(smooth)
    def finish(self):
        mesh=bpy.data.meshes.new(self.name)
        mesh.from_pydata(self.p,[],self.faces)
        for mat in self.mats:mesh.materials.append(mat)
        for f,i,s in zip(mesh.polygons,self.indices,self.shading):
            f.material_index=i
            f.use_smooth=s
        mesh.validate(verbose=True)
        mesh.update()
        obj=bpy.data.objects.new(self.name,mesh)
        obj.location=to_b(self.home)
        bpy.context.scene.collection.objects.link(obj)
        geometries.append(obj)
        return obj

def curve(mat,a,b,r1,r2=None,n=9):
    a=V(a); b=V(b); axis=(b-a).normalized()
    x=axis.cross(V((0,0,1)) if abs(axis.z)<.94 else V((0,1,0))).normalized()
    z=x.cross(axis)
    if r2 is None:r2=r1
    rings=[part.points([p+r*(cos(i*2*pi/n)*x+sin(i*2*pi/n)*z) for i in range(n)]) for p,r in ((a,r1),(b,r2))]
    join(rings[0],rings[1],mat)
    part.face(rings[0],mat,False)
    part.face(rings[1][::-1],mat,False)
def join(low,high,mat,soft=True):
    n=len(low)
    for i in range(n):
        k=(i+1)%n
        part.face((low[i],high[i],high[k],low[k]),mat,soft)
def signedpow(x,p):
    return math.copysign(abs(x)**p,x)
def loft(profile,n=18,power=1,crinkle=0):
    prev=None
    for j,row in enumerate(profile):
        mat,y,rx,rz,*origin=row
        x,z=(origin+[0,0])[:2]
        ring=[]
        for i in range(n):
            angle=2*pi*i/n
            k=1+crinkle*(cos(angle*4-j*2.35)+.5*sin(7*angle+j*3))
            ring.append((x+rx*signedpow(cos(angle),power)*k,y, z+rz*signedpow(sin(angle),power)*k))
        ring=part.points(ring)
        if prev is None:part.face(ring,mat,False)
        else:join(prev,ring,mat)
        prev=ring
    part.face(ring[::-1],mat,False)
def oval(mat,o,r,n=14,m=8,power=1):
    x,y,z=o;rx,ry,rz=r
    loft([(mat,y+ry*sin(t),max(.0001,rx*cos(t)),max(.0001,rz*cos(t)),x,z) for t in ((j/m-.5)*pi for j in range(m+1))],n,power)
def box(mat,o,d,b=.002,rot=(0,0,0)):
    # Rectangular, chamfered sections with a hard rim and soft highlights.
    origin=V(o);q=mathutils.Euler(rot).to_matrix()
    x,y,z=[v/2 for v in d]
    b=min(b,.9*min(x,y,z))
    for j,(dy,t) in enumerate(((-y,.8*b),(-y+b,0),(y-b,0),(y,.8*b))):
        u=x-t;v=z-t;k=b-t
        outline=((u,-v+k),(u,v-k),(u-k,v),(-u+k,v),(-u,v-k),(-u,-v+k),(-u+k,-v),(u-k,-v))
        ring=part.points([origin+q@V((px,dy,pz)) for px,pz in outline])
        if j: join(prev,ring,mat,False)
        else: part.face(ring,mat,False)
        prev=ring
    part.face(ring[::-1],mat,False)
def strap(mat,ps,r):
    for a,b in zip(ps,ps[1:]):curve(mat,a,b,r,n=7)

# The two garments use tailored profiles. Each raised fold is paired with an
# undercut that runs diagonally into the elbow, belt, or knee. Lengths match
# the anatomical pivots of the two-link animation in Rider.cs.
scarlet=paint(0xce3619)
thread=paint(0x9b2914)
shell_seam=paint(0xff9a5d)
bone=paint(0xe4ddca)
seam=paint(0x4c6071)
strap_black=paint(0x111f2a)
graphite=paint(0x273440,88)
nickel=paint(0xb2c9ce,180)
tape=paint(0x5ba9a4)
gusset=paint(0x0d4047)
amber=paint(0xeeab53)
rubber=paint(0x16202a,15)
leather=paint(0x252b32,41)
suede=paint(0x373f47,43)
pad=paint(0x374b5e,33)
lining=paint(0x101822,36)
bar_tack=paint(0x85979d,28)
joint=paint(0x1a232e,30)
pull_tab=paint(0xf27030,34)
# The shader reserves alpha 52 for exposed skin, and 236 for visor coating.
skin=paint(0xd59776,52)
cheeks=paint(0xcb856e,52)
lips=paint(0xad6556,52)
beard=paint(0x755547,31)
shadow=paint(0x522d25,24)

def seam_tube(mat,points,r,n=7):
    points=list(map(V,points))
    prev=None
    for i,p in enumerate(points):
        direction=(points[min(i+1,len(points)-1)]-points[max(0,i-1)]).normalized()
        if prev is None:
            x=direction.orthogonal().normalized()
        else:
            x=(x-direction.dot(x)*direction).normalized()
        z=x.cross(direction)
        radius=r if isinstance(r,(int,float)) else r[i]
        ring=part.points([p+radius*(x*cos(2*pi*j/n)+z*sin(2*pi*j/n)) for j in range(n)])
        if prev is None:part.face(ring,mat,False)
        else:join(prev,ring,mat)
        prev=ring
    part.face(ring[::-1],mat,False)

def webbing(mat,line,axis,width,thickness=.004,edge=None):
    line=list(map(V,line)); axis=V(axis).normalized()
    left=[];right=[]
    for i,p in enumerate(line):
        tangent=(line[min(i+1,len(line)-1)]-line[max(0,i-1)]).normalized()
        u=axis.cross(tangent).normalized()
        v=tangent.cross(u)
        ring=part.points([p+v*width*a+u*thickness*b for a,b in
                          ((-.5,0),(-.44,1),(.44,1),(.5,0),(.44,-1),(-.44,-1))])
        if i:join(prev,ring,mat,False)
        else:part.face(ring,mat,False)
        left.append(p-v*width*.474);right.append(p+v*width*.474)
        prev=ring
    part.face(prev[::-1],mat,False)
    if edge:
        seam_tube(edge,left,.0014,6)
        seam_tube(edge,right,.0014,6)

def gauss(x):return math.exp(-x*x)
def tailored(profile,folds,n=32,power=.91,fine=.010,seed=1,stitches=None):
    # A row gives cloth colour, distance along the bone, half-width, depth
    # and optionally a centre line offset in Z and a panel seam amplitude.
    def sample(k,t,ang):
        ch,y0,a0,b0,*off0=profile[k]
        _,y1,a1,b1,*off1=profile[k+1]
        y=y0+t*(y1-y0)
        a=a0+(a1-a0)*t
        b=b0+(b1-b0)*t
        z0,s0=(off0+[0,0])[:2]
        z1,s1=(off1+[0,0])[:2]
        z=z0+(z1-z0)*t
        y+=(s0+(s1-s0)*t)*(.6*sin(ang*2+seed)+.4*cos(ang*3+1.6))
        wrinkle=fine*(.5*sin(ang*7+seed+y*15)+.37*cos(ang*4-y*34)+.5*sin(ang*12+y*21))
        for center,width,depth,phase,diagonal in folds:
            d=(y-center-diagonal*sin(ang+phase)-.003*cos(ang*3+seed))/width
            strength=(.63+.37*cos(ang*2-phase))
            wrinkle+=strength*depth*(gauss(d)-.61*gauss((d-.96)*1.45))
        return (a*signedpow(cos(ang),power)*(1+wrinkle),y,z+b*signedpow(sin(ang),power)*(1+wrinkle))
    prev=None
    paths=[[] for _ in stitches or []]
    for k in range(len(profile)-1):
        steps=max(1,int(math.ceil((profile[k+1][1]-profile[k][1])/.007)))
        for s in range(0 if k==0 else 1,steps+1):
            t=s/steps
            ring=part.points([sample(k,t,i*2*pi/n) for i in range(n)])
            if prev is None:part.face(ring,profile[k][0],False)
            else:join(prev,ring,profile[k+1][0])
            prev=ring
            for j,(angle,mat,width) in enumerate(stitches or []):
                paths[j].append(sample(k,t,angle))
    part.face(prev[::-1],profile[-1][0],False)
    for points,(_,mat,width) in zip(paths,stitches or []):
        seam_tube(mat,points[::2],width,6)

def fastener(x,y,z,side=1):
    box(deep,(x,y,z),(.028,.021,.011),.003)
    box(metal,(x,y,z+.006*side),(.024,.005,.003),.001)
    seam_tube(gold,[(x-.005,y,z+.006*side),(x-.007,y-.029,z+.01*side),
                    (x+.006,y-.026,z+.01*side),(x+.005,y,z+.006*side)],.0018)

part=Part("parka",(0,.935,0))
tailored([(denim,-.087,.172,.12,-.012),(navy,-.062,.206,.148,-.006),
          (thread,-.054,.209,.151,-.006),(ruby,-.047,.209,.151,-.006),
          (fire,-.024,.205,.146,-.004,.003),(fire,.012,.199,.139,-.004),
          (fire,.049,.184,.131,-.003),(scarlet,.075,.163,.119),
          (fire,.107,.166,.125),(fire,.153,.162,.125),
          (fire,.21,.172,.137),(fire,.295,.185,.141),
          (fire,.373,.192,.139),(warm,.406,.203,.127,0,.013),
          (warm,.429,.203,.122),(warm,.465,.165,.112),
          (fire,.493,.103,.096),(scarlet,.516,.084,.085)],
         [(-.019,.011,.036,.75,.008),(.023,.011,.054,2.7,.015),
          (.082,.013,.046,1.9,.016),(.119,.013,.05,1,.028),
          (.19,.018,.028,2.71,-.036),(.282,.027,.02,3.8,.062),
          (.37,.017,.024,1.11,.037)],48,.76,.014,4.2,
         [(pi/2,deep,.0051),(pi*.19,scarlet,.0024),(pi*.81,scarlet,.0024)])
# Three-dimensional hood, storm collar, and ribbed gaiter.
tailored([(ruby,.391,.082,.051,-.088),(scarlet,.425,.148,.118,-.069),
          (fire,.477,.148,.117,-.067),(warm,.507,.145,.116,-.061,.012),
          (fire,.537,.125,.095,-.049,.011),(ruby,.547,.117,.092,-.041,.012),
          (dark,.541,.103,.08,-.041)],[(.465,.011,.04,1.4,.015)],32,.79,.026)
tailored([(navy,.455,.072,.077),(denim,.488,.088,.087),
          (denim,.509,.097,.088,0,.006),(navy,.519,.092,.084),
          (slate,.536,.085,.081,0,.003),(denim,.553,.081,.075)],
         [(.504,.005,.035,1,.005),(.529,.005,.053,2.3,.011)],32,.9,.03)
for i in range(34):
    y=-.049+.0146*i
    z=.126+.016*gauss((y-.303)/.12)-.01*gauss((y-.435)/.06)
    box(titan,(.0015*(1-2*(i%2)),y,z+.005),(.005,.004,.003),.001)
fastener(0,.385,.143)
for s in [-1,1]:
    def side(points):return [(s*x,y,z) for x,y,z in points]
    seam_tube(thread,side([(.079,.001,.114),(.104,.086,.111),(.12,.17,.106)]),.006)
    seam_tube(shell_seam,side([(.086,.004,.113),(.11,.086,.111),(.126,.17,.102)]),.0016)
    fastener(s*.12,.168,.104)
    # Padded shoulder straps running over the crest and down into the harness.
    line=side([(.118,.181,.111),(.118,.263,.131),(.132,.34,.126),
               (.127,.416,.115),(.112,.467,.093),(.099,.496,.046),
               (.095,.503,-.017),(.105,.488,-.095),(.12,.40,-.137)])
    webbing(strap_black,line,(1,0,0),.052,.009,slate)
    webbing(denim,side([(.117,.206,.122),(.117,.263,.142),(.131,.339,.137),
                        (.127,.416,.127),(.11,.471,.106)]),(1,0,0),.031,.003,web)
    webbing(web,side([(.117,.188,.107),(.147,.133,.079),(.165,.092,.011),
                      (.164,.082,-.071),(.118,.081,-.15)]),(0,1,0),.028,.004,slate)
    box(graphite,(s*.117,.237,.148),(.041,.044,.013),.004)
    box(nickel,(s*.117,.248,.155),(.029,.006,.003))
    box(deep,(s*.117,.231,.155),(.026,.013,.003))
    seam_tube(shell_seam,side([(.165,.422,.106),(.153,.469,.074),(.153,.477,-.034),(.179,.423,-.092)]),.0025)
    seam_tube(ruby,side([(.068,.476,.091),(.059,.435,.127),(.044,.36,.15)]),.0023)
    oval(graphite,(s*.044,.363,.149),(.005,.014,.006),8,5)
webbing(web,[(-.13,.303,.14),(0,.308,.154),(.13,.303,.14)],(0,1,0),.024,.004,slate)
box(graphite,(.026,.308,.16),(.055,.033,.014),.004)
box(deep,(.026,.308,.168),(.022,.019,.005))
box(orange,(.02,.308,.172),(.01,.014,.004))
part.finish()

part=Part("rucksack",(0,.935,0))
tailored([(gusset,-.014,.085,.049,-.172),(gusset,.011,.121,.083,-.183),
          (jade,.059,.131,.091,-.186),(sea,.235,.141,.097,-.186),
          (sea,.331,.139,.091,-.177),(jade,.366,.129,.082,-.165),
          (jade,.392,.11,.061,-.147)],
         [(.041,.009,.048,.3,.008),(.124,.016,.034,1.7,-.02),(.292,.012,.04,.62,.019)],
         32,.61,.017,1.8,[(a,gusset,.0024) for a in [3.62,5.79]])
tailored([(jade,.059,.082,.021,-.263),(jade,.084,.108,.028,-.269),
          (sea,.151,.108,.031,-.276),(sea,.24,.102,.032,-.27),
          (deep,.248,.101,.031,-.267),(tape,.253,.099,.031,-.266),
          (sea,.269,.094,.027,-.26)],[(.153,.024,.044,1.3,-.03)],32,.56,.022)
loft([(jade,.307,.129,.09,0,-.183),(tape,.336,.143,.102,0,-.187),
      (sea,.341,.145,.104,0,-.187),(sea,.375,.138,.101,0,-.185),
      (jade,.392,.123,.082,0,-.177)],32,.57,.02)
curve(jade,(-.144,.377,-.214),(.144,.377,-.214),.026,n=20)
for s in [-1,1]:
    def side(points):return [(s*x,y,z) for x,y,z in points]
    webbing(strap_black,side([(.087,.009,-.258),(.093,.084,-.293),
              (.093,.145,-.311),(.093,.21,-.307),(.088,.248,-.298),
              (.082,.293,-.283),(.082,.337,-.295),(.078,.38,-.278),
              (.073,.403,-.233),(.073,.402,-.161)]),(1,0,0),.023,.004,slate)
    for y in [.115,.203,.29]:
        box(dark,(s*.089,y,-.315 if y<.21 else -.288),(.031,.029,.012),.002)
        box(slate,(s*.089,y,-.323 if y<.21 else -.296),(.024,.016,.004))
        seam_tube(tape,side([(.117,y-.015,-.261),(.149,y,-.229),(.146,y+.015,-.157)]),.005)
    for i in range(3):
        seam_tube(grey,side([(.067,.093+i*.044,-.302),
              (.073,.106+i*.044,-.308),(.067,.117+i*.044,-.306)]),.0034)
    for i in range(6):
        x1=.061*s; x2=-.061*s
        y0=.106+i*.022
        if i%2==0:
            seam_tube(amber,[(x1,y0,-.312),(.002,y0+.012,-.318),(x2,y0+.026,-.312)],.00172)
    seam_tube(bone,side([(.029,.324,-.295),(0,.355,-.296)]),.0037)
    curve(gusset,(s*.139,.079,-.192),(s*.14,.21,-.189),.033,.036,n=16)
    curve(grey,(s*.14,.202,-.189),(s*.14,.236,-.188),.032,.029,n=16)
    curve(titan,(s*.14,.236,-.188),(s*.14,.244,-.188),.029,.023,n=16)
    curve(orange,(s*.14,.245,-.188),(s*.14,.258,-.188),.024,n=16)
    for h in [.091,.129,.173,.207]:
        seam_tube(strap_black,side([(.13,h,-.234),(.163,h,-.223),(.176,h,-.192),(.165,h,-.162),(.126,h,-.146)]),.0034)
    fastener(s*.085,.246,-.304,-1)
box(ruby,(0,.079,-.301),(.055,.018,.006))
box(white,(0,.079,-.306),(.023,.005,.002))
seam_tube(web,[(-.036,.375,-.146),(-.029,.418,-.148),(.032,.418,-.148),(.036,.375,-.146)],.008)
part.finish()

part=Part("helmet",(0,1.58,0))
# Face is lofted from the underside of the chin to the crown. Cross-sections
# are (y, half-width, back of cranium, facial plane) in the head's frame.
sections=[
    (-.139,.021,.033,.089),(-.134,.032,.012,.098),(-.128,.041,-.015,.104),
    (-.116,.053,-.047,.107),(-.103,.061,-.068,.104),(-.095,.064,-.074,.108),
    (-.085,.067,-.079,.108),(-.075,.07,-.084,.106),(-.063,.073,-.09,.104),
    (-.053,.078,-.097,.103),(-.041,.081,-.101,.102),(-.03,.082,-.103,.101),
    (-.015,.083,-.105,.098),(.002,.085,-.105,.104),(.029,.086,-.108,.104),
    (.053,.083,-.103,.102),(.071,.077,-.093,.092),(.09,.065,-.076,.071),(.11,.032,-.041,.039)]
def face_section(y):
    for (a,w,b,f),(aa,ww,bb,ff) in zip(sections,sections[1:]):
        if y<=aa+.00001:
            t=(y-a)/(aa-a)
            return w+t*(ww-w),b+t*(bb-b),f+t*(ff-f)
    return sections[-1][1:]
def surface_z(x,y):
    width,back,front=face_section(y)
    outline=max(0,1-(abs(x)/width)**2.4)**.48
    z=.5*(back+front+(front-back)*outline)
    z+=.009*gauss((abs(x)-.042)/.021)*gauss((y+.05)/.025)   # cheekbone
    z-=.004*gauss((abs(x)-.024)/.014)*gauss((y+.081)/.025)  # nasolabial fold
    z+=.005*gauss(x/.018)*gauss((y+.119)/.009)
    z+=.011*gauss(x/.013)*gauss((y+.028)/.029)
    z+=.025*gauss(x/.011)*gauss((y+.056)/.02)
    z+=.005*gauss((abs(x)-.011)/.006)*gauss((y+.067)/.006)
    z+=.003*gauss((abs(x)-.005)/.003)*gauss((y+.077)/.006)
    return z
def face_p(x,y,offset=0):
    return (x,y,surface_z(x,y)+offset)
prev=None
face_steps=80
for k in range(65):
    y=-.139+.249*(k/64)**1.34
    width,back,front=face_section(y)
    row=[]
    for j in range(face_steps):
        a=2*pi*j/face_steps
        x=width*cos(a)
        z=surface_z(x,y) if sin(a)>=0 else (back+front+(front-back)*sin(a))*.5
        row.append((x,y,z))
    now=part.points(row)
    if prev:
        for j in range(face_steps):
            n=(j+1)%face_steps
            x,_,z=row[j]
            mat=skin
            part.face((prev[j],now[j],now[n],prev[n]),mat)
    else:part.face(now,beard,False)
    prev=now
part.face(prev[::-1],skin,False)
# Bridge, lobule and nasal wings, mouth, chin, stubble. Visor leaves the
# mouth exposed and covers the eye sockets.
oval(cheeks,(0,-.061,.124),(.0095,.0085,.008),20,10)
for s in [-1,1]:
    oval(cheeks,(s*.0118,-.066,.113),(.0065,.005,.0064),16,9)
    oval(shadow,(s*.0088,-.0695,.118),(.0032,.0014,.0026),12,7)
    for j in range(63):
        x=.002+j/63*.023
        y=-.074-.007*(j/63)**2-.002*sin(1.34*j)
        seam_tube(beard,[face_p(s*x,y,.00055),face_p(s*(x+.0018),y-.003,.00135),
                   face_p(s*(x+.0031),y-.005-.0013*cos(j),.0014)], [.00022,.00024,.000055],4)
    seam_tube(cheeks,[face_p(s*x,y,.0001) for x,y in
               [(.016,-.069),(.021,-.074),(.025,-.081),(.029,-.094)]],.001)
    oval(shadow,face_p(s*.0234,-.09,.0014),(.0012,.0012,.0011),10,6)
    oval(skin,(s*.082,-.038,-.007),(.013,.031,.018),16,8)
    # Continuous strap from temple to jaw.
    seam_tube(rubber,[(s*.096,-.038,.052),(s*.079,-.067,.059),
                        (s*.062,-.095,.051),(s*.044,-.129,.043),(s*.027,-.139,.042)],.0072)
for y,depth,r,mat in [(-.084,.0017,.0039,lips),(-.091,.0021,.0046,lips),(-.0875,.0044,.0011,shadow)]:
    path=[];radii=[]
    for i in range(-10,11):
        t=i/10
        path.append(face_p(.023*t,y-.002*t*t+.0013*gauss((abs(t)-.35)/.2),depth*(1-t*t)))
        radii.append(r*(1-.89*t*t))
    seam_tube(mat,path,radii)
# Individual tapered stubble along the chin and sideburns blends the jawline.
for j in range(916):
    a=(j*.61803398875)%1
    y=-.132+.057*((j*.41421356)%1)
    width,_,_=face_section(y)
    x=width*(a*1.94-.97)
    if y>-.115+abs(x)*.63-.004*cos(j):continue
    if abs(x)<.027 and y>-.105:continue
    tx=x*.978
    ty=y-.0018-.00085*cos(j*2.813)
    seam_tube(beard,[face_p(x,y,.0006),face_p(tx,ty,.0012)],[.00026,.000055],3)
# Ear protection, foam and a swept shell with an overhanging lip above the
# goggle. These do not extrude into the facial opening.
for s in [-1,1]:
    oval(rubber,(s*.089,-.045,-.012),(.021,.055,.046),20,10,.78)
    oval(denim,(s*.099,-.044,-.012),(.015,.044,.036),16,10,.78)
    oval(graphite,(s*.11,-.045,-.015),(.006,.026,.024),14,9)
    for k in range(3):
        curve(titan,(s*.116,-.054+k*.009,-.026),(s*.116,-.054+k*.009,-.007),.0014)
    seam_tube(dark,[(s*.109,-.063,-.012),(s*.105,-.069,-.032),(s*.091,-.074,-.039),
                    (s*.067,-.103,-.026),(s*.051,-.13,.007),(s*.035,-.135,.049)],.006)
    box(orange,(s*.068,-.093,.051),(.009,.014,.021),.002,(0,.38*s,-.22*s))
def hard_shell(angle,t):
    # Lower edge reaches the nape while curving up over the temples.
    facing=sin(angle)
    edge=-.054+.068*min(1,max(0,(facing+.31)*1.45))+.011*max(0,facing)
    taper=sqrt(max(.0002,1-t*t))
    y=edge+(.135-edge)*t
    x=.113*cos(angle)*taper
    z=(.139 if facing>=0 else .132)*facing*taper
    z+=.012*max(0,facing)**3*gauss((t-.05)/.15)
    return V((x,y,z))
for i,t in enumerate([0,.021,.051,.081,.138,.23,.33,.41,.49,.59,.68,.76,.83,.9,.95,.98,.995,1]):
    ring=part.points([hard_shell(2*pi*j/64,t) for j in range(64)])
    if i:
        for j in range(64):
            n=(j+1)%64
            stripe=j in (15,16,46,49)
            col=rubber if i==1 else graphite if i==2 else shell
            if i>=6 and stripe and i<16:col=frost
            part.face((prev[j],ring[j],ring[n],prev[n]),col)
    prev=ring
part.face(prev[::-1],shell)
# Brow foam and a flexible wrap band behind the lens.
for y,rx,rz,col in [(-.022,.114,.137,rubber),(-.019,.116,.14,graphite),(-.013,.115,.14,slate),
                    (.008,.115,.14,navy),(.011,.115,.14,grey),(.014,.114,.136,graphite)]:
    ring=part.points([(rx*cos(2*pi*j/48),y+.008*sin(2*pi*j/48),rz*sin(2*pi*j/48)) for j in range(48)])
    if y>-.022:join(prev,ring,col)
    prev=ring
for s in [-1,1]:
    # Recessed ventilation channels run front-to-back, plus a ratchet buckle.
    for q in range(3):
        a=.37-q*.4
        if s<0:a=pi-a
        path=[hard_shell(a,t)*1.008 for t in [.61,.68,.75,.81,.865]]
        seam_tube(graphite,path,[.0015,.004,.004,.003,.0014])
    for q in range(2):
        a=pi*.5+s*(.34+q*.17)
        seam_tube(titan,[hard_shell(a,t)*1.008 for t in [.22,.29,.35,.41]],[.0015,.0031,.003,.0012])
    box(runner,(s*.112,-.004,.032),(.018,.049,.048),.006,(0,.26*s,0))
    box(orange,(s*.122,-.004,.033),(.004,.024,.021),.001,(0,.26*s,0))
    seam_tube(denim,[(s*.096,.001,.083),(s*.107,.003,.069),(s*.116,.003,.047)],.009)
    seam_tube(orange,[hard_shell(a if s>0 else pi-a,.48)*1.003 for a in (-.41,-.49,-.57,-.65)],.0024)
# Compound-curved insulated lens is a single coated material in Unity.
for mat,w,z,h,y in [(deep,.1095,.15,.046,-.016),(graphite,.106,.156,.042,-.015),(lens,.101,.162,.037,-.015)]:
    prev=None
    for i in range(15):
        t=i/7-1
        row=[]
        for j in range(45):
            x=j/22-1
            r=sqrt(1-(w*x/.127)**2)
            top_curve=h*(1-.41*abs(x)**5)
            bridge=.009*gauss(x/.148)*(1-t)
            row.append((w*x,y+t*top_curve+bridge-.007*x*x,z*r-.007*t*t))
        row=part.points(row)
        if prev:
            for k in range(44):
                part.face((prev[k],prev[k+1],row[k+1],row[k]),mat)
        prev=row
box(rubber,(0,.041,.148),(.047,.031,.019),.007)
curve(graphite,(0,.041,.155),(0,.041,.162),.012,n=20)
curve(nickel,(0,.041,.161),(0,.041,.164),.01,n=20)
curve(frost,(0,.041,.164),(0,.041,.165),.007,n=16)
box(rubber,(0,-.004,-.142),(.058,.046,.017),.004)
box(slate,(0,-.004,-.153),(.041,.032,.005))
box(orange,(0,-.003,-.156),(.033,.007,.003))
seam_tube(graphite,[(0,-.022,-.145),(0,-.046,-.141),(0,-.059,-.136)],.008)
part.finish()

part=Part("upperArm",(.199,1.39,0))
tailored([(scarlet,-.073,.029,.035),(fire,-.058,.061,.064),(warm,-.032,.078,.082),
          (warm,.006,.087,.09),(warm,.044,.089,.092),(warm,.068,.087,.089),
          (fire,.112,.084,.085,0,.005),(fire,.141,.081,.084,0,.005),
          (bone,.153,.081,.084,0,.005),(fire,.175,.08,.081,0,.005),
          (fire,.216,.072,.077),(fire,.245,.068,.077),
          (scarlet,.276,.067,.071),(scarlet,.313,.068,.069),(ruby,.343,.056,.055),
          (ruby,.358,.028,.032)],[(.093,.014,.046,1.3,-.014),(.197,.013,.044,2.1,.017),
          (.233,.011,.077,.5,-.029),(.257,.011,.061,2.6,.02),(.284,.008,.075,1.64,.011)],
          44,.93,.015,1,[(.5,scarlet,.0014),(pi-.5,scarlet,.0014),(1.5*pi,ruby,.0015)])
for s in [-1,1]:
    box(ruby,(s*.084,.095,0),(.006,.054,.043),.002,(.12,0,-.15*s))
    box(warm,(s*.088,.095,0),(.005,.046,.035),.002,(.12,0,-.15*s))
    seam_tube(bone,[(s*.092,.108,-.011),(s*.092,.082,0),(s*.092,.105,.011)],.0024)
part.finish()
part=Part("forearm",(.199,1.09,0))
tailored([(ruby,-.069,.026,.028),(scarlet,-.051,.054,.054),(scarlet,-.024,.066,.071),
         (scarlet,.009,.071,.074),(fire,.052,.072,.076),
         (fire,.091,.068,.073),(fire,.147,.061,.067),
         (fire,.181,.06,.064),(fire,.193,.062,.065),(scarlet,.198,.064,.067),
         (ruby,.203,.063,.065),(denim,.205,.061,.063),(lining,.209,.059,.061),
         (denim,.221,.057,.06),(navy,.235,.055,.056),(deep,.242,.051,.054),
         (web,.27,.042,.046)],
         [(.037,.013,.074,2.7,.015),(.069,.008,.064,1.63,.011),
          (.121,.009,.038,3.8,.021),(.158,.008,.054,.9,-.021),(.181,.009,.07,3.15,.011)],
          48,.93,.014,3.1,[(.52,scarlet,.0014),(pi-.52,scarlet,.0014),
                           (4.72,ruby,.0012),(.56,warm,.0007),(pi-.56,warm,.0007)])
# Curved hook-and-loop wrist adjusters and ripstop reinforcements on the cuff.
loft([(deep,.204,.062,.064),(navy,.207,.063,.065),(web,.211,.063,.065),
      (web,.229,.06,.063),(slate,.231,.06,.063),(deep,.234,.059,.062)],48,.95)
for s in [-1,1]:
    def adjuster(a): return (s*.064*cos(a),.219,.068*sin(a))
    webbing(denim,[adjuster(a) for a in [-.84,-.64,-.42,-.22,0,.24,.46,.61,.71]],
            (0,1,0),.023,.0025,joint)
    webbing(pull_tab,[adjuster(a) for a in [-.81,-.68,-.52,-.37]],(0,1,0),.022,.0031)
    for k in range(5):
        a=-.75+k*.065
        x,y,z=V(adjuster(a))
        curve(thread,(x*1.056,.212,z*1.056),(x*1.056,.226,z*1.056),.00072,n=6)
    box(runner,(s*.067,.218,.001),(.006,.026,.037),.0025)
    box(nickel,(s*.0705,.218,.001),(.0015,.019,.027),.0006)
    box(strap_black,(s*.0715,.218,.001),(.001,.013,.024),.0003)
    for k in range(4):
        box(slate,(s*.072,.218,.008-k*.005),(.001,.011,.002),.0003)
part.finish()

def glove_finger(knots,thumb=False):
    """Local millimetres. C1-curved phalanges with compressible joint gussets,
    separate leather palm and laminate back, piping and a rounded fingertip."""
    data=[V(k)*.001 for k in knots]
    samples=[]
    for i in range(len(data)-1):
        a,b,c,d=data[max(0,i-1)],data[i],data[i+1],data[min(i+2,len(data)-1)]
        for t in (0,.5):
            samples.append(b+.5*t*((c-a)+t*((2*a-5*b+4*c-d)+t*(3*b-a-3*c+d))))
    samples.append(data[-1])
    n=14
    axis=V((-1,0,0)) if thumb else V((1,0,0))
    welts=[[],[]]
    for j,k in enumerate(samples):
        p=V(k[:3])
        tendon=V((samples[min(j+1,len(samples)-1)]-samples[max(0,j-1)])[:3]).normalized()
        axis=(axis-tendon*tendon.dot(axis)).normalized()
        lateral=axis.cross(tendon)
        cross_section=[]
        for h in range(n):
            ang=2*pi*h/n
            x=signedpow(cos(ang),.87)
            y=signedpow(sin(ang),.87)
            # Slight knuckle arches, and stretch channels between the pads.
            arch=.10*max(0,x)*(gauss((j-4)*.85)+gauss((j-11)*.85))
            cross_section.append(p+k[3]*(axis*(x+arch)+lateral*(.918*y)))
        ring=part.points(cross_section)
        if j==0:part.face(ring,lining,False)
        else:
            for h in range(n):
                nxt=(h+1)%n
                col=leather
                if h in [0,1,n-1,n-2]:
                    col=joint if j in (7,8,14) else (denim if j<9 else suede)
                elif h in [2,n-3]: col=navy
                if j>=len(samples)-4:col=leather
                part.face((prev[h],ring[h],ring[nxt],prev[nxt]),col)
        prev=ring
        if 1<j<len(samples)-4:
            for rivet,path in zip((2,-2),welts):path.append(cross_section[rivet])
    part.face(ring[::-1],leather)
    for path in welts:seam_tube(seam,path,.00058,5)

def glove(opened):
    # Wrist to metacarpals, raised back over four tendons. Pole grip is at
    # the origin. Local +Z points to the fingertips for a relaxed hand.
    rings=[(-75,3,28,34,-1),(-68,4,34,41,-1),(-57,6,36,45,0),
           (-48,10,35,47,1),(-39,14,34,50,2),(-31,19,30,51,3),
           (-23,25,24,52,3),(-13,29,21,52,3),(-5,31,19,50,3),
           (4,32,17,48,3),(10,32,11,45,3)]
    if opened:
        rings=[(z, x-.38*(z+65),rx*.94,ry,y) for z,x,rx,ry,y in rings]
    def palm(j,ang):
        z,x,rx,ry,y=rings[j]
        c=signedpow(cos(ang),.76)
        s=signedpow(sin(ang),.80)
        tendon=.8*cos(4*pi*s)*gauss((z+17)/28.)
        return V(((x+c*(rx+tendon)),y-s*ry,z-6*s*s-3*s))*.001
    n=48
    for j,_ in enumerate(rings):
        ring=part.points([palm(j,k*2*pi/n) for k in range(n)])
        if j==0:part.face(ring,lining,False)
        else:
            for k in range(n):
                k1=(k+1)%n
                col=leather if 12<=k<36 else (navy if 8<=k<40 else pad)
                if j<3:col=joint
                if j==3:col=lining
                if j==4:col=denim
                part.face((prev[k],ring[k],ring[k1],prev[k1]),col)
        prev=ring
    part.face(prev[::-1],leather)
    for a in (-1.05,1.05):
        seam_tube(seam,[palm(j,a) for j in range(3,len(rings))],.00095,6)
    for m in (-.58,-.19,.19,.58):
        line=[palm(j,m) for j in range(4,10)]
        webbing(denim,line,(0,1,0),.014,.0018,joint)
    for n in range(4):
        y=(39,13,-12,-35)[n]
        r=(1,.995,.94,.87)[n]
        taper=(0,3,-2,-10)[n]
        if opened:
            span=(81,89,82,66)[n]
            lateral=(10,1,-5,-11)[n]
            path=[(1,0,-12,16),(3,.025,1,15),(4,.16,.17*span,13.2),
                  (3,.27,.29*span,12.4),(1,.39,.39*span,11.8),
                  (-2,.51,.51*span,12.4),(-5,.61,.61*span,12.1),
                  (-9,.72,.72*span,10.6),(-14,.84,.83*span,10.6),
                  (-18,.91,.91*span,9.3),(-20,.97,.96*span,6.9),(-22,1,span,2.8)]
            knots=[(x-i*i*n*3,y+lateral*i,z+taper*.5,rad*r) for x,i,z,rad in path]
        else:
            path=[(31,-13,15.2),(34,0,14.7),(32,12,13.9),(28,21,12.7),
                  (22,27,12.1),(14,31,13),(4,32,12.7),(-6,31,11.7),(-15,27,11),
                  (-21,21,10.9),(-25,15,9.8),(-27,10,7),(-28,7,3)]
            knots=[(x,y+.8*sin(i*.55+n),z+taper*(.33+.67*i/12),rad*r) for i,(x,z,rad) in enumerate(path)]
        glove_finger(knots)
    if opened:
        thumb=[(-14,20,-42,21),(-23,31,-28,20),(-30,41,-18,18),
               (-36,50,-7,16),(-40,58,4,15),(-43,64,15,14),
               (-44,68,25,13),(-44,69,32,11),(-44,69,37,7),(-44,69,39,2)]
    else:
        thumb=[(-11,20,-45,22),(-23,33,-29,21),(-30,41,-14,19),
               (-34,45,1,17),(-36,46,16,16),(-35,42,29,15),
               (-31,36,38,14),(-25,27,43,13),(-19,19,45,11),
               (-16,15,46,7),(-15,14,46,2)]
    glove_finger(thumb,True)
    # Reinforced thumb saddle and reflective trim around the gauntlet.
    for j,col,w in [(2,slate,.0011),(3,lining,.0013),(4,pull_tab,.00085)]:
        seam_tube(col,[palm(j,i*pi/24) for i in range(49)],w,5)
    pts=[palm(3,a) for a in [-1.4,-1.15,-.9,-.6,-.3,0,.3,.6,.9,1.2,1.4]]
    webbing(strap_black,pts,(0,0,1),.016,.0024,leather)
    webbing(pull_tab,pts[1:4],(0,0,1),.016,.003)
    for j in [1,2]:
        p=pts[j]+V((.0018,.0032,0))
        curve(lining,p+V((0,0,-.005)),p+V((0,0,.005)),.00064,n=6)
    for s in [-1,1]:
        a=palm(5,s*.35)+V((.001,0,0))
        b=palm(7,0)+V((.0007,0,0))
        seam_tube(bar_tack,[a,palm(6,s*.19)+V((.0021,0,0)),b],.0014,7)
for opened in [False,True]:
    part=Part("mittOpen" if opened else "mitt",(.199,1.02,0))
    glove(opened)
    part.finish()

part=Part("thigh",(.109,.475,0))
tailored([(navy,-.055,.03,.046),(denim,-.036,.051,.069),(denim,-.012,.064,.082,-.006),
          (denim,.038,.074,.093,-.005),(denim,.09,.087,.105,-.005),(denim,.144,.09,.105),
          (denim,.205,.087,.099),(denim,.27,.084,.094),(denim,.309,.084,.089),
          (navy,.346,.081,.085,0,.013),(navy,.398,.078,.088),
          (navy,.436,.075,.08),(navy,.467,.057,.063),(navy,.482,.027,.039)],
          [(.062,.014,.049,1.3,.026),(.153,.014,.042,.56,-.027),
           (.228,.016,.052,.8,.025),(.272,.011,.045,2.3,-.025),
           (.291,.012,.057,1.2,.018),(.334,.011,.062,1.88,-.015),
           (.37,.018,.051,2.7,.018)],36,.92,.017,1.71,
           [(.19,slate,.0016),(pi-.19,slate,.0016),(1.5*pi,navy,.0017)])
for s in [-1,1]:
    # A shallow articulated thigh cargo pocket, with welt zip and pull loop.
    box(navy,(.084*s,.172,0),(.019,.142,.118),.008,(-.13,0,-s*.057))
    box(denim,(.09*s,.176,0),(.015,.134,.109),.007,(-.13,0,-s*.057))
    seam_tube(web,[(.099*s,.118,-.048),(.101*s,.128,.048)],.0046)
    seam_tube(slate,[(.099*s,.232,-.056),(.098*s,.244,.042)],.0021)
    box(orange,(.101*s,.127,.039),(.007,.021,.008))
part.finish()
part=Part("shin",(.109,.076,0))
tailored([(navy,-.073,.047,.052),(navy,-.048,.069,.069),
          (navy,-.013,.078,.083),(navy,.028,.082,.09),(navy,.065,.082,.09),
          (denim,.102,.079,.086,0,.012),(denim,.163,.078,.092,-.008),
          (denim,.21,.076,.085,-.011),(denim,.26,.073,.081,-.008),
          (navy,.297,.076,.081,-.002),(denim,.324,.078,.081),
          (navy,.351,.079,.077),(navy,.366,.075,.074)],
         [(.073,.017,.041,.5,.012),(.138,.013,.038,2,.021),
          (.197,.013,.044,1.2,-.019),(.247,.01,.054,3,.009),
          (.271,.01,.058,3.41,-.017),(.301,.012,.062,.1,.016),(.33,.009,.055,2.21,.009)],
          32,.94,.018,2,[(.24,slate,.0017),(pi-.24,slate,.0017)])
for s in [-1,1]:
    seam_tube(seam,[(s*.066,-.013,.046),(s*.055,.045,.072),
                     (s*.051,.076,.07),(s*.023,.093,.084),(0,.103,.086)],.0016)
    seam_tube(slate,[(s*.022,.121,.083),(s*.05,.101,.066),(s*.067,.085,.051)],.0014)
part.finish()
part=Part("boot",(.109,0,0))
box(deep,(0,.023,.04),(.129,.034,.311),.015)
for j in range(13):
    z=-.101+j*.0235
    width=.119-.026*gauss((z-.04)/.034)
    box(rubber,(0,.012,z),(width,.021,.017),.004)
box(graphite,(0,.041,.044),(.126,.018,.308),.005)
loft([(deep,.044,.06,.146,0,.041),(runner,.058,.065,.149,0,.041),
      (graphite,.086,.066,.142,0,.044),(runner,.107,.063,.133,0,.032),
      (navy,.125,.061,.11,0,.021),(navy,.152,.067,.082),
      (dark,.169,.069,.081),(navy,.221,.074,.084),(orange,.239,.077,.083),
      (dark,.266,.075,.082)],24,.64)
seam_tube(titan,[(.056,.054,.161),(.068,.063,.096),(.065,.079,.025),(.063,.144,-.036)],.006)
seam_tube(orange,[(.058,.055,-.052),(.071,.077,.036),(.068,.098,.061),
                  (.055,.107,.141),(.035,.093,.174)],.0048)
curve(titan,(.064,.127,-.025),(.077,.127,-.025),.018,n=16)
curve(metal,(.076,.127,-.025),(.081,.127,-.025),.009,n=12)
for j,(y,z) in enumerate([(.095,.148),(.119,.112),(.158,.078),(.197,.074)]):
    seam_tube(rubber,[(-.051,y-.017,z),(-.027,y,z+.004),(.031,y+.003,z+.004),
                                 (.062,y-.015,z-.011)],.009)
    box(metal,(.008,y+.008,z+.01),(.09,.008,.012))
    box(orange,(.038,y+.008,z+.017),(.038,.013,.018))
    box(dark,(.04,y+.008,z+.026),(.019,.006,.003))
part.finish()
part=Part("pole",(.247,.93,0))
curve(titan,(0,-1.12,0),(0,0,0),.0058,.0095)
curve(orange,(0,-.946,0),(0,-.581,0),.0085,.01)
loft([(runner,-.095,.015,.016),(leather,-.092,.022,.022),(rubber,-.083,.022,.022),
      (runner,-.074,.019,.019),(runner,.051,.018,.02),(leather,.056,.021,.022),
      (leather,.066,.023,.024),(orange,.071,.023,.024),(graphite,.076,.022,.022),
      (graphite,.079,.018,.018),(rubber,.08,.008,.008)],28)
for i in range(4):
    y=-.067+.004*i
    curve(slate,(0,y,0),(0,y+.001,0),.0196,n=24)
for s in [-1,1]:
    curve(nickel,(0,.0802,.01),(s*.009,.0802,-.005),.001)
curve(metal,(0,-1.177,0),(0,-1.104,0),.002,.006)
curve(deep,(0,-1.103,0),(0,-1.088,0),.047,.039,12)
part.finish()

def plank(profile,thickness):
    last=None
    for z,halfwidth,y,col in profile:
        ring=part.points([(-halfwidth,y,z),(-halfwidth,y+thickness,z),(halfwidth,y+thickness,z),(halfwidth,y,z)])
        if last:
            for i in range(4):
                k=(i+1)%4
                part.face((last[i],last[k],ring[k],ring[i]),[metal,col,metal,deep][i],False)
        else:part.face(ring,runner,False)
        last=ring
    part.face(last[::-1],runner,False)
part=Part("ski",(.16,-.06,0))
plank([(-.817,.025,.048,ruby),(-.803,.05,.04,fire),(-.774,.059,.022,fire),
       (-.704,.063,.009,warm),(-.673,.062,.007,white),(-.579,.06,.006,jade),
       (-.529,.058,.005,cyan),(-.497,.057,.005,white),(-.241,.051,.003,sea),
       (.278,.051,.004,jade),(.444,.057,.004,cyan),(.485,.058,.005,white),
       (.661,.066,.007,dark),(.711,.066,.014,white),(.828,.061,.041,fire),
       (.883,.045,.069,fire),(.902,.016,.093,orange)],.014)
for z in (-.122,.202):
    box(titan,(0,.037,z),(.105,.058,.078),.008)
    box(orange,(0,.068,z),(.086,.015,.065))
    curve(metal,(-.056,.062,z),(.056,.062,z),.012)
box(runner,(0,.026,.008),(.102,.039,.266))
for s in [-1,1]:curve(white,(s*.042,.022,.504),(0,.022,.625),.005)
part.finish()
part=Part("board",(-.185,-.06,0))
plank([(-.821,.038,.086,navy),(-.811,.081,.079,warm),(-.784,.12,.064,fire),
       (-.737,.142,.037,ruby),(-.652,.151,.014,jade),(-.578,.148,.004,sea),
       (-.513,.146,.004,cyan),(-.459,.141,.003,white),(-.425,.14,.003,navy),
       (-.118,.128,.004,jade),(.16,.128,.004,sea),(.46,.143,.003,jade),
       (.538,.147,.004,sea),(.57,.148,.006,white),(.627,.15,.012,cyan),
       (.711,.148,.032,navy),(.767,.13,.057,fire),(.811,.075,.079,warm),
       (.823,.019,.086,gold)],.014)
for s in [-1,1]:
    box(dark,(0,.034,s*.26),(.251,.029,.134),.011,(0,.23*s,0))
    box(titan,(.106,.084,s*.26-.019*s),(.033,.13,.135),.011)
    curve(gold,(-.116,.054,s*.26+.049),(.107,.054,s*.26+.003),.011)
    for k in range(2):
        part.face(part.points([(0,.019,.141-k*.091),(s*.098,.019,.015-k*.091),(0,.019,.076-k*.091)]),white,False)
part.finish()

part=Part("sled",(2,0,0))
box(deep,(0,.215,-.35),(.407,.397,1.52),.128)
box(titan,(0,.234,-.351),(.419,.246,1.38),.093)
for s in [-1,1]:
    for j in range(4):
        z=-.919+j*.365
        for mat,off,r in [(runner,.21,.122),(metal,.225,.083),(lacquer,.241,.044),(deep,.254,.022)]:
            curve(mat,(s*off,.2,z),(s*(off+.016),.2,z),r,n=18)
    curve(denim,(s*.252,.2,-.91),(s*.252,.2,.17),.018)
    box(dark,(s*.252,.32,-.235),(.199,.043,.958))
    for j in range(14):box(metal,(s*.303,.346,-.59+j*.055),(.079,.012,.017))
    strap(lacquer,[(s*.272,.315,-.76),(s*.349,.366,.139),(s*.307,.578,.616)],.021)
    for z in (.54,.79):
        curve(titan,(s*.27,.394,z-.088),(s*.455,.201,.771),.021)
        curve(metal,(s*.292,.48,z+.039),(s*.466,.243,.74),.017)
    curve(metal,(s*.262,.632,.73),(s*.466,.222,.744),.023)
    for j in range(12):
        t=j/12.
        curve(orange,(s*(.278+.165*t),.596-.34*t,.729),(s*(.285+.165*t),.579-.34*t,.729),.037,.033)
box(runner,(0,.449,-.449),(.527,.063,1.338),.028)
box(lacquer,(0,.481,-.927),(.483,.051,.268),.022)
box(redlamp,(0,.489,-1.067),(.256,.039,.031))
strap(titan,[(-.226,.477,-1.028),(-.248,.57,-1.056),(.248,.57,-1.056),(.226,.477,-1.028)],.016)
box(deep,(0,.534,-.327),(.388,.133,.889),.064)
box(navy,(0,.602,-.388),(.338,.091,.72),.04)
for j in range(11):box(denim,(0,.645,-.699+j*.055),(.302,.01,.029))
for s in [-1,1]:
    curve(orange,(s*.165,.612,-.709),(s*.165,.612,.02),.008)
loft([(deep,.261,.261,.325,0,.552),(navy,.348,.334,.431,0,.534),
      (lacquer,.493,.364,.514,0,.538),(lacquer,.671,.351,.494,0,.523),
      (orange,.702,.336,.466,0,.503),(lacquer,.774,.301,.402,0,.461),
      (lacquer,.835,.251,.281,0,.407),(runner,.866,.179,.221,0,.395)],18,.7)
strap(runner,[(-.309,.38,.746),(-.227,.374,1.023),(0,.393,1.126),(.227,.374,1.023),(.309,.38,.746)],.032)
for s in [-1,1]:
    box(deep,(s*.332,.565,.551),(.079,.24,.46),.038,(0,0,-.106*s))
    for j in range(7):
        box(titan,(s*.373,.551,.401+j*.046),(.015,.16,.022),.005,(.29,0,0))
    strap(white,[(s*.362,.651,.541),(s*.307,.699,.803),(s*.176,.706,.942)],.013)
    box(dark,(s*.159,.725,.896),(.265,.124,.091),.031,(.345,.186*s,0))
    box(snow,(s*.162,.728,.953),(.207,.052,.014),.006,(.345,.186*s,0))
    for i in range(5):box(dark,(s*.117,.803,.548+i*.042),(.11,.024,.021),.004,(.375,0,0))
loft([(smoke,.81,.255,.179,0,.427),(smoke,.94,.228,.082,0,.41),
      (smoke,1.073,.176,.059,0,.342),(smoke,1.115,.154,.03,0,.322)],18,.68)
box(deep,(0,.906,.233),(.27,.145,.082),.021,(-.568,0,0))
box(smoke,(0,.921,.196),(.24,.118,.043),.02,(-.568,0,0))
for s in [-1,1]:
    curve(snow,(s*.064,.928,.173),(s*.064,.94,.155),.038,n=18)
    curve(deep,(s*.064,.94,.155),(s*.064,.943,.149),.033,n=18)
    curve(redlamp,(s*.064,.943,.144),(s*.086,.96,.151),.003)
part.finish()
part=Part("handlebars",(2,.938,.181))
curve(runner,(0,-.17,.08),(0,.032,0),.035)
strap(metal,[(-.417,.035,-.095),(-.232,.057,-.015),(-.093,.017,0),(.093,.017,0),(.232,.057,-.015),(.417,.035,-.095)],.016)
for s in [-1,1]:
    curve(web,(s*.252,.056,-.023),(s*.407,.035,-.088),.023)
    curve(orange,(s*.397,.035,-.084),(s*.417,.035,-.095),.026)
    box(lacquer,(s*.35,.055,.018),(.208,.091,.043),.017,(0,.32*s,0))
    box(deep,(s*.24,.054,-.032),(.043,.071,.056),.007)
    box(redlamp,(s*.24,.084,-.057),(.022,.016,.019))
part.finish()
part=Part("runner",(2.452,0,.757))
plank([(-.466,.06,.012,deep),(-.43,.094,.002,deep),(.42,.089,.002,runner),(.547,.08,.056,runner),(.613,.063,.124,deep),(.643,.032,.18,deep)],.03)
strap(lacquer,[(0,.045,.363),(0,.16,.422),(0,.212,.53),(0,.209,.591),(0,.191,.642)],.022)
box(titan,(0,.116,0),(.089,.206,.238),.041)
curve(orange,(-.057,.196,0),(.057,.196,0),.028)
part.finish()
part=Part("tread",(2,.04,-.231))
box(deep,(0,0,0),(.43,.035,.044))
box(denim,(0,-.018,0),(.401,.01,.024))
part.finish()

# Blender stores a native rig source and triangulates it for the runtime.
# Color and split normals are per corner. Dedup avoids inflating indices at seams.
def contact_shading(mesh):
    """Short-range occlusion. Bake only within rigid parts to keep joints mobile."""
    if len(mesh.vertices)<280:return [1.0]*len(mesh.vertices)
    tree=BVHTree.FromPolygons([v.co[:] for v in mesh.vertices],
                               [p.vertices[:] for p in mesh.polygons])
    samples=16
    dirs=[]
    for i in range(samples):
        radius=sqrt((i+.5)/samples)
        tilt=i*2.39996323
        dirs.append(V((radius*cos(tilt),radius*sin(tilt),sqrt(1-radius*radius))))
    limit=.050 if mesh.name in ('parka','rucksack','sled') else .032
    baked=[]
    for vertex in mesh.vertices:
        n=vertex.normal
        if n.length_squared<.001:
            baked.append(1.)
            continue
        origin=vertex.co+n*.00066
        frame=n.to_track_quat('Z','Y')
        occlusion=0
        for sample in dirs:
            distance=tree.ray_cast(origin,frame@sample,limit)[3]
            if distance is not None:
                occlusion+=(1-distance/limit)**2
        baked.append(1-.54*occlusion/samples)
    return baked

scene=bpy.context.scene
scene.unit_settings.system='METRIC'
for area in bpy.context.screen.areas:
    if area.type=='VIEW_3D':
        area.spaces.active.shading.color_type='MATERIAL'
        area.spaces.active.region_3d.view_distance=4.5
        area.spaces.active.region_3d.view_location=(.8,0,.72)
payload=bytearray(struct.pack('<i',len(geometries)))
tot=0
def complexion(p):
    x,y,z=to_u(p)
    x=abs(x)
    cheek=gauss((x-.042)/.023)*gauss((y+.054)/.022)
    stubble=min(1,max(0,(-.10+.56*x-y)*57))
    stubble*=1-.88*gauss(x/.024)*gauss((y+.096)/.017)
    upper_lip=gauss(x/.022)*gauss((y+.077+.005*min(1,x/.022))/.004)
    stubble=min(.84,.72*stubble+.58*upper_lip)
    base=[213,151-18*cheek,118-7*cheek]
    return [int(a+(b-a)*stubble) for a,b in zip(base,(90,72,65))]
for obj in geometries:
    mesh=obj.data
    if obj.name=='helmet':
        complexions=[complexion(v.co) for v in mesh.vertices]
        attr=mesh.color_attributes.new(name="Skin",type='FLOAT_COLOR',domain='POINT')
        for sample,rgb in zip(attr.data,complexions):
            sample.color=tuple((a/255)**2.2 for a in rgb)+(1,)
        trees=skin.node_tree
        vcol=trees.nodes.new("ShaderNodeVertexColor")
        vcol.layer_name='Skin'
        trees.links.new(vcol.outputs['Color'],trees.nodes.get('Principled BSDF').inputs['Base Color'])
    mesh.calc_loop_triangles()
    shading=contact_shading(mesh)
    normals=mesh.corner_normals
    keys={}
    indices=[]
    for tri in mesh.loop_triangles:
        color=mesh.materials[tri.material_index]['rgba']
        for k in tri.loops:
            vertex=mesh.vertices[mesh.loops[k].vertex_index]
            weight=shading[vertex.index] if color[3]<220 else 1.
            rgb=complexions[vertex.index] if mesh.materials[tri.material_index]==skin else color[:3]
            tint=[round(v*weight) for v in rgb]+[color[3]]
            data=struct.pack('<6f4B',*to_u(vertex.co),*to_u(normals[k].vector),*tint)
            idx=keys.setdefault(data,len(keys))
            indices.append(idx)
    name=obj.name.encode('utf-8')
    assert len(keys)<65536 and len(indices)%3==0, obj.name
    payload+=struct.pack('<B',len(name))+name+struct.pack('<ii',len(keys),len(indices))
    payload+=b''.join(keys.keys())
    payload+=struct.pack('<'+'H'*len(indices),*indices)
    tot+=len(indices)//3
    print(obj.name,len(keys),len(indices)//3)
assert tot>10000 and len(geometries)==17
if not (assets/'athlete.bytes').is_file() or (assets/'athlete.bytes').read_bytes()!=payload:
    (assets/'athlete.bytes').write_bytes(payload)
print('SUCCESS',tot,'triangles',len(payload),'bytes')

# Present the outfit and sled assembled in the editable Blender file. Use
# linked meshes on opposite sides, just as the game spawns a pair of limbs.
source={obj.name:obj for obj in geometries}
source["mittOpen"].hide_render=True
source["mittOpen"].hide_set(True)
basis=Matrix.Rotation(pi/2,3,'X')
def put(name,position,rotation=Matrix.Identity(3),other=False):
    obj=source[name]
    if other:
        obj=obj.copy()
        bpy.context.scene.collection.objects.link(obj)
    obj.location=to_b(position)
    obj.rotation_mode='QUATERNION'
    obj.rotation_quaternion=(basis@rotation@basis.inverted()).to_quaternion()
    obj.scale=(1,1,1)
    return obj
def segment(name,a,b,length,other):
    y=(b-a).normalized()
    x=y.cross(V((0,0,1))).normalized()
    z=x.cross(y).normalized()
    bone=put(name,a,Matrix((x,y,z)).transposed(),other)
    bone.scale.z=(b-a).length/length
def rotate(angle,axis='X'):
    return Matrix.Rotation(angle*pi/180,3,axis)
hip=V((0,.894,-.082))
put('parka',hip,rotate(15))
put('rucksack',hip,rotate(15))
put('helmet',hip+rotate(15)@V((0,.528,0))+V((0,.12,0)),rotate(4))
for side in [-1,1]:
    right=side>0
    shoulder=hip+rotate(15)@V((side*.191,.414,.001))
    elbow=shoulder+V((side*.105,-.276,-.036))
    hand=elbow+V((side*.055,-.113,.253))
    segment('upperArm',shoulder,elbow,.305,right)
    segment('forearm',elbow,hand,.267,right)
    mitt=put('mitt',hand,rotate(side*9,'Z')@rotate(36),right)
    mitt.scale.x=side
    put('pole',hand,rotate(side*9,'Z')@rotate(36),right)
    top=hip+V((.104*side,0,0))
    knee=V((side*.149,.555,.166))
    ankle=V((side*.164,.19,-.021))
    segment('thigh',top,knee,.411,right)
    segment('shin',knee,ankle,.390,right)
    boot=put('boot',(side*.164,.056,0),other=right)
    boot.scale.x=side
    put('ski',(side*.164,.01,0),other=right)
    put('runner',(2+side*.452,.01,.75),other=right)
put('board',(-.76,.821,0),rotate(-90))
for j in range(38):
    a=j*2*pi/38
    put('tread',(2,.189-.16*cos(a),-.37+.57*min(1,max(-1,2.4*sin(a)))),rotate(a*180/pi),j>0)
scene.render.resolution_x=1440
scene.render.resolution_y=904
scene.render.resolution_percentage=100
scene.render.engine='CYCLES'
scene.cycles.samples=6
scene.cycles.use_denoising=True
scene.world=bpy.data.worlds.new('Alpine sky')
scene.world.use_nodes=True
background=scene.world.node_tree.nodes.get('Background')
background.inputs[0].default_value=(.51,.64,.78,1.)
background.inputs[1].default_value=.94
def aim(obj,target):
    obj.rotation_euler=(V(target)-obj.location).to_track_quat('-Z','Y').to_euler()
light=bpy.data.lights.new('Soft sun','SUN')
light.energy=2.8
light.angle=.24
sun=bpy.data.objects.new('Soft sun',light)
scene.collection.objects.link(sun)
sun.location=(-4,-3,6)
aim(sun,(0,0,0))
camera=bpy.data.objects.new('Overview',bpy.data.cameras.new('Overview'))
scene.collection.objects.link(camera)
scene.camera=camera
camera.location=(-2.33,-6.32,2.54)
aim(camera,(.88,0,.81))
camera.data.lens=54
camera.data.clip_start=.05
scene.render.filepath="//athlete-render.png"
scene.render.image_settings.file_format='PNG'
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(out/'Tools'/'athlete.blend'),compress=True)
if '--preview' in sys.argv:
    scene.render.filepath=str(out/'athlete-front.png')
    bpy.ops.render.render(write_still=True)
    camera.location=(1.03,4.35,1.89)
    aim(camera,(.22,0,.9))
    scene.render.filepath=str(out/'athlete-back.png')
    bpy.ops.render.render(write_still=True)
    camera.location=(-.59,-1.44,1.63)
    aim(camera,(0,-.055,1.464))
    camera.data.lens=72
    scene.render.filepath=str(out/'athlete-portrait.png')
    bpy.ops.render.render(write_still=True)
if '--hands' in sys.argv:
    for item in scene.objects:
        if item.type=='MESH':item.hide_render=True
    for name,p in [('mitt',(.073,0,0)),('mittOpen',(-.08,0,0)),('pole',(.073,0,0))]:
        obj=put(name,p,rotate(20,'Z'))
        obj.hide_render=False
    camera.location=(.58,-.34,.42)
    aim(camera,(0,0,0))
    camera.data.lens=74
    scene.render.filepath=str(out/'athlete-hands.png')
    bpy.ops.render.render(write_still=True)
    camera.location=(-.61,.14,.59)
    aim(camera,(0,0,0))
    scene.render.filepath=str(out/'athlete-palms.png')
    bpy.ops.render.render(write_still=True)

