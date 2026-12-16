using UnityEngine;
using static UnityEngine.Mathf;

// Position and velocity are in metres and seconds. No effects influence
// traction or collision. The simulation owns the only contact state.
public sealed class Weather {
    const int Snow=0, Mist=1, Spark=2, SkiCut=3, BoardCut=4, Belt=5, Boot=6;
    static readonly Vector3 R=Vector3.right,U=Vector3.up,F=Vector3.forward;
    readonly Geometry particles=new Geometry();
    readonly Geometry mug=new Geometry();
    readonly Material transparent;
    MeshFilter sprites,ceramic;

    struct Mark {
        public Vector3 a,b,c,d;
        public float time,density;
        public int shape;
    }
    readonly Mark[] marks=new Mark[1600];
    int latest,used,gear=-1;
    float clock,stepSide=1,emission,previousLanding;
    Vector3 previous,previousRight;
    float previousBrake;
    bool connected;

    struct Spray {
        public Vector3 start,speed;
        public float born,duration,size,angle;
    }
    readonly Spray[] snowCloud=new Spray[260];
    int nextSpray;
    readonly Vector3[] seeds=new Vector3[1900];
    readonly System.Random noise=new System.Random(14711);
    Vector3 horizontal,vertical,eye,view;

    public Weather(){
        transparent=new Material(Resources.Load<Shader>("Drift"));
        for(int i=0;i<seeds.Length;i++)
            seeds[i]=new Vector3(Rand(),Rand(),Rand());
    }
    public void Reset(){
        connected=false;
        latest=used=nextSpray=0;
        emission=clock=previousLanding=0;
        gear=-1;
        System.Array.Clear(snowCloud,0,snowCloud.Length);
        if(sprites)sprites.sharedMesh.Clear();
        if(ceramic)ceramic.gameObject.SetActive(false);
    }
    float Rand(){return (float)noise.NextDouble();}
    static float Ramp(float a,float b,float x){
        return SmoothStep(0,1,Clamp01((x-a)/(b-a)));
    }
    static Color32 Tint(int rgb,float alpha){
        return Geometry.Tint(rgb,(int)(255*Clamp01(alpha)));
    }
    void Paint(Vector3 a,Vector3 b,Vector3 c,Vector3 d,int shape,Color32 color){
        int i=particles.pos.Count;
        float offset=4*shape;
        particles.Vertex(a,U,color,new Vector2(offset-1,-1));
        particles.Vertex(b,U,color,new Vector2(offset+1,-1));
        particles.Vertex(c,U,color,new Vector2(offset+1, 1));
        particles.Vertex(d,U,color,new Vector2(offset-1, 1));
        particles.Face(i,i+1,i+2);
        particles.Face(i,i+2,i+3);
    }
    void Puff(Vector3 point,float radius,float height,float angle,int style,int color,float alpha){
        if(alpha<.005f||radius<.0005f)return;
        float s=Sin(angle),c=Cos(angle);
        Vector3 r=(horizontal*c+vertical*s)*radius;
        Vector3 u=(vertical*c-horizontal*s)*height;
        Paint(point-r-u,point+r-u,point+r+u,point-r+u,style,Tint(color,alpha));
    }

    // Conform each outer corner to the surface. Adjacent segments share
    // endpoints even while the centre of mass turns through a skid.
    static Vector3 Bed(Vector3 p){
        p.y=Land.Bed(p)+.019f;
        return p;
    }
    void Print(Vector3 a,Vector3 b,Vector3 c,Vector3 d,int type,float density){
        a=Bed(a);b=Bed(b);c=Bed(c);d=Bed(d);
        if((a-c).sqrMagnitude>4f||(b-d).sqrMagnitude>4f)return;
        marks[latest]=new Mark{a=a,b=b,c=c,d=d,time=clock,density=density,shape=type};
        latest=(latest+1)%marks.Length;
        used=Min(marks.Length,used+1);
    }
    void Ribbon(Vector3 a,Vector3 b,Vector3 side,Vector3 next,float offset,float newOffset,float width,int type,float density){
        a+=side*offset;b+=next*newOffset;
        Print(a-side*width,a+side*width,b+next*width,b-next*width,type,density);
    }
    void Trace(Movement p){
        if(!p.Grounded||p.tent>=0||p.material==4||p.sliding&&p.gear==0){
            connected=false;
            return;
        }
        Vector3 across=Vector3.Cross(p.normal,p.Direction).normalized;
        float spacing=p.gear==Movement.Walk?.74f:.36f;
        float distance=Vector3.Distance(previous,p.pos);
        if(!connected||gear!=p.gear||distance>6){
            previous=p.pos;previousRight=across;previousBrake=p.brake;
            gear=p.gear;connected=true;return;
        }
        float density=p.material==3?.17f:p.material==1?.56f:.41f;
        while(distance>=spacing){
            float t=spacing/distance;
            Vector3 next=Vector3.Lerp(previous,p.pos,t);
            Vector3 right=Vector3.Lerp(previousRight,across,t).normalized;
            float brake=Lerp(previousBrake,p.brake,t);
            if(gear==Movement.Walk){
                stepSide=-stepSide;
                Vector3 c=next+right*(.129f*stepSide);
                Vector3 r=right*.101f,f=Vector3.Cross(right,p.normal)*.177f;
                Print(c-r-f,c+r-f,c+r+f,c-r+f,Boot,density*1.29f);
            }else if(gear==Movement.Board){
                Ribbon(previous,next,previousRight,right,0,0,.147f+.184f*p.slip,BoardCut,density);
            }else{
                bool vehicle=gear==Movement.Sled;
                float width=vehicle?.085f:.062f+.058f*p.slip;
                float spread=vehicle?.456f:.164f+.122f*previousBrake;
                float end=vehicle?.456f:.164f+.122f*brake;
                for(int sign=-1;sign<=1;sign+=2)
                    Ribbon(previous,next,previousRight,right,spread*sign,end*sign,width,SkiCut,density);
                if(vehicle)Ribbon(previous,next,previousRight,right,0,0,.229f,Belt,density*1.22f);
            }
            previous=next;previousRight=right;previousBrake=brake;
            distance=Vector3.Distance(previous,p.pos);
        }
    }
    void ShowTrails(float snow,float day){
        int color=day>.55f?0x36557b:0x01122a;
        int first=(latest-used+marks.Length)%marks.Length;
        float lifetime=Lerp(166,43,snow);
        for(int n=0;n<used;n++){
            var mark=marks[(first+n)%marks.Length];
            float age=clock-mark.time;
            if(age>lifetime)continue;
            Vector3 delta=mark.a-eye;
            float d=delta.sqrMagnitude;
            if(d>64*64||Vector3.Dot(delta,view)<-1)continue;
            float fade=(1-Ramp(37*37,64*64,d))*(1-Ramp(.44f*lifetime,lifetime,age));
            Paint(mark.a,mark.b,mark.c,mark.d,mark.shape,Tint(color,mark.density*fade));
        }
    }

    void Skids(Movement p,float dt,float day){
        bool snow=p.material!=3&&p.material!=4&&p.material!=5;
        if(p.air==0&&snow&&p.tent<0&&dt>0){
            float load=Clamp01(.17f+p.slip+.43f*Abs(p.edge)+.8f*p.brake);
            if(p.gear==Movement.Sled||p.fallen>0)load=1;
            float speed=Clamp01(p.speed/16);
            float strength=load*speed;
            emission+=dt*strength*(p.gear==Movement.Walk?24:275);
            bool landing=p.landing>previousLanding+.08f;
            if(landing)emission+=32*p.landing;
            Vector3 across=Vector3.Cross(p.normal,p.Direction).normalized;
            while(emission>=1){
                emission--;
                float side=Rand()<.5f?-1:1;
                float push=Rand()-.5f;
                float kick=(landing?1.18f:strength)*Rand();
                Vector3 offset=p.gear==Movement.Sled?-p.Direction*.95f:p.Direction*(push*.34f);
                Vector3 origin=p.pos+offset+across*(side*.158f)+p.normal*.058f;
                var velocity=p.velocity*.16f+across*(side*(.83f+kick*2.7f)-p.edge*1.8f)
                    +p.normal*(.41f+1.23f*Rand()+2.55f*kick);
                snowCloud[nextSpray]=new Spray{
                    start=origin,speed=velocity,born=clock,duration=.29f+Rand()*.36f,
                    angle=Rand()*6.28f,size=.014f+.055f*Rand()+kick*.039f
                };
                nextSpray=(nextSpray+1)%snowCloud.Length;
            }
        }
        previousLanding=p.landing;
        for(int i=0;i<snowCloud.Length;i++){
            Spray q=snowCloud[i];
            float t=clock-q.born;
            if(t>=q.duration||t<0)continue;
            float age=t/q.duration;
            Vector3 a=q.start+q.speed*t-U*(4.905f*t*t);
            float radius=q.size*(1+age);
            float alpha=(1-age)*(.38f+.52f*day);
            Puff(a,radius,radius*.79f,q.angle+t*12,Snow,0xeaf9ff,alpha);
            if((i&3)==0)Puff(a,radius*3,radius*1.98f,q.angle+t*2,Mist,0xeaf5ff,alpha*.29f);
        }
    }

    static float Wrap(float n,float span){
        return n-span*Floor(n/span+.5f);
    }
    void Snowfall(Movement p,float snow,float day){
        if(snow<=.001f||Land.Inside(p.pos)>.15f)return;
        int count=(int)(snow*seeds.Length);
        bool inCamp=(eye-Land.Camp).sqrMagnitude<2600;
        float gust=Sin(clock*.67f)*.34f+Sin(clock*.147f)*1.24f;
        Vector3 drift=new Vector3(clock*.65f+gust,-clock*.99f,clock*.18f);
        float speed=Clamp01(p.speed*.025f);
        for(int i=0;i<count;i++){
            Vector3 seed=seeds[i];
            float swirl=clock*.83f+seed.x*21;
            float x=Wrap(seed.x*35+drift.x*(.72f+seed.z*.65f)-eye.x+Sin(swirl)*.23f,35);
            float y=Wrap(seed.y*24+drift.y*(seed.x+.6f)-eye.y,24);
            float z=Wrap(seed.z*35+drift.z-eye.z+Cos(swirl)*.21f,35);
            Vector3 delta=new Vector3(x,y,z);
            float depth=Vector3.Dot(delta,view);
            float d=delta.sqrMagnitude;
            if(depth<1.6f||d>17*17||depth*depth<d*.201f)continue;
            Vector3 point=eye+delta;
            if(inCamp&&point.y<Land.Camp.y+3.4f&&Scenery.Shelter(point)>=0)continue;
            float radius=.007f+.019f*seed.y+.0013f*depth;
            float opacity=Ramp(1.6f,3.8f,depth)*(1-Ramp(11*11,17*17,d));
            float glow=(.52f+.42f*day)*(.53f+.47f*seed.x);
            Puff(point,radius,radius*(1.3f+speed),swirl*.68f,Snow,0xe5f5ff,opacity*glow);
        }
    }

    void Smoke(Vector3 basePoint,float size,float strength){
        for(int k=0;k<19;k++){
            float phase=Repeat(clock*.205f+k/19f,1);
            float angle=clock*.54f+k*.72f;
            float radius=size*(.17f+phase*.91f);
            Vector3 q=basePoint+U*phase*2.16f*size
                +R*(phase*phase*1.13f+Cos(angle)*.13f)*size+F*Sin(angle)*size*.087f;
            float opacity=strength*Ramp(0,.14f,phase)*(1-phase);
            Puff(q,radius,radius*1.66f,angle,Mist,0xdbe3e7,opacity);
        }
    }
    void Camp(){
        if((eye-Land.Camp).sqrMagnitude>135*135)return;
        foreach(Vector3 origin in Scenery.Stove){
            Vector3 fire=Land.Camp+origin;
            for(int i=0;i<22;i++){
                float angle=i*2.42f;
                float t=Repeat(clock*(.44f+seeds[i].y*.55f)+seeds[i].x,1);
                Vector3 offset=(R*Cos(angle)+F*Sin(angle))*(.16f+t*.28f);
                offset+=U*(.44f+t*1.87f)+R*(t*t*.41f);
                float r=.009f+seeds[i].z*.012f;
                Puff(fire+offset,r,r*2.24f,-.2f+.18f*Cos(clock*7+i),Spark,0xffcb61,1-t);
            }
            for(int i=0;i<27;i++){
                float t=Repeat(clock*(1.5f+.65f*seeds[i].y)+i/27f,1);
                float a=i*2.37f;
                float r=.17f*(1-.66f*t);
                Vector3 q=fire+U*(.21f+(.57f+.31f*seeds[i].x)*t)+(R*Sin(a)+F*Cos(a))*(.31f-.20f*t)+R*(t*t*.105f);
                Puff(q,r,r*2.5f,Cos(clock*8+i)*.237f,7,t>.56f?0xff6611:i%2==0?0xff991c:0xffdc69,.91f*(1-t*t));
            }
            Puff(fire+U*.57f,1.24f,1.12f,0,Mist,0xff7015,.25f);
            Smoke(fire+U*.63f,.99f,.141f);
        }
        if(Land.Id<=2)Smoke(Land.Camp+Scenery.Hut+new Vector3(-2,6.97f,1),2.16f,.24f);
        for(int i=0;i<Scenery.Tents.Length;i++){
            Vector3 vent=Land.Camp+Scenery.Tents[i]+Scenery.TentRot(i)*new Vector3(.37f,3.65f,-2);
            Smoke(vent,.89f,.18f);
        }
    }

    // Enamel mug, dark tea, rolled lip, gloved hand and the end of the sleeve.
    void Tube(Vector3 a,Vector3 b,float ra,float rb,int tint,int segments=12,bool lid=true){
        Quaternion rot=Quaternion.FromToRotation(U,(b-a).normalized);
        Vector3 edge=rot*F;
        for(int j=1;j<=segments;j++){
            float angle=2*PI*j/segments;
            Vector3 next=rot*new Vector3(Sin(angle),0,Cos(angle));
            mug.Quad(a+edge*ra,a+next*ra,b+next*rb,b+edge*rb,tint);
            if(lid)mug.Tri(b,b+edge*rb,b+next*rb,tint);
            edge=next;
        }
    }
    void BuildCup(){
        Tube(U*-.054f,U*.038f,.049f,.052f,0x218b97,24,false);
        Tube(U*.038f,U*.05f,.052f,.052f,0xe8ecdf,24,false);
        Tube(U*.05f,U*.054f,.054f,.054f,0x152436,24,false);
        Tube(U*.054f,U*.0541f,.054f,.049f,0xc0c9c4,24,false);
        Tube(U*.054f,U*.041f,.049f,.049f,0xf5ebcf,24,false);
        Tube(U*.041f,U*.042f,.0489f,.0489f,0x86370d,24);
        Tube(U*.0419f,U*.0425f,.046f,.046f,0x56240b,24);
        Tube(U*-.054f,U*-.059f,.049f,.048f,0x122336,24);
        Tube(new Vector3(.09f,-.09f,-.018f),new Vector3(.072f,.011f,.019f),.045f,.046f,0x192132);
        Tube(new Vector3(.069f,-.012f,-.036f),new Vector3(.032f,.018f,-.05f),.024f,.018f,0x24364a);
        for(int j=0;j<3;j++){
            Vector3 q=new Vector3(.051f,-.039f+.018f*j,.036f);
            Tube(q+R*.025f,q-R*.032f,.013f,.01f,0x283748);
        }
        Tube(new Vector3(.225f,-.24f,-.118f),new Vector3(.09f,-.075f,-.012f),.077f,.052f,0xde521a);
        Tube(new Vector3(.124f,-.117f,-.04f),new Vector3(.09f,-.075f,-.012f),.055f,.054f,0x29354a);
        ceramic=mug.Apply(null,"Эмалированная кружка",false);
    }
    void Tea(Movement p,Camera cam){
        bool raise=p.drink>0&&p.tent>=0;
        if(ceramic)ceramic.gameObject.SetActive(raise);
        if(!raise)return;
        if(!ceramic)BuildCup();
        float elapsed=2.65f-p.drink;
        float lift=Ramp(0,.76f,elapsed)*Ramp(0,.71f,p.drink);
        float sip=Ramp(.73f,1.3f,elapsed)*Ramp(.68f,1.16f,p.drink);
        float depth=Lerp(.48f,.374f,lift)-.095f*sip;
        float x=.217f-.118f*lift-.059f*sip;
        float y=-.49f+.37f*lift+.042f*sip+.0025f*Sin(clock*5);
        var rot=cam.transform.rotation*Quaternion.Euler(-22*sip,0,-6+4*lift);
        Vector3 center=eye+horizontal*x+vertical*y+view*depth;
        ceramic.transform.SetPositionAndRotation(center,rot);
        Vector3 top=center+rot*U*.053f;
        for(int k=0;k<15;k++){
            float t=Repeat(clock*.92f+k/15f,1);
            float a=clock*2.26f+k*.74f;
            float radius=.008f+.015f*t;
            Vector3 q=top+vertical*t*.129f+horizontal*(Sin(a)*.021f+t*.013f);
            Puff(q,radius,radius*1.95f,.27f*Cos(a),Mist,0xf3eeeb,(1-t)*.24f);
        }
    }

    readonly Geometry flock=new Geometry();
    MeshFilter birds;
    void Thermals(Movement p,float day){
        if(day<.36f||Land.Inside(p.pos)>0||p.pos.y>5300){
            if(birds)birds.gameObject.SetActive(false);
            return;
        }
        int cx=RoundToInt(p.pos.x/245),cz=RoundToInt((p.pos.z-94)/245);
        for(int ix=cx-1;ix<=cx+1;ix++)for(int iz=cz-1;iz<=cz+1;iz++){
            float phase=(ix*14.37f+iz*6.79f+Land.Id*2.9f);
            if(Sin(phase)<-.26f)continue;
            Vector3 center=new Vector3(ix*245+Sin(phase)*46,0,iz*245+94);
            float dist=Vector2.Distance(new Vector2(p.pos.x,p.pos.z),new Vector2(center.x,center.z));
            if(dist>323)continue;
            center.y=Land.Height(center.x,center.z)+36;
            int count=1+(int)((Cos(phase)+1)*1.99f);
            for(int i=0;i<count;i++){
                float a=clock*.315f+phase+.36f*i;
                Vector3 side=new Vector3(Sin(a),0,Cos(a));
                Vector3 dir=Vector3.Cross(U,side);
                Vector3 b=center+side*(24+i*3)+U*(i*1.68f+2.6f*Sin(a*1.9f+i));
                if(Vector3.Dot(b-eye,view)<0)continue;
                float flap=Sin(clock*13+1.6f*i)*Ramp(.48f,.84f,Sin(clock*.83f+phase+i));
                float s=1.07f*(1-Ramp(232,321,dist));
                for(int sign=-1;sign<=1;sign+=2){
                    Vector3 joint=b+(side*(sign*.56f)+U*(.155f+.21f*flap-.08f*sign))*s;
                    Vector3 tip=b+(side*(sign*1.07f)+U*(.085f+.494f*flap-.19f*sign)-dir*.18f)*s;
                    flock.Quad(b-dir*(.18f*s),b+dir*(.144f*s),joint+dir*(.125f*s),joint-dir*(.14f*s),0x212933);
                    flock.Tri(joint+dir*(.125f*s),joint-dir*(.14f*s),tip,0x293740);
                }
                flock.Tri(b-dir*(.45f*s)-side*(.139f*s),b+dir*(.32f*s),b-dir*(.45f*s)+side*(.139f*s),0x141821);
            }
        }
        if(flock.pos.Count>0){
            birds=flock.Apply(birds,"Горные птицы",false);
            birds.gameObject.SetActive(true);
        }else if(birds)birds.gameObject.SetActive(false);
    }

    public void Frame(Movement p,Camera cam,float dt,float snow,float day){
        horizontal=cam.transform.right;
        vertical=cam.transform.up;
        eye=cam.transform.position;
        view=cam.transform.forward;
        if(dt>0){
            clock+=dt;
            Trace(p);
        }
        ShowTrails(snow,day);
        Skids(p,dt,day);
        Snowfall(p,Clamp01(snow),day);
        if(Land.Id!=5)Camp();
        Thermals(p,day);
        Tea(p,cam);
        bool first=!sprites;
        sprites=particles.Apply(sprites,"Снег, следы и дым",false);
        if(first)sprites.GetComponent<MeshRenderer>().sharedMaterial=transparent;
    }
}
