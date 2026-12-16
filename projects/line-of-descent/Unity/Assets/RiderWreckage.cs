using UnityEngine;
using System.Collections.Generic;
using static UnityEngine.Mathf;

// An impact separates the original equipment into independent rigid bodies.
// Mesh variants retain the damaged surface when the item is picked up again.
public sealed partial class Rider {
    readonly Dictionary<int,Mesh> worn=new Dictionary<int,Mesh>();
    int currentDamage=-1;
    void RepairOrDamage(int gear,float amount) {
        if(gear<=0)return;
        int tier=Clamp(CeilToInt(amount*5),0,5),id=gear*10+tier;
        if(currentDamage==id)return;
        currentDamage=id;
        string key=gear==1?"ski":gear==2?"board":"sled";
        if(!worn.TryGetValue(id,out Mesh mesh)){
            mesh=tier==0?library[key]:DamagedMesh(library[key],gear,tier);
            worn[id]=mesh;
        }
        if(gear==1){
            foreach(var ski in skis)ski.GetComponent<MeshFilter>().sharedMesh=mesh;
        }else (gear==2?board:sled).GetComponent<MeshFilter>().sharedMesh=mesh;
    }
    static Mesh DamagedMesh(Mesh original,int gear,int stage) {
        var g=new Geometry();
        var vertices=original.vertices;
        var colors=original.colors32;
        var normals=original.normals;
        int[] tris=original.triangles;
        float damage=stage*.2f;
        bool engine=gear==3;
        for(int i=0;i<vertices.Length;i++){
            Vector3 p=vertices[i];
            if(engine){
                float crease=1-Ramp(.079f,.36f,(p-new Vector3(-.25f,.522f,.754f)).magnitude);
                float crush=Ramp(.53f,1.1f,p.z);
                p.x+=damage*(.097f*crease+.049f*crush);
                p.y-=damage*(.044f*crease+.138f*crush+.012f*Sin(51*p.z)*crease);
                p.z-=damage*.139f*crush;
            }else{
                float buckle=Ramp(.432f,.884f,p.z);
                float fold=Ramp(.689f,.85f,p.z);
                p.y+=damage*damage*(buckle*.078f-fold*.065f);
                p.x+=damage*(.037f*buckle+.042f*fold);
                p.z-=damage*fold*.049f;
            }
            vertices[i]=p;
            g.Vertex(p,normals[i],colors[i],Vector2.zero);
        }
        g.indices.AddRange(tris);
        // Trace a branching chip and a pair of exposed metal edges inside
        // actual triangles. Each strip lies on the already dented surface.
        var random=new System.Random(gear*143);
        float Rand()=> (float)random.NextDouble();
        int remaining=stage*11;
        for(int k=0;k+2<tris.Length&&remaining>0;k+=3){
            Vector3 a=vertices[tris[k]],b=vertices[tris[k+1]],c=vertices[tris[k+2]];
            Vector3 mid=(a+b+c)/3;
            if(engine?(mid.z<.23f||mid.y<.361f):Abs(mid.z)<.281f)continue;
            Vector3 n=Vector3.Cross(b-a,c-a);
            if(n.sqrMagnitude<.000006f||Rand()>.56f)continue;
            n=n.normalized;
            if(Vector3.Dot(n,normals[tris[k]])<0)n=-n;
            Vector3 begin=Vector3.Lerp(a,b,.12f+Rand()*.29f)+n*.00145f;
            Vector3 end=Vector3.Lerp(c,b,Rand()*.25f)+n*.00145f;
            Vector3 last=begin;
            Vector3 width=Vector3.Cross(n,end-begin).normalized;
            int steps=stage>2?6:3;
            for(int j=1;j<=steps;j++){
                float f=(float)j/steps;
                Vector3 p=Vector3.Lerp(begin,end,f)+width*((Rand()-.5f)*.018f*Sin(PI*f));
                Vector3 edge=width*(.0013f+.0033f*damage);
                g.Quad(last-edge,p-edge,p+edge,last+edge,0x15181f);
                g.Quad(last+edge,p+edge,p+1.5f*edge,last+1.5f*edge,0xded7c7);
                if(j==3&&stage>3)g.Tri(p,last-edge,p+width*.016f+(p-last)*.53f,0x23211f);
                last=p;
            }
            remaining--;
        }
        var result=new Mesh{name=original.name+" · "+stage};
        if(g.pos.Count>65534)result.indexFormat=UnityEngine.Rendering.IndexFormat.UInt32;
        result.SetVertices(g.pos);result.SetNormals(g.norm);
        result.SetColors(g.colors);result.SetTriangles(g.indices,0);
        result.RecalculateBounds();
        result.UploadMeshData(true);
        return result;
    }

    // Each loose item uses its own centre of mass. Contact points are in
    // metres relative to that centre. In particular the runners extend beyond
    // the hood and the snowmobile can land on the handlebar or the track.
    sealed class LooseBody {
        public readonly Transform visual;
        public Vector3 center,velocity,omega;
        public readonly Vector3 offset,size;
        public Quaternion spin;
        public readonly int type;
        readonly float invInertia;
        readonly bool heavy,pole;
        readonly Vector3[] hull;
        readonly Land.Prop[] nearby=new Land.Prop[144];
        float age,still,groundTime;
        bool sleeping;
        Vector3 query;
        int count;
        const float Skin=.003f;
        static readonly Vector3[] chassisPoints={
            new Vector3(-.208f,-.419f,-.918f),new Vector3(.208f,-.419f,-.918f),
            new Vector3(-.214f,-.419f,.226f),new Vector3(.214f,-.419f,.226f),
            new Vector3(0,-.419f,-.38f),
            new Vector3(-.468f,-.418f,.42f),new Vector3(.468f,-.418f,.42f),
            new Vector3(-.468f,-.398f,1.168f),new Vector3(.468f,-.398f,1.168f),
            new Vector3(-.457f,-.221f,1.392f),new Vector3(.457f,-.221f,1.392f),
            new Vector3(-.23f,-.213f,-1.097f),new Vector3(.23f,-.213f,-1.097f),
            new Vector3(-.229f,.105f,-1.011f),new Vector3(.229f,.105f,-1.011f),
            new Vector3(-.337f,.16f,.774f),new Vector3(.337f,.16f,.774f),
            new Vector3(0,.135f,1.092f),new Vector3(0,.229f,-.632f),
            new Vector3(-.385f,.573f,.16f),new Vector3(.385f,.573f,.16f),
            new Vector3(0,.602f,.508f)
        };
        public LooseBody(Transform source,Vector3 start,Vector3 launch,Vector3 torque,int type){
            var clone=Object.Instantiate(source.gameObject);
            clone.name="Отлетевшее снаряжение";
            clone.SetActive(true);
            visual=clone.transform;
            this.type=type;
            pole=type==0;
            heavy=type==3;
            if(!heavy)ShadowsOnly(visual,false);
            size=heavy?new Vector3(.476f,.45f,1.117f):
                 pole?new Vector3(.017f,.623f,.018f):
                 new Vector3(type==1?.059f:.143f,.035f,type==1?.838f:.802f);
            offset=heavy?new Vector3(0,.419f,-.044f):pole?-U*.549f:U*.034f;
            invInertia=heavy?1.72f:pole?5.85f:3.78f;
            spin=source.rotation;
            center=start+spin*offset;query=center+U*30;
            velocity=Vector3.ClampMagnitude(launch,54);
            omega=Vector3.ClampMagnitude(torque,16);
            visual.SetPositionAndRotation(start,spin);
            if(heavy)hull=chassisPoints;
            else if(pole)hull=new[]{U*.63f,-U*.628f,-U*.55f,Vector3.zero};
            else {
                var x=R*size.x;
                hull=new[]{
                    x-U*.03f-F*.632f,-x-U*.03f-F*.632f,
                    x-U*.03f+F*.617f,-x-U*.03f+F*.617f,
                    x-U*.03f,-x-U*.03f,F*size.z+U*.044f,-F*size.z+U*.026f,
                    x+U*.057f+F*.216f,-x+U*.057f+F*.216f,
                    x+U*.057f-F*.167f,-x+U*.057f-F*.167f
                };
            }
        }
        public void Restore(Vector3 at,Quaternion rotation){
            center=at;
            spin=rotation.normalized;
            velocity=omega=Vector3.zero;
            // An autosave may catch an airborne vehicle. Preserve its pose,
            // but put it to sleep only when its lowest point is supported.
            Refresh();
            float clearance=float.PositiveInfinity;
            bool outside=Land.Inside(at)<=0;
            for(int j=0;j<hull.Length;j++){
                var q=at+spin*hull[j];
                float bed=Land.Bed(q);
                if(outside)for(int k=0;k<count;k++){
                    var pr=nearby[k];
                    if(pr.kind!=0)bed=Max(bed,Stonefield.HeightAt(pr,q));
                }
                clearance=Min(clearance,q.y-bed-(pole?.017f:0));
            }
            sleeping=Abs(clearance)<.036f;
            Present();
        }
        public void Present(){visual.SetPositionAndRotation(center-spin*offset,spin);}
        void Refresh(){
            if((center-query).sqrMagnitude<6.25f)return;
            query=center;
            count=Land.GetProps(center.x,center.z,14f,nearby,nearby.Length);
        }
        // The effective mass includes the moment arm. Only an approaching
        // contact can add a normal impulse, so overlap alone cannot launch
        // the vehicle. Tangential impulse is limited by the normal impulse.
        void Impulse(Vector3 arm,Vector3 n,float restitution,float friction){
            var at=velocity+Vector3.Cross(omega,arm);
            float vn=Vector3.Dot(at,n);
            if(vn>=0)return;
            Vector3 lever=Vector3.Cross(arm,n);
            float bounce=vn< -1.63f?restitution:0;
            float j=-(1+bounce)*vn/(1+invInertia*lever.sqrMagnitude);
            velocity+=n*j;
            omega+=lever*(j*invInertia);
            at=velocity+Vector3.Cross(omega,arm);
            Vector3 tangent=at-n*Vector3.Dot(at,n);
            float speed=tangent.magnitude;
            if(speed>.0001f){
                tangent/=speed;
                lever=Vector3.Cross(arm,tangent);
                float resistance=Min(j*friction,speed/(1+invInertia*lever.sqrMagnitude));
                velocity-=tangent*resistance;
                omega-=lever*(resistance*invInertia);
            }
            omega=Vector3.ClampMagnitude(omega,heavy?10:18);
        }
        // Closest point on a projected segment to a vertical tree trunk.
        // Probing just the centre misses glancing strikes with the ski tips.
        void Tree(Land.Prop tree) {
            var axis=spin*(pole?U*size.y:F*size.z);
            Vector3 delta=center-tree.pos;
            float len=axis.x*axis.x+axis.z*axis.z;
            float t=len<.00001f?0:Clamp(-(axis.x*delta.x+axis.z*delta.z)/len,-1,1);
            var arm=axis*t;
            var point=delta+arm;
            float radius=heavy?.487f:pole?.025f:size.x;
            if(point.y>tree.scale*8+radius||point.y< -1.52f*tree.scale-radius)return;
            point.y=0;
            float total=tree.radius+radius;
            if(point.sqrMagnitude>=total*total)return;
            float dist=point.magnitude;
            var n=dist>.0001f?point/dist:Vector3.ProjectOnPlane(delta,U).normalized;
            if(n.sqrMagnitude<.5f)n=R;
            center+=n*Min(total-dist+Skin,.155f);
            Impulse(arm-n*radius,n,heavy?.113f:.19f,.29f);
        }
        static bool Wall(Vector3 q,bool camp,bool cave){
            // Blocked expects a point 0.9 m below the player's centre.
            return camp&&Scenery.Hits(q)||cave&&Land.Blocked(q.x,q.y-.898f,q.z)!=0;
        }
        void Walls(Vector3 previous,Quaternion rotation,bool camp,bool cave){
            var axis=pole?U*size.y:F*size.z;
            // Test the long axis and both sides. Camp collision includes the
            // hut, tent walls, lamps, stoves and the decorated tree.
            int samples=heavy?15:5;
            for(int j=0;j<samples;j++){
                var local=axis*((j%5-2)*.5f);
                if(j>=5)local+=R*(j<10?.285f:-.285f);
                var arm=spin*local;
                var wp=center+arm;
                if(!Wall(wp,camp,cave))continue;
                var old=previous+rotation*local;
                var move=wp-old;
                Vector3 n=Vector3.zero;
                if(cave&&wp.y>=Land.Roof(wp.x,wp.z)-.008f)n=-U;
                else{
                    // Estimate a horizontal outward normal from clear samples
                    // around the blocked probe. A closer sample wins at doors.
                    for(int k=0;k<3&&n.sqrMagnitude<.001f;k++){
                        float d=k==0?.045f:k==1?.19f:.53f;
                        if(!Wall(wp+R*d,camp,cave))n+=R;
                        if(!Wall(wp-R*d,camp,cave))n-=R;
                        if(!Wall(wp+F*d,camp,cave))n+=F;
                        if(!Wall(wp-F*d,camp,cave))n-=F;
                    }
                    if(n.sqrMagnitude<.001f)n=Vector3.ProjectOnPlane(-move,U);
                    if(n.sqrMagnitude<.00000001f)n=Vector3.ProjectOnPlane(-arm,U);
                    if(n.sqrMagnitude<.00000001f)continue;
                    n.Normalize();
                }
                float push=Max(0,-Vector3.Dot(move,n));
                if(push<.0005f&&Vector3.Dot(move,n)>0)continue;
                center+=n*Min(.14f,push+Skin);
                Impulse(arm,n,.115f,.39f);
            }
        }
        struct Support {
            public Vector3 arm;
            public float depth;
            public bool stone;
            public Land.Prop prop;
        }
        static Vector3 RockNormal(Land.Prop rock,Vector3 q){
            float e=Clamp(rock.scale*.043f,.035f,.116f);
            float lo=Stonefield.HeightAt(rock,q-R*e),hi=Stonefield.HeightAt(rock,q+R*e);
            float back=Stonefield.HeightAt(rock,q-F*e),front=Stonefield.HeightAt(rock,q+F*e);
            if(float.IsInfinity(lo+hi+back+front)){
                var outwards=q-rock.pos;
                outwards.y=0;
                return outwards.sqrMagnitude>.00001f?outwards.normalized:U;
            }
            return new Vector3(lo-hi,2*e,back-front).normalized;
        }
        void Stone(Land.Prop rock,Vector3 previous,Quaternion rotation,ref Support floor){
            // HeightAt is the rasterized silhouette of the actual stone mesh.
            // Never snap over a tall rock just because one probe entered its
            // footprint: a side impact resolves in the horizontal plane.
            float best=0;
            Vector3 side=Vector3.zero,contact=Vector3.zero;
            for(int j=0;j<hull.Length;j++){
                var arm=spin*hull[j];
                var q=center+arm;
                float h=Stonefield.HeightAt(rock,q);
                float depth=h-q.y+(pole?.017f:0);
                if(depth< -Skin)continue;
                var old=previous+rotation*hull[j];
                var displacement=q-old;
                var n=RockNormal(rock,q);
                if((n.y>.4f&&depth<.155f&&old.y>h-.09f)||(old.y>=h-.008f&&displacement.y<0)){
                    if(depth>floor.depth){
                        floor.depth=depth;floor.arm=arm;
                        floor.stone=true;floor.prop=rock;
                    }
                    continue;
                }
                n.y=0;
                if(n.sqrMagnitude<.001f)n=Vector3.ProjectOnPlane(q-rock.pos,U);
                if(n.sqrMagnitude<.001f)n=Vector3.ProjectOnPlane(-displacement,U);
                if(n.sqrMagnitude<.0000001f)continue;
                n.Normalize();
                float incoming=-Vector3.Dot(displacement,n);
                if(incoming<=0&&Stonefield.HeightAt(rock,old)<=old.y+Skin){
                    var travel=Vector3.ProjectOnPlane(displacement,U);
                    if(travel.sqrMagnitude>.0000004f){
                        incoming=travel.magnitude;
                        n=-travel/incoming;
                    }
                }
                float push=Max(0,incoming)+Min(.038f,Max(0,depth)*.18f);
                if(push>best){best=push;side=n;contact=arm;}
            }
            if(best>0){
                center+=side*Min(.158f,best+Skin);
                Impulse(contact,side,.14f,.41f);
            }
        }
        void Settle(Vector3 n,float dt,bool stone){
            groundTime+=dt;
            float speed=velocity.magnitude;
            bool ice=!stone&&Land.SurfaceAt(center.x,center.z)==3;
            float drag=heavy?.65f:pole?.47f:.402f;
            if(stone)drag=.79f;
            else if(ice)drag*=.44f;
            // Brake with the track, ski edges or basket. A ploughing item
            // digs into the snow while in sustained contact with the slope.
            float purchase=SmoothStep(0,1,InverseLerp(.6f,3.4f,groundTime));
            float slope=Sqrt(Max(0,1-n.y*n.y));
            float brake=9.81f*(drag*n.y+purchase*slope*Clamp01(n.y*2))+.167f*speed+.009f*speed*speed;
            Vector3 tangent=Vector3.ProjectOnPlane(velocity,n);
            velocity-=Vector3.ClampMagnitude(tangent,brake*dt);
            omega*=Exp(-dt*(heavy?4.65f:5.1f));
            if(omega.sqrMagnitude<10&&speed<7&&age>.22f){
                var up=spin*U;
                var target=pole?Vector3.ProjectOnPlane(up,n).normalized:(Vector3.Dot(up,n)<0?-n:n);
                if(target.sqrMagnitude<.01f)target=Vector3.ProjectOnPlane(spin*F,n).normalized;
                if(target.sqrMagnitude>.01f)
                    spin=Quaternion.Slerp(spin,Quaternion.FromToRotation(up,target)*spin,1-Exp(-dt*5.4f));
            }
            if(velocity.sqrMagnitude<.044f&&omega.sqrMagnitude<.12f&&n.y>.39f)still+=dt;
            else still=0;
            if(still>.4f){
                sleeping=true;
                velocity=omega=Vector3.zero;
            }
        }
        void Tick(float dt){
            age+=dt;
            var previous=center;
            var rotation=spin;
            velocity+=(Physics.gravity-velocity*(heavy?.087f:.154f))*dt;
            velocity=Vector3.ClampMagnitude(velocity,64);
            if(omega.sqrMagnitude>.0000001f)
                spin=(Quaternion.AngleAxis(omega.magnitude*dt*Rad2Deg,omega)*spin).normalized;
            center+=velocity*dt;
            Refresh();
            bool camp=Land.Id!=5&&(center-Land.Camp).sqrMagnitude<1156;
            bool cave=Abs(center.x-Land.Door.x)<30&&center.z<Land.Door.z+3&&center.y<Land.Door.y+12;
            if(camp||cave)Walls(previous,rotation,camp,cave);

            var floor=new Support{depth=float.NegativeInfinity};
            int nearbyCount=cave&&Land.Inside(center)>0?0:count;
            for(int i=0;i<nearbyCount;i++){
                var rock=nearby[i];
                Vector3 d=center-rock.pos;
                float r=(rock.kind==0?rock.radius:rock.scale*1.65f)+(heavy?1.55f:1.02f);
                if(d.x*d.x+d.z*d.z>r*r||d.y< -1.52f*rock.scale-1.55f)continue;
                if(rock.kind==0)Tree(rock);
                else if(d.y<rock.scale*3f+1.6f)Stone(rock,previous,rotation,ref floor);
            }
            float ceiling=0;
            Vector3 top=Vector3.zero;
            for(int j=0;j<hull.Length;j++){
                var arm=spin*hull[j];
                var q=center+arm;
                if(cave){
                    float over=q.y-Land.Roof(q.x,q.z);
                    if(over>ceiling){ceiling=over;top=arm;}
                    if(Land.Blocked(q.x,q.y-.898f,q.z)!=0&&over<0){
                        // An end of the hull can enter the rock outside the
                        // cave footprint, where Bed returns the summit above.
                        var old=previous+rotation*hull[j];
                        var shift=Vector3.ProjectOnPlane(old-q,U);
                        if(shift.sqrMagnitude>.000001f){
                            center+=Vector3.ClampMagnitude(shift,.12f);
                            Impulse(arm,shift.normalized,.12f,.32f);
                        }
                        continue;
                    }
                }
                float depth=Land.Bed(q)-q.y+(pole?.017f:0);
                if(depth>floor.depth){
                    floor.arm=arm;floor.depth=depth;floor.stone=false;
                }
            }
            if(ceiling>0){
                center-=U*Min(ceiling+Skin,.16f);
                Impulse(top,-U,.126f,.34f);
            }
            if(floor.depth>=-Skin){
                var at=center+floor.arm;
                var n=floor.stone?RockNormal(floor.prop,at):Land.Normal(at,.191f);
                if(floor.stone&&n.y<.45f)n=U;
                if(n.sqrMagnitude<.5f)n=U;
                // Bed is a vertical height, so its conversion to separation
                // along the surface normal is multiplication by normal.y.
                center+=n*Clamp((floor.depth+Skin*.45f)*n.y,0,.165f);
                Impulse(floor.arm,n,age<1.3f?(heavy?.135f:.236f):.06f,.16f);
                float vn=Vector3.Dot(velocity,n);
                if(vn<0)velocity-=n*vn;
                Settle(n,dt,floor.stone);
            }else{
                still=0;
                groundTime=Max(0,groundTime-dt*.43f);
                omega*=Exp(-dt*.28f);
            }
            // Invalid transforms must never leak into a player collision.
            if(!(center.sqrMagnitude<1e12f&&velocity.sqrMagnitude<1e5f&&omega.sqrMagnitude<1e5f&&
                 Quaternion.Dot(spin,spin)>.95f)){
                center=previous;spin=rotation;
                velocity=omega=Vector3.zero;
                still=0;
            }
        }
        public void Step(float dt){
            if(sleeping||dt<=0)return;
            float reach=heavy?1.49f:pole?.651f:.871f;
            int steps=Clamp(CeilToInt((velocity.magnitude+reach*omega.magnitude)*dt/.115f),1,8);
            for(int k=0;k<steps&&!sleeping;k++)Tick(dt/steps);
        }
    }

    readonly LooseBody[] debris=new LooseBody[4];
    int wreckCount;
    float wreckTime;
    bool burning;
    readonly Geometry sparks=new Geometry(),splinters=new Geometry();
    MeshFilter plume,fragments;
    Material smoke;
    struct Chip {
        public Vector3 position,velocity,axis,side;
        public float spin,life;
        public int color;
    }
    readonly Chip[] chips=new Chip[33];
    void ClearWreckage() {
        for(int i=0;i<wreckCount;i++){
            Object.Destroy(debris[i].visual.gameObject);
            debris[i]=null;
        }
        if(plume)plume.gameObject.SetActive(false);
        if(fragments)fragments.gameObject.SetActive(false);
        wreckCount=0;burning=false;wreckTime=0;
    }
    void PublishWreckage(Movement p) {
        int index=0;
        for(int i=0;i<wreckCount;i++){
            var b=debris[i];
            if(b.type==0)continue;
            p.SetLoose(index++,b.center,b.spin,b.size,b.velocity);
        }
    }
    // Called before Movement.Step at 120 Hz. This deliberately does not
    // touch any render transforms: catch-up ticks share a single presentation.
    public void AdvanceWreckage(Movement p,float dt) {
        if(wreckCount==0||p==null||p!=frame||!p.unloaded||p.crashSerial!=crashId||
           p.relocationId!=relocation||region!=Land.Id)return;
        if(dt>0&&dt<=.1f){
            int ticks=Clamp(CeilToInt(dt*120f-.00001f),1,12);
            float tick=dt/ticks;
            for(int k=0;k<ticks;k++)
                for(int j=0;j<wreckCount;j++)debris[j].Step(tick);
        }
        PublishWreckage(p);
    }
    // Restore a saved resting pose after the pedestrian's first Prepare +
    // Pose, when all source meshes are available but their objects are hidden.
    public void RestoreLoose(Movement p,Vector3 center,Quaternion rotation) {
        if(p==null||!p.unloaded||p.crashGear<1||p.crashGear>3||!(center.sqrMagnitude<1e12f))return;
        float norm=Quaternion.Dot(rotation,rotation);
        rotation=norm>.001f&&norm<1e5f?rotation.normalized:Quaternion.identity;
        frame=p;
        region=Land.Id;
        relocation=p.relocationId;
        crashId=p.crashSerial;
        int gear=p.crashGear;
        ClearWreckage();
        RepairOrDamage(gear,p.damage[gear]);
        void Restore(Transform source,int type,Vector3 position,Quaternion orientation) {
            var item=new LooseBody(source,position,Vector3.zero,Vector3.zero,type);
            item.Restore(position,orientation);
            debris[wreckCount++]=item;
        }
        if(gear==Movement.Sled){
            // A freshly loaded game may never have animated the chassis.
            // Seed its child transforms before copying the inactive assembly.
            Vehicle(true,0,0);
            Restore(chassis,3,center,rotation);
            Vehicle(false,0,0);
        }else if(gear==Movement.Board)Restore(board,2,center,rotation);
        else {
            for(int j=0;j<2;j++){
                var beside=center+rotation*R*(j*.19f);
                Restore(skis[j],1,beside,rotation);
                var poleAt=beside+rotation*(R*(j==0?-.126f:.126f)-U*.008f);
                Restore(poles[j],0,poleAt,rotation*Quaternion.AngleAxis(90,R));
            }
        }
        wreckTime=4f;
        PublishWreckage(p);
    }
    void StartWreckage(Movement p,Quaternion slope,float side,Vector3 normal,float hit){
        // A subsequent slip while chasing the item must leave the original
        // object, its momentum and its recovery handle intact.
        if(p.gear==Movement.Walk&&p.HasLoose&&wreckCount>0){
            PublishWreckage(p);
            return;
        }
        int gear=p.crashGear;
        if(gear==0)return;
        ClearWreckage();
        RepairOrDamage(gear,p.damage[gear]);
        var approach=p.crashVelocity;
        var v=Vector3.ProjectOnPlane(approach,normal);
        var right=slope*R;
        var baseSpeed=v*.72f+normal*Min(6.7f,.231f*hit)+U*(gear==3?.61f:1.04f);
        float force=Clamp01(Max(hit,approach.magnitude)/32);
        void Throw(Transform source,int type,float s){
            var start=p.crashOrigin+(source.position-root.position);
            Vector3 impulse=right*(type==3?-side*3.18f:type==2?-side*3.19f:s*(type==0?3.9f:2.82f));
            var speed=baseSpeed+impulse*(.44f+.77f*force);
            Vector3 spin=slope*new Vector3(1.37f+s*.4f,1.67f*s,3.98f*s);
            if(type==0)speed+=U*1.21f;
            if(type==1)spin+=slope*U*s*1.117f;
            spin*=type==3?.79f:.65f+force;
            debris[wreckCount++]=new LooseBody(source,start,speed,spin,type);
        }
        if(gear==1)for(int i=0;i<2;i++){Throw(skis[i],1,2*i-1);Throw(poles[i],0,2*i-1);}
        if(gear==2)Throw(board,2,side);
        if(gear==3)Throw(chassis,3,side);
        burning=gear==Movement.Sled&&p.crashObstacle&&p.Critical(gear);
        PublishWreckage(p);
        var rng=new System.Random(p.crashSerial+70);
        float Rand()=> (float)rng.NextDouble();
        for(int j=0;j<chips.Length;j++){
            ref var c=ref chips[j];
            c.position=p.crashOrigin+U*(gear==3?.72f:.13f);
            c.velocity=baseSpeed*.51f+new Vector3(Rand()*10-5,1.7f+Rand()*5.6f,Rand()*9-4.5f);
            c.axis=new Vector3(Rand()-.5f,Rand(),Rand()-.5f).normalized;
            c.side=Vector3.Cross(c.axis,U).normalized;
            c.spin=3+Rand()*12;
            c.life=j<7+force*24?.84f+Rand()*1.34f:0;
            c.color=j%4==0?0xff651f:j%4==1?0x363741:j%4==2?0xa9bbc4:0x1f3842;
        }
    }

    void MoveWreckage(Vector3 rider,float dt) {
        if(wreckCount==0)return;
        for(int i=0;i<wreckCount;i++)debris[i].Present();
        if(wreckTime>=4f)return;
        wreckTime+=dt;
        for(int j=0;j<chips.Length;j++){
            ref var c=ref chips[j];
            if(wreckTime>c.life)continue;
            c.velocity+=Physics.gravity*dt;
            c.position+=c.velocity*dt;
            float ground=Land.Bed(c.position);
            if(c.position.y<ground){
                c.position.y=ground+.016f;
                c.velocity=new Vector3(c.velocity.x*.65f,Abs(c.velocity.y)*.27f,c.velocity.z*.65f);
            }
            float r=.012f+.017f*(j%3);
            float a=c.spin*wreckTime;
            Vector3 l=(c.axis*Sin(a)+c.side*Cos(a))*r;
            Vector3 w=Vector3.Cross(c.side,c.axis)*r*.49f;
            splinters.Tri(c.position+l,c.position-w-l,c.position+w-l,c.color);
            splinters.Tri(c.position+l,c.position-w-l,c.position+c.axis*r,c.color);
        }
        if(splinters.pos.Count>0){
            fragments=splinters.Apply(fragments,"Осколки обшивки",false);
            fragments.gameObject.SetActive(true);
        }else if(fragments)fragments.gameObject.SetActive(false);
        if(!burning||wreckTime>3.64f) {
            if(plume)plume.gameObject.SetActive(false);
            return;
        }
        var camera=Camera.main;
        if(!camera)return;
        var sledBody=debris[0];
        var flame=sledBody.center+sledBody.spin*new Vector3(-.13f,.209f,.706f);
        flame.y=Max(flame.y,Land.Bed(flame)+.26f);
        float fade=1-Ramp(1.37f,3.61f,wreckTime);
        var cw=camera.transform.right;var ch=camera.transform.up;
        void Puff(Vector3 point,float radius,float height,int color,int shape,float opacity){
            int k=sparks.pos.Count;
            float offset=4*shape;
            Color32 tint=Geometry.Tint(color,(int)(255*Clamp01(opacity)));
            var x=cw*radius;var y=ch*height;
            sparks.Vertex(point-x-y,U,tint,new Vector2(offset-1,-1));
            sparks.Vertex(point+x-y,U,tint,new Vector2(offset+1,-1));
            sparks.Vertex(point+x+y,U,tint,new Vector2(offset+1,1));
            sparks.Vertex(point-x+y,U,tint,new Vector2(offset-1,1));
            sparks.Face(k,k+1,k+2);sparks.Face(k,k+2,k+3);
        }
        for(int i=0;i<32;i++){
            float t=Repeat(wreckTime*.71f+i/32f,1);
            float r=.21f+t*.84f;
            var q=flame+U*(t*2.7f)+R*(t*t*.87f)+cw*(Sin(i*13.72f)*t*.42f);
            Puff(q,r,r*1.51f,0x4e5056,1,(1-t)*.37f*fade);
        }
        for(int i=0;i<14;i++){
            float a=i*2.36f;
            float r=.11f+.15f*Abs(Sin(a+wreckTime*11));
            float height=(.35f+.34f*Cos(a+2.6f)+.23f*Sin(16*wreckTime+a))*fade;
            if(height<.05f)continue;
            Vector3 q=flame+R*(.22f*Cos(a))+F*(.22f*Sin(a))+U*height*.9f;
            Puff(q,r,height,i%2==0?0xff9312:0xff4c0d,7,fade);
        }
        float flash=1-Ramp(.04f,.47f,wreckTime);
        Puff(flame,1.33f,1.48f,0xff963a,1,.41f*fade);
        Puff(flame,1.72f,1.72f,0xffdd85,1,.94f*flash);
        plume=sparks.Apply(plume,"Вспышка и дым",false);
        if(!smoke){
            smoke=new Material(Resources.Load<Shader>("Drift"));
            plume.GetComponent<MeshRenderer>().sharedMaterial=smoke;
        }
        plume.gameObject.SetActive(true);
    }
}
