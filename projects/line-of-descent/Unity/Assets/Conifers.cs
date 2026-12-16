using UnityEngine;
using static UnityEngine.Mathf;

// All dimensions are local metres. The three meshes share the same crown
// envelope and main boughs, so a change of detail preserves the silhouette.
public static class Conifers {
    static readonly Vector3 U=Vector3.up;
    static Texture2D needles;
    const float Wood=-.25f;
    static Vector3 Rad(float a){return new Vector3(Sin(a),0,Cos(a));}
    static float Rand(System.Random r,float lo=0,float hi=1){return lo+(hi-lo)*(float)r.NextDouble();}
    static int Shade(int color,float value){
        return (Min(255,(int)((color>>16)*value))<<16)|
               (Min(255,(int)((color>>8&255)*value))<<8)|Min(255,(int)((color&255)*value));
    }

    // One sprig in linear colour space, red = needle value, green = rime.
    // Generate it once at load time. Opaque geometry forms the woody interior
    // and snow pillows. Only the small perimeter shoots use alpha testing.
    sealed class Sprig {
        const int W=512;
        readonly Color32[] pixels=new Color32[W*W];
        readonly System.Random random=new System.Random(41953);
        float R(float lo=0,float hi=1){return Rand(random,lo,hi);}
        void Stroke(Vector2 a,Vector2 b,float start,float end,int value,int snow){
            float dx=b.x-a.x,dy=b.y-a.y;
            int samples=CeilToInt(Max(Abs(dx),Abs(dy)))+1;
            for(int j=0;j<=samples;j++){
                float f=(float)j/samples,x=a.x+dx*f,y=a.y+dy*f,r=start+(end-start)*f;
                int low=Max(0,(int)(x-r)),high=Min(W-1,(int)(x+r));
                int floor=Max(0,(int)(y-r)),top=Min(W-1,(int)(y+r));
                for(int v=floor;v<=top;v++)for(int u=low;u<=high;u++){
                    float d=(u-x)*(u-x)+(v-y)*(v-y);
                    if(d<=r*r)pixels[v*W+u]=new Color32((byte)value,(byte)snow,0,255);
                }
            }
        }
        void Tuft(Vector2 a,Vector2 b,float size,float frost){
            Vector2 v=b-a;
            float m=1f/Max(1,v.magnitude);
            Vector2 axis=v*m,side=new Vector2(axis.y,-axis.x);
            Stroke(a,b,3.8f*size,1.3f,96,0);
            for(int k=0;k<23;k++){
                float t=k/23f;
                float s=(k&1)==0?-1:1;
                Vector2 p=a+v*t;
                Vector2 end=p+size*(axis*R(12,30)+side*(s*R(8,27)*(1-.68f*t)));
                int value=(int)R(79,233),rime=R()<frost?(int)R(66,192):0;
                Stroke(p,end,R(1.7f,3.1f),.61f,value,rime);
            }
            if(R()<frost){
                for(int i=0;i<5;i++){
                    var p=a+v*R(.12f,.85f)+side*R(-4,4);
                    Stroke(p,p+v*.12f,R(3,8),R(2,7),202,(int)R(144,230));
                }
            }
        }
        public Color32[] Draw(){
            for(int i=0;i<pixels.Length;i++)pixels[i]=new Color32(112,0,0,0);
            Vector2 root=new Vector2(256,-6),tip=new Vector2(263,452);
            Stroke(root,tip,8,2,68,0);
            for(int i=0;i<17;i++){
                float t=i/17f;
                float sign=(i&1)==0?-1:1;
                Vector2 a=root+(tip-root)*t;
                Vector2 arm=new Vector2(sign*(1-.83f*t)*R(135,194),R(96,158)*(1-.6f*t));
                Stroke(a,a+arm,5,1.4f,65,0);
                for(int j=0;j<7;j++){
                    var p=a+arm*(j/7f);
                    var end=p+arm*.26f+new Vector2(sign*R(-30,34)*(1-t),R(14,48)*(1-.63f*t));
                    Tuft(p,end,1-.48f*t,j<3?.32f:.12f);
                }
                Tuft(a+arm*.76f,a+arm*1.07f,1-t*.58f,.08f);
                Tuft(a,a+new Vector2(R(-17,17),69),1,.26f);
            }
            Tuft(tip-new Vector2(13,28),new Vector2(265,478),1,.07f);
            return pixels;
        }
    }

    public static void Build(Geometry g,int lod,int variant){
        if(!needles){
            needles=new Texture2D(512,512,TextureFormat.RGBA32,true,true);
            needles.name="Fir shoots";
            needles.wrapMode=TextureWrapMode.Clamp;
            needles.filterMode=FilterMode.Trilinear;
            needles.anisoLevel=4;
            needles.SetPixels32(new Sprig().Draw());
            needles.Apply(true,true);
        }
        Shader.SetGlobalTexture("_FirNeedles",needles);
        new Tree(g,lod,variant).Grow();
    }

    sealed class Tree {
        readonly Geometry g;
        readonly int lod,kind,foliage;
        readonly System.Random details;
        readonly float top,radius,clear,snow,lean;
        readonly int levels;
        readonly Vector3 bend;
        readonly float[] rowT={.045f,.24f,.46f,.65f,.82f,.96f};
        public Tree(Geometry geo,int detail,int variant){
            g=geo;lod=detail;kind=variant;
            details=new System.Random(54071+kind*773+lod);
            // Stocky young fir, narrow older spruce, swept alpine fir,
            // mature Norway spruce with long, hanging secondary sprays.
            top=new[]{6.4f,8.35f,7.65f,10.05f}[kind];
            radius=new[]{1.61f,1.53f,1.89f,1.96f}[kind];
            clear=new[]{1.15f,1.63f,1.41f,1.98f}[kind];
            snow=new[]{.63f,.44f,.83f,.58f}[kind];
            lean=new[]{.13f,-.2f,.47f,.085f}[kind];
            levels=new[]{11,13,12,15}[kind];
            foliage=new[]{0x27483d,0x263e34,0x234440,0x344c39}[kind];
            bend=new Vector3(lean,0,lean*.41f);
        }
        float R(float a=0,float b=1){return Rand(details,a,b);}
        Vector3 Stem(float h){
            float v=Max(0,h/top);
            return U*h+bend*(v*v*(.95f+.16f*Sin(v*7)));
        }
        float Reach(float f){
            float u=1-f;
            return radius*Pow(u,kind==1?.69f:kind==3?.76f:.82f)*(.92f+.13f*Sin(f*4.2f));
        }

        void Trunk(){
            int sides=lod==0?13:lod==1?5:3;
            float[] levelsY=lod==0?new[]{-1.08f,.055f,.51f,1.2f,2.4f,top*.62f,top*.87f,top}:
                                  lod==1?new[]{-1f,clear,top}:new[]{-1f,top};
            float baseR=.143f+top*.0055f;
            for(int i=0;i<sides;i++){
                Vector3 a=Rad((2*PI*i)/sides),b=Rad((2*PI*(i+1))/sides);
                float wa=1+.096f*Sin(i*13.39f),wb=1+.096f*Sin(((i+1)%sides)*13.39f);
                int bark=Shade(i%3==0?0x564134:0x493b32,R(.82f,1.18f));
                Vector3 left=Vector3.zero,right=left;
                for(int j=0;j<levelsY.Length;j++){
                    float h=levelsY[j];
                    float width=.014f+baseR*(1-Max(h,0)/top)+.078f*Clamp01(1-Max(0,h)*2);
                    var p=Stem(h);
                    var l=p+a*(wa*width);
                    var r=p+b*(wb*width);
                    if(j>0){
                        g.Quad(left,right,r,l,bark,Wood);
                        if(lod==0&&h<3){
                            float t=R(.13f,.61f);
                            Vector3 d=(a+b)*.0042f;
                            var q=left+(right-left)*t;
                            var u=l+(r-l)*t;
                            g.Tri(q,u+d,q+(right-left)*.29f+d,Shade(bark,R(.51f,.83f)),Wood);
                            g.Tri(q+d,u+(r-l)*.14f,u+d,Shade(bark,1.28f),Wood);
                        }
                    }
                    left=l;right=r;
                }
            }
            if(lod!=0)return;
            for(int i=0;i<(kind==3?15:7);i++){
                float h=clear*R(.61f,1.03f);
                Vector3 a=Stem(h),dir=Rad(R(0,6.28f));
                Vector3 b=a+dir*R(.29f,.83f)-U*R(.09f,.38f);
                var w=Vector3.Cross(U,dir)*.031f;
                g.Tri(a-w,b,a+w,0x352c24,Wood);
                g.Tri(a-U*.034f,b,a+U*.034f,0x483a31,Wood);
                g.Tri(b,Vector3.Lerp(a,b,.72f),b+w*4-U*.114f,0x302722,Wood);
            }
        }

        // Two independent streams keep branch anchors and snow load consistent between LODs.
        public void Grow(){
            Trunk();
            if(lod==2){Far();return;}
            var axis=new System.Random(517+kind*1771);
            for(int i=0;i<levels;i++){
                float f=i/(float)levels;
                float y=clear+(top-clear)*f;
                float phase=2.39996f*i+Rand(axis,-.26f,.26f);
                int count=i<levels/3?7:i<levels-3?6:5;
                if(kind==3||kind==1&&i<levels/3)count--;
                for(int j=0;j<count;j++){
                    float phi=phase+(2*PI*j)/count+Rand(axis,-.22f,.22f);
                    Vector3 dir=Rad(phi),across=Rad(phi+PI*.5f);
                    float height=y+Rand(axis,-.191f,.17f);
                    float reach=Reach(f)*Rand(axis,.76f,1.16f)*(kind==2?1+.13f*dir.x:1);
                    float coat=Clamp01(snow+Rand(axis,-.37f,.29f)+dir.z*.095f+f*.115f);
                    float drop=reach*(Rand(axis,.19f,.43f)+coat*.19f+(kind==3?.093f:0)-f*.43f);
                    float arc=Rand(axis,.06f,.23f);
                    float curve=reach*Rand(axis,-.147f,.147f);
                    float span=.085f+reach*Rand(axis,.19f,.27f);
                    if(Rand(axis)<.063f&&i>0&&i<levels-2)continue;
                    var root=Stem(height);
                    var tip=root+dir*reach+across*curve+U*(arc-drop);
                    if(lod==1)Middle(root,tip,dir,across,span,drop,coat,f);
                    else {
                        Bough(root,dir,across,reach,drop,arc,curve,span,coat,f);
                        // Compact newer shoots fill the core between older branch whorls.
                        Vector3 inner=root-U*.13f;
                        Vector3 upper=inner+U*R(.31f,.68f)+dir*(reach*.35f+.084f);
                        Shoot(inner,upper,across*(.16f+.28f*reach),.92f);
                        Shoot(inner+U*.22f,inner+dir*(reach*.49f+.052f)-U*.13f,
                              across*(.123f+.21f*reach)+U*.19f,.81f);
                    }
                }
            }
            for(int k=0;k<7;k++){
                var a=Stem(top-.54f+k*.055f);
                var d=Rad(k*2.39f);
                var b=a+U*R(.21f,.4f)+d*R(.064f,.187f);
                var l=Vector3.Cross(U,d)*.078f;
                if(lod==0)Shoot(a,b,l,1.04f);
                else g.Tri(a-l,a+l,b,foliage,Wood);
                g.Tri(a-l*.8f+U*.043f,b,a+l*.8f+U*.043f,0xb7d2df,Wood);
            }
        }

        // A crown 120 metres or more away is represented by eight lobes with
        // uneven drooping edges. Light and dark vertices stand for exposure.
        void Far(){
            const int around=4;
            for(int i=0;i<8;i++){
                float f=i*.123f;
                float y=clear+(top-clear)*f;
                int start=g.pos.Count;
                for(int j=0;j<around;j++){
                    var d=Rad((2*PI*j)/around+i*2.39f);
                    float r=Reach(f)*R(.87f,1.19f);
                    var a=Stem(y)+d*r-U*r*R(.14f,.57f);
                    var b=Stem(Min(top,y+(top-clear)*.162f))+d*r*(i==7?.029f:.28f);
                    var normal=(d+U*.42f).normalized;
                    g.Vertex(a,normal,Geometry.Tint(Shade(foliage,R(.89f,1.38f))),new Vector2(0,Wood));
                    g.Vertex(b,normal,Geometry.Tint(Shade(0xbcd8e9,snow*.62f+R(.43f,.73f))),new Vector2(0,Wood));
                }
                for(int j=0;j<around;j++){
                    int a=start+2*j,b=start+2*((j+1)%around);
                    g.Face(a,b,b+1);g.Face(a,b+1,a+1);
                }
            }
        }

        void Middle(Vector3 root,Vector3 tip,Vector3 dir,Vector3 side,float width,float drop,float coat,float f){
            var m=Vector3.Lerp(root,tip,.61f)-U*(.24f*drop);
            var left=m-side*(width*1.17f)-U*R(0,.13f);
            var right=m+side*(width*1.14f)-U*R(.01f,.22f);
            int tint=Shade(foliage,R(.8f,1.14f));
            var ridge=m+U*(width*.31f+.064f);
            var tail=tip+dir*(width*.27f)-U*R(.034f,.17f);
            g.Quad(root,left,tail,right,tint,Wood);
            g.Tri(root+U*(.31f+width*.62f),m-U*(.055f+width*.34f),tail,Shade(tint,.81f),Wood);
            int tone=coat<.19f?Shade(tint,1.32f):Shade(0xc9dfea,Clamp(.51f+.49f*coat+f*.08f,.48f,1.03f));
            Vector3 crest=Vector3.Lerp(m,tip,.87f)+U*.04f;
            Vector3 a=Vector3.Lerp(left,m,.16f)+U*.037f;
            Vector3 b=Vector3.Lerp(right,m,.16f)+U*.037f;
            g.Tri(root,ridge,a,Shade(tone,.81f),Wood);
            g.Tri(root,b,ridge,Shade(tone,.87f),Wood);
            g.Tri(ridge,crest,a,tone,Wood);
            g.Tri(ridge,b,crest,Shade(tone,.96f),Wood);
            if(f<.64f){
                var tiplet=(left+tip)*.5f-side*width*.54f-U*.13f;
                g.Tri(left,tiplet,ridge,Shade(tint,1.17f),Wood);
            }
            if(f<.84f){
                Shoot(m,tail+dir*.14f-U*.126f,side*width*.97f+U*(width*.77f),1.01f);
                Shoot(m-dir*(width*.57f),right+dir*.14f-U*.157f,dir*(width*.72f)-U*.12f,.93f);
            }
        }

        void Shoot(Vector3 root,Vector3 tip,Vector3 span,float brightness){
            int index=g.pos.Count;
            var axis=tip-root;
            Vector3 n=Vector3.Cross(axis,span).normalized;
            if(n.y<0)n=-n;
            var lower=Geometry.Tint(Shade(foliage,.73f*brightness));
            var upper=Geometry.Tint(Shade(foliage,1.29f*brightness));
            g.Vertex(root-span,n,lower,new Vector2(0,-.31f));
            g.Vertex(root+span,n,lower,new Vector2(1,-.31f));
            g.Vertex(tip+span,n,upper,new Vector2(1,-.47f));
            g.Vertex(tip-span,n,upper,new Vector2(0,-.47f));
            g.Face(index,index+1,index+2);
            g.Face(index,index+2,index+3);
        }

        void Bough(Vector3 root,Vector3 dir,Vector3 side,float reach,float drop,float arc,float curve,float span,float load,float f){
            Vector3 Limb(float t){
                return root+dir*(reach*t)+side*(curve*t*t)+U*(arc*t*t*t-drop*t*(2-t));
            }
            int shade=Shade(foliage,R(.72f,1.13f));
            // A bent needle mass under the snow. The lower surface and twig
            // tips remain visible when looking up into the crown.
            Vector3 prevL=root,prevR=root,prevC=root;
            for(int i=0;i<rowT.Length;i++){
                float t=rowT[i];
                float w=span*(.14f+.86f*Sin(PI*t));
                var m=Limb(t);
                var l=m-side*(w*R(.69f,.95f))-U*R(.02f,.109f);
                var r=m+side*(w*R(.70f,.97f))-U*R(.018f,.108f);
                var c=m-U*(w*.34f+.018f);
                if(i==0){
                    g.Tri(root,l,c,0x44332a,Wood);g.Tri(root,c,r,0x4d3e2e,Wood);
                }else{
                    g.Quad(prevC,prevL,l,c,shade,Wood);
                    g.Quad(prevR,prevC,c,r,Shade(shade,.86f),Wood);
                }
                prevL=l;prevR=r;prevC=c;
            }

            // Needle fans hang on both sides. Outer shoots droop, and terminal
            // buds counterturn slightly upward in the newest seasons of growth.
            int pairs=reach>.92f?5:3;
            for(int s=-1;s<=1;s+=2){
                for(int j=0;j<pairs;j++){
                    float t=(j+R(.25f,.53f))*.71f/pairs+.14f;
                    Vector3 a=Limb(t);
                    float width=span*(.48f+Sin(PI*t)*.81f)*R(.79f,1.18f);
                    float sag=width*(R(.14f,.7f)+(kind==3?.41f:0)+.16f*load);
                    Vector3 b=a+side*(s*width)+dir*(reach*R(.14f,.32f))-U*sag;
                    Vector3 fan=Vector3.Cross(U,(b-a)).normalized;
                    Shoot(a,b,(fan+U*R(-.68f,.41f))*(width*R(.42f,.59f)),R(.92f,1.24f));
                    if(j%2==0){
                        var c=Vector3.Lerp(a,b,.35f);
                        Shoot(c,b-dir*.091f-U*(width*.28f),(dir*.39f+U*.24f)*width,.93f);
                    }
                }
            }
            var p=Limb(.7f);
            var end=Limb(1.05f);
            Shoot(p,end,side*(span*.53f),1.21f);
            Shoot(p,end-U*span*.19f,U*(span*.38f),.95f);

            if(load<.12f)return;
            // Uneven snow pillow with a soft crest, blue edges, broken margins
            // and darker snow at the trunk where little skylight reaches.
            int start=g.pos.Count;
            float drift=R(-.2f,.21f);
            float cap=R(.88f,1.12f)*(.73f+.35f*load);
            float length=R(.78f,1.01f);
            for(int i=0;i<rowT.Length;i++){
                float t=rowT[i]*length;
                var m=Limb(t);
                float arch=Sin(rowT[i]*PI);
                float w=span*cap*(.14f+.86f*arch);
                float h=(.039f+span*.43f)*(.57f+.74f*load)*(.17f+.83f*arch)*R(.82f,1.2f);
                float value=(.62f+.37f*Sqrt(t))*(.84f+.17f*load)+f*.058f;
                for(int j=0;j<5;j++){
                    float u=j*.5f-1;
                    float edge=Abs(u);
                    float offset=w*(u*R(.79f,1.08f)+drift*.55f);
                    float high=h*(1-1.42f*u*u)+R(-.019f,.019f);
                    var v=m+side*offset+U*high+dir*(R(-.093f,.088f)*w);
                    Vector3 n=(U*(1-.82f*edge)+side*(u*.97f)+dir*((1-2*t)*drop*.61f+t-.24f)).normalized;
                    float light=value*(1-.19f*edge*edge)*R(.955f,1.03f);
                    var col=Geometry.Tint(Shade(j==2?0xf9fcff:0xd9e8ef,light));
                    g.Vertex(v,n,col,new Vector2(0,Wood));
                    if(i==0||j==0)continue;
                    int corner=start+i*5+j;
                    g.Face(corner-6,corner-1,corner);
                    g.Face(corner-6,corner,corner-5);
                }
            }
            // Smaller pads over exposed side sprays break up the outer edge.
            for(int j=0;j<(load>.62f?3:1);j++){
                float t=R(.38f,.76f);
                var m=Limb(t);
                float s=j==0?-1:j==1?1:R(-1,1);
                Vector3 edge=m+side*(span*s*R(.76f,1.07f))+dir*(reach*R(.033f,.12f))-U*R(.034f,.132f);
                var l=edge-dir*span*.31f;
                var r=edge+dir*span*.36f;
                var c=(m+edge)*.5f+U*span*.29f;
                var lip=edge+side*(span*s*.18f)-U*.052f;
                g.Tri(m,l,c,0x98b1c2,Wood);g.Tri(m,c,r,0xc0d4df,Wood);
                g.Tri(l,lip,c,0x8ca1b1,Wood);g.Tri(lip,r,c,0xb4ccd9,Wood);
            }
        }
    }
}
