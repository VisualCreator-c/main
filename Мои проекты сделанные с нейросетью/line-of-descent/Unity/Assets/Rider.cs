using System.Collections.Generic;
using System.IO;
using UnityEngine;
using static UnityEngine.Mathf;

// Blender-authored sections use metres. Each independent limb segment is aligned
// along local +Y. Boots, skis, gloves and the sled use the usual +Z facing.
public sealed partial class Rider {
    static readonly Vector3 R=Vector3.right, U=Vector3.up, F=Vector3.forward;
    readonly Transform root, chassis;
    readonly Dictionary<string,Mesh> library=new Dictionary<string,Mesh>();
    readonly Material material;
    readonly Transform jacket, helmet, pack, board, sled, handle;
    readonly Transform[] arms, sleeves, gloves, thighs, shins, boots, poles, skis, runners;
    readonly Transform[] treads=new Transform[38];
    float clock, travel, polePhase, driveBlend, airtuck, flail, impact;
    float turn,pressure,drag,grade,spot,leanLag,bodyRoll,pace,gait,direction=1;
    float eyeBob,respiration;
    Vector3 lastPosition,lastFacing;
    Quaternion lastAerial=Quaternion.identity;
    readonly Vector3[] anchors=new Vector3[2];
    readonly bool[] planted=new bool[2];
    bool wasPushing,confirmedJump;
    float reconnect;
    readonly Contact[] contactsAtLanding;
    struct Contact {
        public Transform part;
        Vector3 position,scale;
        Quaternion orientation;
        public void Capture() {
            position=part.localPosition;orientation=part.localRotation;scale=part.localScale;
        }
        public void Blend(float t) {
            part.localPosition=Vector3.Lerp(position,part.localPosition,t);
            part.localRotation=Quaternion.Slerp(orientation,part.localRotation,t);
            part.localScale=Vector3.Lerp(scale,part.localScale,t);
        }
    }
    int previousGear=-1;
    public Vector3 Head {get; private set;}

    public Rider() {
        root=new GameObject("Спортсмен").transform;
        chassis=new GameObject("Снегоход").transform;
        var shader=Resources.Load<Shader>("athleteCloth");
        material=new Material(shader ? shader : Shader.Find("Standard"));
        using(var reader=new BinaryReader(new MemoryStream(Resources.Load<TextAsset>("athlete").bytes))) {
            int count=reader.ReadInt32();
            for(int i=0;i<count;i++) {
                string name=reader.ReadString();
                int vertexCount=reader.ReadInt32(), indexCount=reader.ReadInt32();
                var positions=new Vector3[vertexCount];
                var normals=new Vector3[vertexCount];
                var colors=new Color32[vertexCount];
                var indices=new int[indexCount];
                for(int j=0;j<vertexCount;j++) {
                    positions[j]=ReadVector(reader);
                    normals[j]=ReadVector(reader);
                    colors[j]=new Color32(reader.ReadByte(),reader.ReadByte(),reader.ReadByte(),reader.ReadByte());
                }
                for(int j=0;j<indexCount;j++)indices[j]=reader.ReadUInt16();
                var mesh=new Mesh {name=name,vertices=positions,normals=normals,colors32=colors,triangles=indices};
                mesh.RecalculateBounds();
                mesh.UploadMeshData(name!="ski"&&name!="board"&&name!="sled");
                library.Add(name,mesh);
            }
        }
        jacket=Part("parka");
        helmet=Part("helmet");
        pack=Part("rucksack");
        board=Part("board");
        sled=Part("sled");
        handle=Part("handlebars");
        arms=Pair("upperArm"); sleeves=Pair("forearm"); gloves=Pair("mitt");
        thighs=Pair("thigh"); shins=Pair("shin"); boots=Pair("boot");
        gloves[0].localScale=boots[0].localScale=new Vector3(-1,1,1);
        poles=Pair("pole"); skis=Pair("ski"); runners=Pair("runner");
        for(int i=0;i<treads.Length;i++)treads[i]=Part("tread");
        sled.SetParent(chassis,false);
        handle.SetParent(chassis,false);
        foreach(var runner in runners)runner.SetParent(chassis,false);
        foreach(var tread in treads)tread.SetParent(chassis,false);
        var parts=new List<Transform>{jacket,helmet,pack,board};
        foreach(var pair in new[]{arms,sleeves,gloves,thighs,shins,boots,poles,skis})parts.AddRange(pair);
        contactsAtLanding=new Contact[parts.Count];
        for(int i=0;i<parts.Count;i++)contactsAtLanding[i].part=parts[i];
    }

    static Vector3 ReadVector(BinaryReader reader) {
        return new Vector3(reader.ReadSingle(),reader.ReadSingle(),reader.ReadSingle());
    }
    Transform Part(string name) {
        var item=new GameObject(name);
        item.transform.SetParent(root,false);
        item.AddComponent<MeshFilter>().sharedMesh=library[name];
        item.AddComponent<MeshRenderer>().sharedMaterial=material;
        return item.transform;
    }
    Transform[] Pair(string name) {return new[]{Part(name),Part(name)};}
    public void Show(bool visible) {
        Enable(root,visible);
        Enable(chassis,visible&&previousGear==3);
    }
    static void Enable(Transform t,bool show) {
        if(t.gameObject.activeSelf!=show)t.gameObject.SetActive(show);
    }
    public float EyeHeight(int gear) {
        return (gear==3?1.33f:gear==0?1.58f:gear==2?1.38f:1.46f)+eyeBob;
    }
    static void Place(Transform t,Vector3 position,Quaternion rotation) {
        t.localPosition=position;
        t.localRotation=rotation;
    }
    static void Segment(Transform bone,Vector3 start,Vector3 end,Vector3 front,float length) {
        Vector3 axis=end-start;
        Vector3 view=Vector3.ProjectOnPlane(front,axis);
        if(axis.sqrMagnitude<.000001f)axis=-U*.01f;
        if(view.sqrMagnitude<.0001f)view=Vector3.ProjectOnPlane(Abs(axis.normalized.x)<.8f?R:U,axis);
        Place(bone,start,Quaternion.LookRotation(view,axis));
        bone.localScale=new Vector3(1,axis.magnitude/length,1);
    }
    // Analytic two-link solution. The bend reference keeps elbows pointing
    // outwards and the knee over the foot while the hips change height.
    static Vector3 Joint(Vector3 a,Vector3 b,Vector3 bend,float upper,float lower) {
        Vector3 span=b-a;
        float distance=Max(.001f,span.magnitude);
        float offset=Clamp((upper*upper-lower*lower+distance*distance)/(2*distance),0,upper);
        float height=Sqrt(Max(0,upper*upper-offset*offset));
        Vector3 axis=span/distance;
        Vector3 outward=Vector3.ProjectOnPlane(bend,axis);
        if(outward.sqrMagnitude<.00001f)outward=Vector3.ProjectOnPlane(Abs(axis.x)<.8f?R:U,axis);
        return a+axis*offset+outward.normalized*height;
    }
    static float Ramp(float a,float b,float t) {
        return SmoothStep(0,1,InverseLerp(a,b,t));
    }
    static Quaternion Rot(float x,float y=0,float z=0) {return Quaternion.Euler(x,y,z);}

    // The belt follows an actual loop around two sprockets. The return run is
    // hidden behind the chassis. Travel distance drives phase even under braking.
    void Vehicle(bool active,float edge,float speed) {
        Enable(chassis,active&&root.gameObject.activeSelf);
        if(!active)return;
        float vibration=Sin(clock*69)*.004f+Sin(travel*1.6f)*.017f*Clamp01(speed*.09f);
        Place(sled,U*vibration,Rot(vibration*50,0,-edge*3));
        Place(handle,new Vector3(0,.938f+vibration,.181f),Rot(0,edge*26));
        for(int i=0;i<2;i++) {
            int side=2*i-1;
            var center=new Vector3(side*.456f,.012f,.75f);
            Place(runners[i],center,Rot(-2+vibration*52,edge*24,-edge*4));
        }
        const float run=1.145f, radius=.16f, halfTurn=PI*radius, loop=2*(run+halfTurn);
        for(int j=0;j<treads.Length;j++) {
            float x=Repeat(loop*j/treads.Length+travel,loop);
            float angle=0,y=.034f,z=.205f;
            if(x<run)z-=x;
            else if(x<run+halfTurn){
                angle=(x-run)/radius;
                y+=radius*(1-Cos(angle));
                z-=run+radius*Sin(angle);
            } else if(x<2*run+halfTurn){
                angle=PI;
                z+=x-2*run-halfTurn;
                y+=radius*2;
            } else {
                angle=PI+(x-2*run-halfTurn)/radius;
                y+=radius*(1-Cos(angle));
                z-=radius*Sin(angle);
            }
            Place(treads[j],new Vector3(0,y,z),Rot(angle*Rad2Deg));
        }
    }

    // The animation uses the support plane in rider space. Read the actual
    // terrain at a contact instead of forcing every point onto one tangent.
    float SnowLevel(Vector3 local,float amount) {
        if(amount<.001f)return 0;
        var probe=root.TransformPoint(new Vector3(local.x,0,local.z));
        var n=root.up;
        float bed=Land.Bed(probe)+(frame==null?0:frame.supportOffset);
        return Clamp((bed-probe.y)/Max(.55f,n.y),-.13f,.13f)*amount;
    }
    static void ShadowsOnly(Transform part,bool shadows) {
        var mode=shadows?UnityEngine.Rendering.ShadowCastingMode.ShadowsOnly:UnityEngine.Rendering.ShadowCastingMode.On;
        var renderer=part.GetComponent<MeshRenderer>();
        if(renderer.shadowCastingMode!=mode)renderer.shadowCastingMode=mode;
    }
    // A heel contact is followed by a fairly constant speed stance, then a
    // shorter return with the toe trailing. Cadence tracks AlpineAudio.
    void Step(int side,float run,float move,float onSpot,float stride,out Vector3 foot,out Quaternion sole) {
        float a=Repeat(gait+(side==1?.5f:0),1);
        float contact=Lerp(.568f,.231f,run);
        float front=Min(.39f,stride*contact*.5f);
        float phase=Clamp01((a-contact)/(1-contact));
        float shift=a<contact?1-2*a/contact:2*SmoothStep(0,1,phase)-1;
        float knee=Sin(PI*phase);
        float release=Sin(PI*Ramp(.0f,.68f,phase));
        float toe=-(1-Ramp(0,contact*.27f,a))*7+
            Ramp(contact*.69f,contact,a)*(1-Ramp(0,.71f,phase))*(21+19*run)
            -Ramp(.72f,1,phase)*10;
        float lift=move*((.079f+.083f*run)*knee+.041f*release*run)+onSpot*.067f*knee;
        float swing=move*shift*front*direction;
        var roll=move*toe*direction;
        float clearance=Max(.19f*Sin(roll*Deg2Rad),-.112f*Sin(roll*Deg2Rad));
        sole=Rot(roll,side*(7-4*run)+onSpot*turn*shift*23);
        foot=new Vector3(side*(.116f-.038f*run+.022f*onSpot),
                         .004f+lift+clearance,.012f+swing+onSpot*shift*turn*.054f*side);
    }
    // The 0.96 second double pole stroke has a loading, drive, extension and
    // return phase. A planted tip stays in the snow until the arm passes it.
    Quaternion Pole(int i,int s,ref Vector3 hand,float stroke,float lift,float contact,bool walk,float swing) {
        const float length=1.177f;
        float shaft=walk?1.01f:length;
        float plantTime=.17f/.96f;
        bool active=!walk&&polePhase>=plantTime&&polePhase<.62f&&driveBlend>.7f&&contact>.9f;
        float reach=Min(shaft-.003f,hand.y);
        float trail=Sqrt(Max(0,shaft*shaft-reach*reach-.014f));
        float lag=walk?(.118f+.5f*Max(0,swing)):Max(.115f,trail);
        Vector3 tip=hand+new Vector3(s*.121f,0,-lag);
        tip.y=SnowLevel(tip,contact);
        if(active&&!planted[i])anchors[i]=root.TransformPoint(tip);
        planted[i]=active;
        if(active){
            Vector3 anchor=root.InverseTransformPoint(anchors[i]);
            Vector3 target=anchor+(hand-anchor).normalized*shaft;
            float error=(target-hand).magnitude;
            float hold=(1-Ramp(.018f,.214f,error))*(1-Ramp(.34f,.52f,stroke));
            hand=Vector3.Lerp(hand,target,hold);
            tip=Vector3.Lerp(tip,anchor,hold);
        }
        // In the recovery arc the wrists flex and lift both baskets clear.
        float flex=walk?Max(0,swing)*26:lift*34+17*(1-contact);
        Vector3 delta=tip-hand;
        float trailAngle=Atan2(-delta.z,Max(.098f,-delta.y))*Rad2Deg;
        float angle=Max(trailAngle,Acos(Clamp((hand.y-tip.y+.008f)/shaft,0,1))*Rad2Deg);
        angle=Min(87,angle+flex);
        var direction=Rot(angle,0,s*(6+4*lift))*Vector3.down;
        if(active){
            Vector3 shaftAxis=delta.normalized;
            direction=Vector3.Slerp(direction,shaftAxis,1-Ramp(.018f,.043f,Abs(delta.magnitude-shaft)));
        }
        poles[i].localScale=new Vector3(1,shaft/length,1);
        return Quaternion.FromToRotation(-U,direction);
    }

    public void Pose(Vector3 position,Quaternion slopeRotation,int gear,int carry,float speed,
                     float edge,float brake,float crouch,bool push,float airTime,float land,
                     float fall,int trick,float trickPhase,bool firstPerson,float dt) {
        if(fall>0&&FallPose(position,slopeRotation,dt))return;
        bool walking=gear==0, skiing=gear==1, boarding=gear==2, driving=gear==3;
        bool unladen=walking&&frame!=null&&frame.unloaded;
        bool afraid=gear!=3&&frame!=null&&frame.scared&&frame.fallen<=0;
        // Keep the entire takeoff pose, including the root's relative offset
        // and the independent snowmobile. Only translate during ballistic flight.
        bool flying=frame!=null?frame.air>0&&frame.fallen<=0:airTime>0;
        // The first contact is still the ballistic pose, including the root.
        // Start the compression on the following frame. A tiny lip never
        // triggers another compression or retarget.
        bool touchdown=heldFlight&&!flying;
        if(touchdown&&confirmedJump&&previousGear==gear) {
            for(int i=0;i<contactsAtLanding.Length;i++)contactsAtLanding[i].Capture();
            reconnect=.109f;
        }
        if(flying||previousGear!=gear)reconnect=0;
        confirmedJump=flying&&(airTime>0||heldFlight&&confirmedJump);
        heldFlight=flying;
        if((flying||touchdown)&&!afraid&&trick==0&&previousGear==gear&&!exceptionalFlight&&
           (position-lastPosition).sqrMagnitude<100){
            if(!frozen){
                frozen=true;
                riderOffset=root.position-lastPosition;riderRotation=root.rotation;
                sledOffset=chassis.position-lastPosition;sledRotation=chassis.rotation;
            }
            root.SetPositionAndRotation(position+riderOffset,riderRotation);
            if(driving)chassis.SetPositionAndRotation(position+sledOffset,sledRotation);
            ShadowsOnly(helmet,firstPerson);ShadowsOnly(pack,firstPerson);ShadowsOnly(jacket,firstPerson);
            ShadowsOnly(board,walking&&firstPerson);
            foreach(var ski in skis)ShadowsOnly(ski,walking&&firstPerson);
            Head=helmet.TransformPoint(new Vector3(0,-.021f,.142f));
            lastPosition=position;lastFacing=slopeRotation*F;
            planted[0]=planted[1]=false;
            return;
        }
        frozen=false;
        exceptionalFlight=flying&&(trick>0||afraid||exceptionalFlight);
        Gloves(boarding||walking&&(carry!=1||unladen));
        bool airborne=flying;
        bool pushing=skiing&&push&&!airborne&&brake<.2f;
        dt=Clamp(dt,0,.1f);
        Vector3 delta=position-lastPosition, forward=slopeRotation*F;
        Vector3 right=slopeRotation*R;
        bool reset=previousGear!=gear||delta.sqrMagnitude>100;
        float yawRate=reset||dt==0?0:Vector3.SignedAngle(Vector3.ProjectOnPlane(lastFacing,U),Vector3.ProjectOnPlane(forward,U),U)/dt;
        float along=Vector3.Dot(delta,forward);
        float lateral=Vector3.Dot(delta,right)/Max(.001f,dt);
        if(reset) {
            driveBlend=0; polePhase=0; airtuck=0; impact=0; flail=0; gait=.335f;
            turn=pressure=drag=grade=spot=leanLag=bodyRoll=eyeBob=0;
            direction=1; pace=0; wasPushing=false;skid=glideLean=0;
            planted[0]=planted[1]=false;
            lastAerial=Quaternion.identity;
            previousGear=gear;
        }
        lastPosition=position; lastFacing=forward;
        clock+=dt;
        travel=Repeat(travel+speed*dt,8192);
        // Keep the rider's weight following the skis with a small delay. The
        // real turn rate includes mouse steering even if A and D are released.
        float steer=Clamp(edge*.75f+yawRate/(walking?294f:134f),-1,1);
        float glide=Ramp(.22f,3.8f,speed);
        float blend=1-Exp(-dt*12);
        bool slipping=walking&&frame!=null&&frame.sliding;
        skid=Lerp(skid,slipping?1:0,1-Exp(-dt*13));
        if(!airborne)turn=Lerp(turn,steer,blend);
        if(!airborne)pressure=Lerp(pressure,turn*glide,1-Exp(-dt*10));
        drag=Lerp(drag,Clamp(lateral*.11f,-1,1),blend);
        grade=Lerp(grade,Clamp(Asin(Clamp(-forward.y,-1,1))*Rad2Deg,-46,46),blend);
        pace=Lerp(pace,walking&&!airborne&&!slipping?Ramp(.08f,.85f,speed):0,1-Exp(-dt*19));
        spot=Lerp(spot,walking?(1-Ramp(.3f,1.24f,speed))*Ramp(27,139,Abs(yawRate)):0,blend);
        float run=walking?Ramp(1.84f,5.7f,speed):0;
        float frequency=Min(3.88f,.55f+speed*.77f);
        if(walking&&!airborne&&!slipping){
            if(speed>.32f)gait=Repeat(gait+dt*frequency*.5f,1);
            else if(spot>.026f)gait=Repeat(gait+dt*(1.34f+spot*.52f),1);
            else if(pace<.006f)gait=.335f;
            if(Abs(along)>.0005f)direction=Lerp(direction,Sign(along),1-Exp(-dt*22));
        }
        float stride=speed*2/Max(.55f,frequency);
        float phase=gait*2*PI;
        float step=Cos(phase)*pace*direction;
        float support=Sin(phase)*pace;
        respiration=Repeat(respiration+dt*(2.08f+.76f*glide),2*PI);
        float breath=Sin(respiration+.23f*Sin(clock*1.25f));
        float idle=(1-glide)*(1-spot);
        float balance=Sin(clock*1.19f)*idle;
        balanceTick=Repeat(balanceTick+dt*(2.85f+.052f*Min(32,speed)),2*PI);
        float counter=Sin(balanceTick+.31f*Sin(clock*1.62f))+.33f*Sin(2*balanceTick+.28f);
        if(!airborne)glideLean=Lerp(glideLean,glide*(.81f*counter-.55f*drag),blend);
        float sway=glideLean*(boarding?1:skiing?.52f:.11f);
        float pump=Sin(travel*1.56f)*.38f+Sin(travel*.74f)*.62f;
        float terrain=Clamp01(speed*.063f)*pump*(1-airtuck);
        if(pushing&&!wasPushing)polePhase=0;
        if(pushing)polePhase=Repeat(polePhase+dt/.96f,1);
        wasPushing=pushing;
        driveBlend=MoveTowards(driveBlend,pushing?1:0,dt*7.9f);
        airtuck=MoveTowards(airtuck,airborne?1:0,dt*(airborne?4.7f:8));
        flail=MoveTowards(flail,afraid&&airborne?1:0,dt*3f);
        impact=Lerp(impact,land,1-Exp(-dt*(land>impact?21:10)));
        float stroke=Repeat(polePhase-.17f/.96f,1);
        float drive=Ramp(.005f,.385f,stroke)*(1-Ramp(.42f,.96f,stroke));
        float load=Ramp(.01f,.303f,stroke)*(1-Ramp(.315f,.808f,stroke))*driveBlend;
        float recovery=Sin(PI*Ramp(.365f,.997f,stroke))*driveBlend;
        float compress=Clamp01(crouch*.85f+.56f*brake+impact*.92f+.093f*terrain);
        float flightPose=trick>0?Ramp(0,.355f,trickPhase)*(1-Ramp(.595f,1,trickPhase)):0;
        float rotation=360*Ramp(0,1,trickPhase);
        float handWave=flail*(1-flightPose);
        float flip=trick>=3?flightPose:0;
        float lean=walking?4+run*13:skiing?9+glide*11:boarding?11:8;
        lean+=compress*(walking?17:driving?8:23)+load*25+airtuck*7+flip*13+.8f*breath+1.6f*terrain;
        lean-=grade*(walking?.85f:driving?.24f:.31f)*(1-airtuck);
        lean+=walking?Sin(phase*2)*pace*2:0;
        leanLag=reset?lean:Lerp(leanLag,lean,1-Exp(-dt*17));
        lean=leanLag;
        // The pelvis follows the leading foot while the opposite shoulder
        // and arm counter-rotate to cancel the angular momentum of the leg.
        float bodyYaw=boarding?-61+turn*10:walking?-step*8:turn*6+drag*5;
        float cant=driving?pressure*19:walking?pressure*4+skid*(8*drag+6*Sin(clock*5)):pressure*17+sway*7.4f;
        lean+=skid*12;
        bodyYaw+=5*sway;
        float indy=boarding&&trick==1?flightPose:0;
        float method=boarding&&trick==2?flightPose:0;
        lean=Lerp(Lerp(lean,63,indy),16,method);
        bodyYaw=Lerp(Lerp(bodyYaw,-61,indy),-59,method);
        if(skiing&&trick==1)lean-=19*flightPose;
        bodyRoll=Lerp(bodyRoll,cant,1-Exp(-dt*12));
        Quaternion aerial=Quaternion.identity;
        if(skiing&&trick==3)aerial=Rot(0,rotation);
        if(skiing&&trick==4)aerial=Rot(-rotation);
        if(boarding&&trick==3)aerial=Rot(rotation);
        if(boarding&&trick==4)aerial=Rot(0,-rotation,36*flightPose)*Rot(-rotation);
        if(trick>=3)lastAerial=aerial;
        else lastAerial=Quaternion.RotateTowards(lastAerial,Quaternion.identity,dt*1020);
        Quaternion overall=lastAerial;
        float hipHeight=walking?.935f:skiing?.922f:boarding?.883f:.735f;
        hipHeight+=breath*.003f;
        if(walking){
            hipHeight+=pace*(-.034f-.023f*Cos((phase-.19f)*2))-run*.027f;
            float left=Land.Bed(position-right*.12f),rightY=Land.Bed(position+right*.12f);
            float across=Abs(rightY-left);
            hipHeight-=Min(.125f,across*.42f)+.109f*skid;
        }
        if(!driving)hipHeight-=.185f*compress+.108f*load+.086f*airtuck+.091f*Abs(pressure)+.014f*terrain;
        if(boarding&&trick<=2)hipHeight-=.126f*flightPose;
        if(trick>=3)hipHeight-=.112f*flip;
        if(driving)hipHeight+=VibrationOffset(speed)+.052f*Abs(pressure)+.066f*compress;
        eyeBob=Lerp(eyeBob,walking?.014f*pace*Sin(phase*2):driving?VibrationOffset(speed)*.51f:-load*.044f-.016f*Abs(pressure),blend);
        float hipOffset=walking?.009f:skiing?-.052f-.122f*compress-.052f*load:boarding?.037f:-.229f;
        if(!walking&&!driving)hipOffset-=.058f*airtuck;
        float hipX=walking?-.03f*support:boarding?.075f+.136f*pressure:pressure*(driving?.104f:.181f);
        hipX+=balance*.013f+sway*.043f;
        Vector3 pelvis=new Vector3(hipX,hipHeight,hipOffset);
        Vector3 pivot=new Vector3(0,.836f,0);
        Vector3 rootOffset=pivot-overall*pivot;
        if(driving) {
            chassis.SetPositionAndRotation(position,slopeRotation);

        }
        root.SetPositionAndRotation(position+slopeRotation*rootOffset,slopeRotation*overall);
        Vehicle(driving,turn,speed);

        Quaternion torso=Rot(lean,bodyYaw,-bodyRoll+balance*1.7f);
        if(boarding)torso=Rot(0,bodyYaw)*Rot(lean,0,Lerp(Lerp(-bodyRoll*.46f,16,indy),-29,method));
        Vector3 headCenter=pelvis+torso*(U*.528f)+U*.121f;
        Quaternion gaze=Rot(lean*.22f-grade*.17f+breath*.41f,bodyYaw*.22f+turn*15+balance*4,-bodyRoll*.29f);
        Place(jacket,pelvis,torso);
        Place(pack,pelvis,torso);
        Place(helmet,headCenter,gaze);
        Head=root.TransformPoint(headCenter+gaze*new Vector3(0,-.021f,.142f));
        ShadowsOnly(helmet,firstPerson);
        ShadowsOnly(pack,firstPerson);
        ShadowsOnly(jacket,firstPerson);
        bool hasBoard=boarding||walking&&carry==2&&!unladen;
        Enable(board,hasBoard);
        ShadowsOnly(board,walking&&firstPerson);
        Vector3 boardOrigin=Vector3.zero;
        Quaternion boardTurn=Quaternion.identity;
        float contacts=1-airtuck;
        if(boarding) {
            float bank=-pressure*21-3*sway;
            boardTurn=Rot(airtuck*5,-turn*brake*24,bank);
            boardOrigin=U*(.009f+.132f*Abs(Sin(bank*Deg2Rad)));
            // Fold the knees for a toe-side Indy. For the Method, pull the
            // heel edge up behind the back rather than stretching an arm.
            boardTurn=Quaternion.Slerp(boardTurn,Rot(4,0,-13),indy);
            boardOrigin=Vector3.Lerp(boardOrigin,pelvis+new Vector3(-.178f,-.477f,.021f),indy);
            boardTurn=Quaternion.Slerp(boardTurn,Rot(-22,18,63),method);
            boardOrigin=Vector3.Lerp(boardOrigin,pelvis+new Vector3(.315f,-.355f,.088f),method);

            Place(board,boardOrigin,boardTurn);
        } else if(hasBoard) {
            Place(board,pelvis+torso*new Vector3(0,.163f,-.351f),torso*Rot(0,0,18)*Rot(-90));
        }
        for(int i=0;i<2;i++) {
            int s=2*i-1;
            bool skiVisible=skiing||walking&&carry==1&&!unladen;
            Enable(skis[i],skiVisible);
            ShadowsOnly(skis[i],walking&&firstPerson);
            if(walking&&skiVisible) {
                Quaternion rack=torso*Rot(0,0,17)*Rot(-90);
                Place(skis[i],pelvis+torso*new Vector3(0,.19f,-.357f)+rack*(R*(s*.067f)),rack);
            }
            Vector3 foot=new Vector3(s*.138f,.003f,.012f);
            Quaternion sole=Quaternion.identity;
            if(skiing) {
                float eagle=trick==1?flightPose:0,daffy=trick==2?flightPose:0;
                float widen=.155f+.118f*brake+.469f*eagle+.028f*Abs(pressure)-.027f*flip;
                float bank=-pressure*19-2*sway+s*eagle*17;
                Vector3 skiBase=new Vector3(s*widen,.008f+eagle*.268f+daffy*.255f+.05f*Abs(Sin(bank*Deg2Rad)),
                                            s*(.098f*pressure+.582f*daffy));
                skiBase.y+=SnowLevel(skiBase,contacts);
                sole=Rot(airtuck*-5-s*42*daffy,-s*brake*13-s*eagle*17,bank);
                Place(skis[i],skiBase,sole);
                foot=skiBase+sole*(U*.046f);
            } else if(boarding) {
                foot=boardOrigin+boardTurn*new Vector3(0,.05f,s*.26f);
                sole=boardTurn*Rot(0,-87+s*17);
            } else if(driving) {
                foot=new Vector3(s*.273f,.356f,-.035f);
                sole=Rot(0,s*7);
            } else {
                Step(s,run,pace,spot,stride,out foot,out sole);
                foot.x+=s*.064f*skid;
                foot.z+=skid*(.08f+s*.132f);
                foot.y+=SnowLevel(foot,contacts);
                if(contacts>.01f){
                    Vector3 wp=root.TransformPoint(foot);
                    Vector3 under=Quaternion.Inverse(root.rotation)*Land.Normal(wp,.143f);
                    sole=Quaternion.FromToRotation(U,Vector3.RotateTowards(U,under,.479f*contacts,0))*sole;
                    Vector3 probe=foot+sole*(F*.18f);
                    Vector3 heel=foot-sole*(F*.105f);
                    foot.y+=Clamp(Max(SnowLevel(probe,contacts)-probe.y,SnowLevel(heel,contacts)-heel.y),0,.119f);
                }
                foot.y+=airtuck*(i==0?.165f:.065f);
                foot.z+=airtuck*(i==0?.154f:-.15f);
                sole=sole*Rot(airtuck*(i==0?-12:21));
            }
            Place(boots[i],foot,sole);
            float pelvicYaw=boarding?-86:walking?step*7:bodyYaw*.36f;
            Vector3 hip=pelvis+Rot(0,pelvicYaw)*(R*.102f*s);
            Vector3 ankle=foot+sole*new Vector3(0,.135f,-.016f);
            Vector3 bend=sole*F+R*(s*(driving?.42f:.15f)+pressure*.18f);
            if(boarding)bend=sole*F+F*(s*.31f)+R*(pressure*.09f);
            if(driving)hip.x+=s*.048f;
            Vector3 knee=Joint(hip,ankle,bend,.421f,.404f);
            Segment(thighs[i],hip,knee,bend,.411f);
            Segment(shins[i],knee,ankle,bend,.39f);

            Vector3 shoulder=pelvis+torso*new Vector3(s*.191f,.414f+.0035f*breath,.001f);
            Vector3 hand=shoulder+new Vector3(s*.122f,-.507f,.12f);
            Vector3 elbowBend=-F+R*s*.44f;
            float handSwing=-Cos(phase-.235f)*s*pace*direction;
            bool withPoles=skiing||walking&&carry==1&&!unladen;
            if(walking) {
                hand=shoulder+new Vector3(s*(.087f+.019f*handSwing),-.474f+.16f*run+.035f*Abs(handSwing),.07f-handSwing*.292f+.111f*run);
                hand+=airtuck*new Vector3(s*.163f,.157f,s*.14f);
                hand+=skid*new Vector3(s*.315f,.233f+s*.087f*Sin(clock*6),.04f);
                elbowBend=-F+R*s*.47f-U*.19f;
            } else if(skiing) {
                float eagle=trick==1?flightPose:0;
                float tuck=compress*(1-driveBlend);
                hand=shoulder+new Vector3(s*(.182f+.093f*brake-.074f*tuck)-.029f*pressure,
                                         -.333f+.18f*tuck+.068f*s*pressure,.27f+.175f*tuck-s*.088f*pressure);
                Vector3 pushHand=shoulder+new Vector3(s*(.129f+.049f*recovery),-.154f-.252f*drive+.064f*recovery,
                                                       .403f-.717f*drive+.056f*recovery);
                hand=Vector3.Lerp(hand,pushHand,driveBlend);
                hand=Vector3.Lerp(hand,shoulder+new Vector3(.545f*s,.106f,-.02f),eagle);
                if(trick==3)hand=Vector3.Lerp(hand,shoulder+new Vector3(-s*.151f,-.194f,.262f),flightPose);
                if(trick==4)hand=Vector3.Lerp(hand,knee+new Vector3(.122f*s,.016f,.038f),flightPose);
                elbowBend=-F+R*s*(.67f+.81f*load)-U*.54f;
            } else if(boarding) {
                float spread=glide*(.96f-.22f*compress);
                hand=shoulder+torso*new Vector3(s*(.278f+.213f*spread),-.355f+.231f*spread+s*(.097f*pressure+.113f*sway),.117f+.048f*Sin(balanceTick+s));
                elbowBend=torso*(-F*.45f+R*s*.32f-U*.83f);
                if(trick==1&&s==-1||trick==2&&s==1) {
                    Vector3 grip=boardOrigin+boardTurn*new Vector3(trick==1?-.118f:.119f,.068f,trick==1?-.042f:.094f);
                    hand=Vector3.Lerp(hand,grip,flightPose);
                } else if(trick==1||trick==2) {
                    hand=Vector3.Lerp(hand,shoulder+new Vector3(.156f,.453f,s*.215f),flightPose);
                } else if(trick>=3) {
                    hand=Vector3.Lerp(hand,knee+torso*new Vector3(.128f*s,.09f,.016f),flightPose);
                }
            } else {
                hand=handle.localPosition+handle.localRotation*new Vector3(s*.327f,.042f,-.061f);
                elbowBend=-F+R*s*.84f-U*.6f;
            }
            if(handWave>0) {
                float sweep=clock*6.4f+s*1.46f;
                Quaternion spreadFrame=boarding?Rot(0,bodyYaw):Quaternion.identity;
                Vector3 reflex=shoulder+spreadFrame*new Vector3(s*(.421f+.026f*Cos(sweep)),
                                                        .072f+.181f*Sin(sweep),.129f+.089f*Cos(sweep));
                hand=Vector3.Lerp(hand,reflex,handWave);
                elbowBend=Vector3.Lerp(elbowBend,spreadFrame*new Vector3(.26f*s,-.83f,-.46f),handWave);
            }
            if(!driving)hand+=new Vector3(.006f*balance,.006f*Sin(clock*2.08f+s),.013f*terrain);
            if(firstPerson&&!driving) {
                hand+=new Vector3(0,.047f,.118f);
                if(boarding) {
                    float lift=(.069f*pressure+.052f*sway)*s;
                    hand=i==0?new Vector3(-.418f+.035f*pressure,hipHeight+.199f+lift,.541f):
                              new Vector3(.412f+.052f*pressure,hipHeight+.047f+lift,.319f);
                }
            }
            // Keep normal reach within the anatomical chain, reserving a bit
            // of allowance for the bulky glove between wrist and grip centre.
            if(!firstPerson&&!driving)
                hand=shoulder+Vector3.ClampMagnitude(hand-shoulder,.589f);
            Enable(poles[i],withPoles);
            Quaternion poleRotation=Quaternion.identity;
            if(withPoles){
                float outer=Max(.236f,s*pelvis.x+.182f);
                if(skiing)outer=Max(outer,Max(s*knee.x+.125f,s*foot.x+.118f));
                outer=Min(outer,s*shoulder.x+.397f);
                if(s*hand.x<outer)hand.x=s*outer;
                poleRotation=Pole(i,s,ref hand,stroke,recovery,contacts,walking,handSwing);
                if(s*hand.x<outer)hand.x=s*outer;
                Vector3 shaft=poleRotation*(-U);
                if(s*shaft.x<.133f){
                    shaft.x=s*.133f;
                    poleRotation=Quaternion.FromToRotation(-U,shaft.normalized);
                }
                Place(poles[i],hand,poleRotation);
            }
            Vector3 elbow=Joint(shoulder,hand,elbowBend,.303f,.293f);
            if(firstPerson) {
                shoulder=new Vector3(s*.23f,EyeHeight(gear)-.31f,driving?-.42f:-.17f);
                elbow=Vector3.Lerp(elbow,new Vector3(s*.39f,hand.y-.126f,driving?-.23f:.055f),.65f);
            }
            Vector3 anterior=boarding?torso*F:F;
            Segment(arms[i],shoulder,elbow,anterior,.30f);
            Segment(sleeves[i],elbow,hand,anterior,.267f);
            Quaternion glove=withPoles?poleRotation*Rot(0,-s*7,s*3):
                driving?handle.localRotation*Rot(0,0,-s*85):torso*Rot(11,-s*17,s*29);
            if(openGloves){
                Vector3 axis=hand-elbow;
                Vector3 top=Vector3.ProjectOnPlane(torso*U,axis);
                if(top.sqrMagnitude<.0004f)top=torso*F;
                glove=Quaternion.LookRotation(axis,top)*Rot(5,0,boarding?s*(firstPerson?54:39):s*7);
                if(boarding&&firstPerson)glove=Quaternion.LookRotation(new Vector3(s*.44f,-.21f,.73f),U)*Rot(10,0,s*63);
            }
            Place(gloves[i],hand,glove);
        }
        if(reconnect>0) {
            reconnect=Max(0,reconnect-dt);
            float contact=1-Ramp(0,.109f,reconnect);
            for(int i=0;i<contactsAtLanding.Length;i++)contactsAtLanding[i].Blend(contact);
            Head=helmet.TransformPoint(new Vector3(0,-.021f,.142f));
        }
    }
    float VibrationOffset(float speed) {
        return Sin(clock*69)*.003f+Sin(travel*1.6f)*.011f*Clamp01(speed*.09f);
    }
}

