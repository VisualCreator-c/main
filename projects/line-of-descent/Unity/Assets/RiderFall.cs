using UnityEngine;
using static UnityEngine.Mathf;

// Position based dynamics in the moving reference frame of the gameplay
// collision body. All joint offsets stay near zero even at 8849 m elevation.
public sealed partial class Rider {
    Movement frame;
    readonly BodySim doll=new BodySim();
    int crashId=-1,region=-1,relocation=-1;
    bool ragdoll;
    float balanceTick,glideLean,skid;
    bool openGloves,exceptionalFlight,heldFlight,frozen;
    Vector3 riderOffset,sledOffset;
    Quaternion riderRotation,sledRotation;

    public void Prepare(Movement p,float dt) {
        if(p!=frame||Land.Id!=region||relocation!=p.relocationId) {
            ClearWreckage();
            ragdoll=false;
            crashId=-1;
            heldFlight=frozen=exceptionalFlight=false;
            reconnect=0;
            previousGear=-1;
            region=Land.Id;
            relocation=p.relocationId;
        }
        frame=p;
        if(p.fallen<=0) {
            ragdoll=false;
            if(p.gear!=0&&wreckCount>0)ClearWreckage();
        }
        if(wreckCount>0&&dt>0)MoveWreckage(p.pos,Min(.1f,dt));
        RepairOrDamage(p.gear,p.gearDamage);
    }
    void Gloves(bool open) {
        if(open==openGloves)return;
        if(!library.TryGetValue(open?"mittOpen":"mitt",out var mitt))return;
        openGloves=open;
        for(int i=0;i<2;i++)gloves[i].GetComponent<MeshFilter>().sharedMesh=mitt;
    }

    bool FallPose(Vector3 position,Quaternion slopeRotation,float dt) {
        var p=frame;
        if(p==null||p.fallen<=0)return false;
        bool initial=!ragdoll||p.crashSerial!=crashId;
        if(initial) {
            heldFlight=frozen=exceptionalFlight=false;
            reconnect=0;
            // If a teleport or a new vehicle and collision occurred between
            // rendered frames, seed all the joints from the correct stance.
            if(previousGear!=p.gear||(p.crashOrigin-lastPosition).sqrMagnitude>6.25f)
                Pose(p.crashOrigin,slopeRotation,p.gear,p.carry,p.crashVelocity.magnitude,0,0,0,false,0,0,0,0,0,false,0);
            crashId=p.crashSerial;
            ragdoll=true;
            Vector3 axis=p.crashNormal.sqrMagnitude>.02f?p.crashNormal.normalized:U;
            var approach=p.crashVelocity;
            float hit=Max(0,-Vector3.Dot(approach,axis));
            var right=slopeRotation*R;
            float side=DotSign(right,p.velocity,crashId);
            doll.Drop(this,p,slopeRotation,axis,hit,side);
            StartWreckage(p,slopeRotation,side,axis,hit);
        }
        // Follow elapsed simulation time, including slow motion and pause.
        doll.Integrate(p);
        Enable(chassis,false);Enable(board,false);
        for(int i=0;i<2;i++){Enable(skis[i],false);Enable(poles[i],false);}
        ShadowsOnly(helmet,false);ShadowsOnly(pack,false);ShadowsOnly(jacket,false);
        Gloves(true);
        // Evaluate the real standing pose as the recovery destination. The
        // final frame uses the same breathing, planted feet and IK as walking.
        Quaternion standing=Quaternion.identity;
        if(p.fallen>.815f) {
            Vector3 n=Vector3.RotateTowards(U,p.normal,p.sliding?.13f:.045f,0);
            Vector3 direction=p.Direction;
            direction.y=-(direction.x*n.x+direction.z*n.z)/Max(.25f,n.y);
            standing=Quaternion.LookRotation(direction,n);
            Pose(position,standing,0,0,0,0,0,0,false,0,0,0,0,0,false,dt);
        } else {
            previousGear=-1;
            lastPosition=position;lastFacing=slopeRotation*F;
        }
        if(p.fallen<.993f)doll.Apply(this,p,standing);
        return true;
    }
    static float DotSign(Vector3 right,Vector3 velocity,int seed) {
        float x=Vector3.Dot(right,velocity);
        return Abs(x)>.2f?Sign(x):(seed%2==0?1:-1);
    }

    sealed class BodySim {
        const int Hip=0,Chest=1,Skull=2,Sockets=3,Shoulders=5,Elbows=7,
                  Wrists=9,Knees=11,Ankles=13,Toes=15,Pack=17,Count=18;
        readonly Vector3[] now=new Vector3[Count],old=new Vector3[Count];
        readonly float[] radius={.158f,.156f,.149f,.11f,.11f,.096f,.096f,
            .071f,.071f,.06f,.06f,.094f,.094f,.102f,.102f,.064f,.064f,.104f};
        // Inverse masses. Momentum in the torso is distributed to the lighter
        // limbs using the same mass ratios on every projection.
        readonly float[] weight={.16f,.2f,.41f,.4f,.4f,.47f,.47f,.84f,.84f,
            1.4f,1.4f,.58f,.58f,.72f,.72f,1.1f,1.1f,.44f};
        readonly float[] levels=new float[Count];
        readonly Vector3[] endOffsets=new Vector3[2],handsStart=new Vector3[2];
        readonly Vector3[] socketsStart=new Vector3[2];
        readonly Quaternion[] bootStart=new Quaternion[2],handTurn=new Quaternion[2];
        readonly Vector3[] kneePole=new Vector3[2],armPole=new Vector3[2];
        float shown;
        readonly Land.Prop[] nearby=new Land.Prop[60];
        int nProps;
        Vector3 reference,query,baseVelocity;
        Quaternion startTorso,startGaze,body,surface;
        float seconds,handed,forceScale,sourceHeight,simTime;
        const float h=1f/100;

        public void Drop(Rider a,Movement p,Quaternion slope,Vector3 normal,float hit,float side) {
            reference=p.crashOrigin;query=reference+U*30;
            shown=simTime=seconds=0;
            baseVelocity=p.velocity;
            handed=side;
            forceScale=Clamp01((p.crashVelocity.magnitude+hit-8)*.026f);
            startTorso=body=a.jacket.rotation;
            startGaze=a.helmet.rotation;
            Vector3 n=p.supportOffset>.01f?U:Land.Normal(reference,.55f);
            surface=GroundFrame(p.Direction,n);
            // Retain the takeoff pivot when a crash interrupts a trick.
            Vector3 center=a.lastPosition, pelvis=a.jacket.position-center;
            sourceHeight=Clamp(Vector3.Dot(n,pelvis),.51f,1.08f);
            now[Hip]=pelvis;now[Skull]=a.helmet.position-center;
            now[Chest]=pelvis+a.jacket.up*.414f;
            now[Pack]=pelvis+a.pack.rotation*new Vector3(0,.204f,-.218f);

            for(int i=0;i<2;i++){
                now[Sockets+i]=a.thighs[i].position-center;
                now[Shoulders+i]=a.arms[i].position-center;
                now[Elbows+i]=a.sleeves[i].position-center;
                now[Wrists+i]=a.gloves[i].position-center;
                now[Knees+i]=a.shins[i].position-center;
                now[Ankles+i]=a.boots[i].TransformPoint(new Vector3(0,.135f,-.016f))-center;
                now[Toes+i]=a.boots[i].TransformPoint(new Vector3(0,.073f,.15f))-center;
                endOffsets[i]=now[Ankles+i];
                handsStart[i]=now[Wrists+i];
                socketsStart[i]=now[Sockets+i];
                bootStart[i]=a.boots[i].rotation;handTurn[i]=a.gloves[i].rotation;
                kneePole[i]=now[Knees+i]-(now[Sockets+i]+now[Ankles+i])*.5f;
                armPole[i]=now[Elbows+i]-(now[Shoulders+i]+now[Wrists+i])*.5f;
            }
            // One finite angular impulse at release. The major acceleration
            // has already been applied to the moving collision capsule.
            Vector3 tangent=Vector3.ProjectOnPlane(p.crashVelocity,n);
            if(tangent.sqrMagnitude<.1f)tangent=surface*F;
            float strength=1.5f+2.25f*forceScale;
            Vector3 spin=Vector3.Cross(n,tangent.normalized)*strength-side*(surface*F)*(1.6f+.44f*strength);
            Vector3 kick=Vector3.ProjectOnPlane(normal,n)*Min(.5f,hit*.033f)+surface*R*side*(p.gear==3?1.26f:.68f);
            for(int i=0;i<Count;i++) {
                Vector3 v=kick+Vector3.Cross(spin,now[i]-pelvis-U*.097f);
                if(i==Skull||i==Chest)v+=tangent.normalized*Min(.79f,hit*.04f);
                if(i==Wrists||i==Wrists+1)v+=surface*F*1.72f;
                if(i==Ankles||i==Ankles+1)v-=tangent.normalized*.86f;
                old[i]=now[i]-v*h;
            }
        }
        static Quaternion GroundFrame(Vector3 heading,Vector3 n) {
            Vector3 f=Vector3.ProjectOnPlane(heading,n);
            if(f.sqrMagnitude<.0001f)f=Vector3.Cross(R,n);
            return Quaternion.LookRotation(f,n);
        }
        void Link(int i,int j,float min,float max,float stiffness=1) {
            Vector3 d=now[j]-now[i];
            float len=d.magnitude;
            if(len<.00001f||(len>=min&&len<=max))return;
            d*=stiffness*(1-Clamp(len,min,max)/len)/(weight[i]+weight[j]);
            now[i]+=d*weight[i];now[j]-=d*weight[j];
        }
        void Span(int i,int j,float d) { Link(i,j,d,d); }
        void ProjectJoints() {
            Span(Hip,Chest,.414f);
            Span(Sockets,Sockets+1,.204f);
            Span(Shoulders,Shoulders+1,.382f);
            Span(Chest,Skull,.23f);
            Link(Hip,Skull,.611f,.653f);
            Span(Hip,Pack,.30f);Span(Chest,Pack,.30f);
            Link(Skull,Pack,.436f,.574f);
            for(int s=0;s<2;s++) {
                int hip=Sockets+s,arm=Shoulders+s,elbow=Elbows+s,hand=Wrists+s;
                int knee=Knees+s,foot=Ankles+s,toe=Toes+s;
                Span(Hip,hip,.102f);Span(Chest,arm,.191f);
                Span(Hip,arm,.456f);Span(Chest,hip,.426f);
                Span(hip,arm,.424f);Span(hip,Shoulders+1-s,.507f);
                Span(hip,Pack,.317f);Span(arm,Pack,.357f);
                Link(arm,Skull,.243f,.363f);
                Span(arm,elbow,.303f);Span(elbow,hand,.293f);
                Span(hip,knee,.421f);Span(knee,foot,.404f);
                Span(foot,toe,.177f);
                // Joint limits, including a stop against hyperextension.
                Link(arm,hand,.167f,.589f);
                Link(hip,foot,.239f,.819f);
                Link(knee,toe,.382f,.552f);
                Link(knee,Chest,.49f,.897f);
                Link(hand,Skull,.204f,1.12f);
                Link(hand,Hip,.219f,1.22f);
                Link(elbow,Chest,.212f,.517f);
                Link(elbow,Skull,.208f,.692f);
                Link(elbow,Pack,.184f,.635f);
                Link(foot,Hip,.236f,.948f);
                Link(foot,Chest,.368f,1.356f);
                Link(hand,Chest,.197f,.8f);
                Link(hand,knee,.151f,1.67f);
            }
            Link(Knees,Knees+1,.167f,.702f);
            Link(Ankles,Ankles+1,.168f,1.097f);
            Link(Elbows,Elbows+1,.21f,1.01f);
            Link(Wrists,Wrists+1,.115f,1.602f);
        }
        void Obstacle(int i,Vector3 target) {
            for(int q=0;q<nProps;q++){
                var pr=nearby[q];
                var d=target+now[i]-pr.pos;
                if(d.y>(pr.kind==0?8:pr.kind==1?1.12f:2.18f)*pr.scale||d.y< -1.5f*pr.scale-.16f)continue;
                float r=radius[i]+pr.radius*(pr.kind>=2?Lerp(1,.51f,Clamp01(d.y/pr.scale*.47f)):1);
                d.y=0;
                if(d.sqrMagnitude>=r*r||d.sqrMagnitude<.00001f)continue;
                now[i]+=d.normalized*Min(.135f,r-d.magnitude);
            }
        }
        // A cone constraint permits the physical torso to roll onto the
        // shoulder, then prevents continued head-over-heels rotation. During
        // a long slide the body stays on the hip, with the head uphill.
        Quaternion SupportCone(float t) {
            float s=handed;
            Quaternion braced=surface*Rot(31+8*forceScale,6*s,-s*31);
            Quaternion side=surface*Rot(8,-21*s,-s*(70+5*forceScale));
            Quaternion back=surface*Rot(-67,-12*s,-s*(25+11*forceScale));
            Quaternion pose=Quaternion.Slerp(startTorso,braced,Ramp(0,.255f,t));
            pose=Quaternion.Slerp(pose,side,Ramp(.124f,.405f,t));
            return Quaternion.Slerp(pose,back,Ramp(.36f,.828f,t));
        }
        void ProjectCore(Quaternion target,Vector3 n,float t,float step) {
            Vector3 axis=(now[Chest]-now[Hip]).normalized;
            Vector3 front=Vector3.Cross(now[Shoulders+1]-now[Shoulders],axis);
            Quaternion raw=front.sqrMagnitude>.0001f?Quaternion.LookRotation(front,axis):body;
            float limit=5+13*Sin(PI*Ramp(0,.7f,t));
            var guided=Quaternion.RotateTowards(target,raw,limit);
            float response=1-Exp(-step*Lerp(6,19,Ramp(.31f,.88f,t)));
            body=Quaternion.Slerp(guided,target,response);
            Vector3 hip=now[Hip];
            float tilt=Vector3.Dot(body*U,n);
            float roll=Abs(Vector3.Dot(body*R,n));
            float support=Max(.165f,.107f+.19f*roll-tilt*.414f);
            support=Max(support,.166f-.621f*tilt);
            support=Min(.295f,Max(support,.302f*Vector3.Dot(body*F,n)-.203f*tilt));
            float floor=Max(support,levels[Hip]);
            float ceiling=Lerp(sourceHeight+.018f,.225f,Ramp(.075f,.457f,t));
            float y=Clamp(Vector3.Dot(hip,n),floor,Max(floor,ceiling));
            float sit=Ramp(.41f,.84f,t);
            y=Lerp(y,Max(floor,.218f),sit*.34f);
            hip=Vector3.ClampMagnitude(Vector3.ProjectOnPlane(hip,n),.179f)+n*y;
            now[Hip]=hip;
            now[Chest]=hip+body*U*.414f;
            now[Pack]=hip+body*new Vector3(0,.204f,-.218f);
            for(int i=0;i<2;i++) {
                now[Sockets+i]=hip+body*R*((2*i-1)*.102f);
                now[Shoulders+i]=now[Chest]+body*R*((2*i-1)*.191f);
            }
        }
        public void Integrate(Movement p) {
            float elapsed=Clamp(p.fallTime-simTime,0,simTime==0?.93f:.14f);
            if(elapsed<=0)return;
            simTime=p.fallTime;
            int samples=Clamp(CeilToInt(elapsed/h),1,94);
            float step=elapsed/samples;
            Vector3 anchor=reference;
            Vector3 normal=p.supportOffset>.01f?U:Land.Normal(p.pos,.55f);
            Quaternion target=GroundFrame(p.Direction,normal);
            Vector3 acceleration=Vector3.ClampMagnitude((p.velocity-baseVelocity)/elapsed,17);
            baseVelocity=p.velocity;
            if((p.pos-query).sqrMagnitude>4f) {
                query=p.pos;
                nProps=Land.Inside(query)>0?0:Land.GetProps(query.x,query.z,8.5f,nearby,nearby.Length);
            }
            for(int k=1;k<=samples;k++) {
                reference=Vector3.Lerp(anchor,p.pos,(float)k/samples);
                seconds+=step;
                surface=Quaternion.Slerp(surface,target,1-Exp(-step*21));
                Vector3 n=surface*U;
                Quaternion goal=SupportCone(seconds);
                float settle=Ramp(.31f,.87f,seconds);
                for(int i=0;i<Count;i++) {
                    Vector3 v=Vector3.ClampMagnitude((now[i]-old[i])/h,8f);
                    old[i]=now[i];
                    Vector3 g=Physics.gravity-acceleration*.35f;
                    v=(v+g*step)*Exp(-step*(1.12f+4.41f*settle));
                    now[i]+=v*step;
                    // Project contacts along the terrain normal, not vertical.
                    // Exclude the gap under the capsule while airborne.
                    Vector3 sample=Vector3.ProjectOnPlane(now[i],n);
                    float offset=Land.Bed(reference+sample)+p.supportOffset-reference.y-sample.y;
                    levels[i]=Clamp(offset*n.y,-.086f,.092f)+radius[i];
                }
                for(int iter=0;iter<7;iter++) {
                    ProjectJoints();
                    Vector3 flat=Vector3.ProjectOnPlane(now[Hip],n);
                    now[Hip]-=(flat-Vector3.ClampMagnitude(flat,.161f))*.34f;
                    for(int i=0;i<Count;i++) {
                        if(iter==1||iter==5)Obstacle(i,reference);
                        float penetration=levels[i]-Vector3.Dot(now[i],n);
                        if(penetration>0)now[i]+=penetration*n;
                    }
                }
                ProjectCore(goal,n,seconds,step);
                for(int i=0;i<Count;i++) {
                    Vector3 v=(now[i]-old[i])/step;
                    if(Vector3.Dot(now[i],n)<=levels[i]+.009f) {
                        float vn=Vector3.Dot(v,n);
                        Vector3 tangent=Vector3.ProjectOnPlane(v+p.velocity,n);
                        v-=Vector3.ClampMagnitude(tangent,step*(5.2f+.62f*Abs(vn)));
                        // Do not turn the geometric penetration correction into
                        // a fresh upward impulse on the following simulation tick.
                        v+=n*(Clamp(vn,0,.32f)-vn);
                        if(p.velocity.sqrMagnitude<.25f)v*=Exp(-step*9f);
                    }
                    old[i]=now[i]-Vector3.ClampMagnitude(v,7.8f)*h;
                }
            }
        }
        static Vector3 Reach(Vector3 start,Vector3 end,float lower,float upper,Vector3 fallback) {
            var d=end-start;
            float length=d.magnitude;
            return start+(length>.0001f?d/length:fallback)*Clamp(length,lower,upper);
        }
        static Vector3 Above(Vector3 v,Vector3 n,float h) {
            return v+n*Max(0,h-Vector3.Dot(v,n));
        }
        // Keep the great majority of a free joint's lateral motion. Reject a
        // bend through the back of a knee or into the ribcage.
        static Vector3 Hinge(Vector3 preferred,Vector3 inertia,Vector3 axis,float allowance) {
            var hint=Vector3.ProjectOnPlane(preferred,axis);
            if(hint.sqrMagnitude<.0004f)hint=Vector3.ProjectOnPlane(Abs(axis.normalized.y)<.8f?U:R,axis);
            var bias=Vector3.ProjectOnPlane(inertia,axis);
            return hint.normalized+Vector3.ClampMagnitude(bias*4,1)*allowance;
        }
        // Parallel-transport each bend direction into the new joint plane.
        // This prevents IK from flipping to the other side of a limb when
        // the projected pole passes through zero at a snow contact.
        static Vector3 Guide(ref Vector3 previous,Vector3 axis,Vector3 target,float step) {
            var last=Vector3.ProjectOnPlane(previous,axis).normalized;
            var next=Vector3.ProjectOnPlane(target,axis).normalized;
            if(next.sqrMagnitude<.01f)next=last;
            if(last.sqrMagnitude<.01f)last=next;
            previous=Vector3.RotateTowards(last,next,step*11.5f,0).normalized;
            return previous;
        }
        public void Apply(Rider a,Movement p,Quaternion standing) {
            float step=seconds-shown;shown=seconds;
            float t=seconds,progress=p.fallen;
            float reflex=Ramp(0,.177f,t),tuck=Ramp(.163f,.395f,t);
            float roll=Ramp(.353f,.794f,t),relax=Ramp(.489f,1.08f,t);
            float sit=Ramp(.658f,.777f,progress);
            float kneel=Ramp(.745f,.862f,progress);
            float rise=Ramp(.849f,.993f,progress);
            float side=handed;
            Vector3 n=surface*U;
            // Shift weight to the downhill hip, draw one heel underneath the
            // body, then transfer weight over the lead boot before standing.
            Quaternion rest=standing*a.jacket.localRotation;
            Quaternion torso=Quaternion.Slerp(body,surface*Rot(-11,-9*side,-16*side),sit);
            torso=Quaternion.Slerp(torso,surface*Rot(49,-7*side,-6*side),kneel);
            torso=Quaternion.Slerp(torso,rest,rise);
            Vector3 pelvis=Vector3.Lerp(now[Hip],surface*new Vector3(.068f*side,.211f,-.137f),sit);
            pelvis=Vector3.Lerp(pelvis,surface*new Vector3(.027f*side,.435f,-.086f),kneel);
            pelvis=Vector3.Lerp(pelvis,standing*a.jacket.localPosition,rise);
            Vector3 neck=pelvis+torso*U*.414f;
            Vector3 front=torso*F;
            Vector3 headDirection=Vector3.RotateTowards(torso*U,(now[Skull]-now[Chest]).normalized,.31f,0);
            Vector3 chin=torso*Rot(16+6*tuck,side*8)*U;
            headDirection=Vector3.Slerp(headDirection,chin,.73f*reflex);
            headDirection=Vector3.Slerp(headDirection,surface*U,sit);
            Vector3 head=neck+headDirection*.234f;
            head=Vector3.Lerp(Above(head,n,.165f),standing*a.helmet.localPosition,rise);
            var look=Quaternion.Slerp(startGaze,torso*Rot(19+5*roll,-side*11),reflex);
            look=Quaternion.Slerp(look,surface*Rot(13,-side*7),sit);
            look=Quaternion.Slerp(look,standing*a.helmet.localRotation,rise);
            a.root.SetPositionAndRotation(p.pos,Quaternion.identity);
            Place(a.helmet,head,look);
            Place(a.jacket,pelvis,torso);Place(a.pack,pelvis,torso);
            a.Head=a.helmet.TransformPoint(new Vector3(0,-.021f,.142f));
            for(int i=0;i<2;i++) {
                int s=2*i-1;
                bool support=s==side;
                Vector3 shoulder=neck+torso*R*(.191f*s);
                shoulder=Vector3.Lerp(shoulder,standing*a.arms[i].localPosition,rise);
                // Open the hands in front of the face at impact. The lower
                // arm takes the load, the other protects the head and chest.
                Vector3 brace=shoulder+torso*new Vector3(.115f*s,-.067f,.499f);
                Vector3 cover=shoulder+torso*(support?new Vector3(.009f,.095f,.384f):new Vector3(-s*.166f,.137f,.266f));
                Vector3 slide=shoulder+surface*(support?new Vector3(.227f*s,-.161f,.288f):new Vector3(.137f*s,.008f,.422f));
                Vector3 shield=Vector3.Lerp(brace,cover,tuck);
                shield=Vector3.Lerp(shield,slide,relax);
                Vector3 inertia=Vector3.ClampMagnitude(now[Wrists+i]-shield,Lerp(.155f,.032f,relax));
                Vector3 hand=Vector3.Lerp(handsStart[i],shield+inertia,reflex);
                Vector3 planted=surface*(support?new Vector3(.357f*s,.073f,-.167f):new Vector3(.221f*s,.329f,.281f));
                Vector3 lifted=surface*(support?new Vector3(.341f*s,.192f,.279f):new Vector3(.31f*s,.481f,.443f));
                hand=Vector3.Lerp(hand,planted,sit);
                hand=Vector3.Lerp(hand,lifted,kneel);
                hand=Vector3.Lerp(Above(hand,n,.082f),standing*a.gloves[i].localPosition,rise);
                hand=Reach(shoulder,hand,.211f,.587f,-(torso*U));
                Vector3 outwards=torso*new Vector3(s*.82f,-.56f,-.56f);
                outwards=Vector3.Lerp(outwards,surface*new Vector3(s*.76f,-.36f,-.58f),sit);
                Vector3 elbowHint=Hinge(outwards,now[Elbows+i]-(shoulder+hand)*.5f,hand-shoulder,.48f*(1-sit));
                Vector3 restingElbow=a.sleeves[i].localPosition-(a.arms[i].localPosition+a.gloves[i].localPosition)*.5f;
                elbowHint=Vector3.Lerp(elbowHint,standing*restingElbow.normalized,rise);
                var trial=Joint(shoulder,hand,elbowHint,.303f,.293f);
                float below=Ramp(.232f,.054f,Vector3.Dot(trial,n));
                elbowHint+=below*(n*1.48f+surface*R*s*.94f);
                elbowHint=Guide(ref armPole[i],hand-shoulder,elbowHint,step);
                var elbow=Joint(shoulder,hand,elbowHint,.303f,.293f);
                Vector3 hinge=Vector3.Cross(-elbowHint,hand-shoulder).normalized;
                Vector3 upper=Vector3.Cross(elbow-shoulder,hinge).normalized;
                Vector3 lower=Vector3.Cross(hand-elbow,hinge).normalized;
                Segment(a.arms[i],shoulder,elbow,Vector3.Slerp(upper,standing*F,rise),.30f);
                Segment(a.sleeves[i],elbow,hand,Vector3.Slerp(lower,standing*F,rise),.267f);
                Vector3 fingers=(hand-elbow).normalized;
                var top=Vector3.ProjectOnPlane(torso*U,fingers);
                if(top.sqrMagnitude<.0004f)top=front;
                Quaternion glove=Quaternion.LookRotation(fingers,top)*Rot(6,0,s*(19+55*(1-roll)));
                handTurn[i]=Quaternion.RotateTowards(handTurn[i],glove,step*720f);
                glove=Quaternion.Slerp(handTurn[i],standing*a.gloves[i].localRotation,rise);
                Place(a.gloves[i],hand,glove);

                // A short tucked roll followed by separate leg extension.
                // Keep one knee bent and the soles clear of the snow.
                Vector3 hip=Vector3.Lerp(socketsStart[i],pelvis+torso*R*(s*.102f),reflex);
                hip=Vector3.Lerp(hip,standing*a.thighs[i].localPosition,rise);
                Vector3 tucked=hip+torso*new Vector3(s*.108f,support?-.529f:-.396f,support?.067f:.132f);
                Vector3 stretched=surface*new Vector3(s*.184f-.039f*side,.129f,support?.711f:.523f);
                Vector3 foot=Vector3.Lerp(tucked,stretched,roll);
                Vector3 deflect=Vector3.ClampMagnitude(now[Ankles+i]-foot,Lerp(.18f,.039f,relax));
                foot=Vector3.Lerp(endOffsets[i],foot+deflect,Ramp(.037f,.347f,t));
                Vector3 sitFoot=surface*new Vector3(s*.178f,.143f,support?.196f:.391f);
                Vector3 stepFoot=surface*new Vector3(s*.155f,support?.193f:.14f,support?-.215f:.113f);
                foot=Vector3.Lerp(foot,sitFoot,sit);
                foot=Vector3.Lerp(foot,stepFoot,kneel);
                Quaternion restBoot=standing*a.boots[i].localRotation;
                Vector3 restAnkle=standing*a.boots[i].localPosition+restBoot*new Vector3(0,.135f,-.016f);
                foot=Vector3.Lerp(Above(foot,n,.125f),restAnkle,rise);
                Vector3 ankle=Reach(hip,foot,.271f,.821f,-(torso*U));
                Vector3 reference=torso*new Vector3(.23f*s,.055f,1);
                reference=Vector3.Lerp(reference,n+surface*R*(.251f*s),Ramp(.117f,.504f,t));
                reference=Vector3.Lerp(reference,surface*new Vector3(s*.37f,.41f,1),sit);
                reference=Vector3.Lerp(reference,restBoot*F,rise);
                var hint=Hinge(reference,now[Knees+i]-(hip+ankle)*.5f,ankle-hip,.39f*(1-sit));
                Vector3 restingKnee=standing*a.shins[i].localPosition-(standing*a.thighs[i].localPosition+restAnkle)*.5f;
                hint=Vector3.Lerp(hint,restingKnee.normalized,rise);
                trial=Joint(hip,ankle,hint,.421f,.404f);
                below=Ramp(.238f,.082f,Vector3.Dot(trial,n));
                hint+=below*(n*1.59f+surface*R*s*.48f);
                hint=Guide(ref kneePole[i],ankle-hip,hint,step);
                Vector3 knee=Joint(hip,ankle,hint,.421f,.404f);
                hinge=Vector3.Cross(hint,ankle-hip).normalized;
                upper=Vector3.Cross(knee-hip,hinge).normalized;
                lower=Vector3.Cross(ankle-knee,hinge).normalized;
                if(rise>0) {
                    upper=Vector3.Slerp(upper,standing*a.thighs[i].localRotation*F,rise);
                    lower=Vector3.Slerp(lower,standing*a.shins[i].localRotation*F,rise);
                }
                Segment(a.thighs[i],hip,knee,upper,.411f);
                Segment(a.shins[i],knee,ankle,lower,.39f);
                Vector3 shank=(knee-ankle).normalized;
                Vector3 shoe=Vector3.Cross(ankle-knee,hinge);
                if(shoe.sqrMagnitude<.0001f)shoe=Vector3.ProjectOnPlane(front,shank);
                Quaternion boot=Quaternion.Slerp(bootStart[i],Quaternion.LookRotation(shoe,shank),Ramp(.072f,.397f,t));
                boot=Quaternion.Slerp(boot,surface*Rot(-20,s*12),sit);
                boot=Quaternion.Slerp(boot,surface*Rot(support?21:0,s*8),kneel);
                boot=Quaternion.Slerp(boot,restBoot,rise);
                Vector3 sole=ankle-boot*new Vector3(0,.135f,-.016f);
                Place(a.boots[i],sole,boot);
            }
        }
    }
}
