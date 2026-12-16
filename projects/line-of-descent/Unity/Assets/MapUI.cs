using UnityEngine;
using static UnityEngine.Mathf;

// Both maps share the simulation's local metric frame. Uphill (-Z) is at the
// top. The cached inset scrolls by UV offset between terrain refreshes.
public sealed class MapUI {
    static Color Ink(int rgb,float alpha=1) {
        return new Color(((rgb>>16)&255)/255f,((rgb>>8)&255)/255f,(rgb&255)/255f,alpha);
    }

    static readonly Color InkDark=Ink(0x091c26,.968f), Cream=Ink(0xfff8e9);
    static readonly Color Mint=Ink(0x70e4d7), Ember=Ink(0xff612b), CaveBlue=Ink(0x7bcfff);
    static readonly Color Pale=Ink(0xb9cfd2);
    readonly Texture2D marker, arrow, peak, camp, arch,runout;
    readonly Texture2D[] looseIcon=new Texture2D[4];
    static readonly string[] LooseNames={"","Лыжи","Сноуборд","Снегоход"};
    static readonly string[] RecoverText={"","Надеть лыжи","Встать на доску","Сесть за руль"};
    static readonly Color LooseTint=Ink(0xffce76),BrokenTint=Ink(0xff8869);
    Texture2D BaseSymbol=>Land.Id==5?runout:camp;
    readonly Relief local=new Relief(144), overview=new Relief(247);
    readonly GUIStyle label=new GUIStyle {alignment=TextAnchor.MiddleLeft,wordWrap=false};
    readonly Land.Prop[] vegetation=new Land.Prop[6500];

    // Small icons drawn at 4x resolution so silhouettes stay sharp after scaling.
    static Texture2D Symbol(int kind) {
        const int n=64;
        var image=new Texture2D(n,n,TextureFormat.RGBA32,false);
        var pixels=new Color32[n*n];
        for(int j=0;j<n;j++)for(int i=0;i<n;i++) {
            float x=Abs((i+.5f)*2/n-1),y=1-(j+.5f)*2/n;
            bool fill=false;
            switch(kind) {
                case 0: fill=x*x+y*y<.962f;break;
                case 1: fill=y>1.99f*x-.969f && y<.42f+.57f*x;break;
                case 2: fill=y>1.49f*x-.88f && y<.64f;break;
                case 3: fill=y>1.53f*x-.83f&&y<.744f&&y<3.86f*x-.048f;break;
                case 4: fill=x*x+(y-.259f)*(y-.259f)<.784f&&y<.561f&&
                             (x*x+(y-.42f)*(y-.42f)>.193f);break;
                case 5: fill=(x<.86f&&Abs(y-.44f)<.115f)||(x<.63f&&Abs(y-.04f)<.1f)||
                             (x<.42f&&Abs(y+.33f)<.088f);break;
                case 6: // Two skis tilted together
                    float ski=Abs(Abs((i+.5f)*2/n-1+.28f*y)-.265f);
                    fill=Abs(y)<.785f&&ski<.121f+(y<-.54f?.026f:0);break;
                case 7: // Board with two bindings
                    float u=((i+.5f)*2/n-1)+y*.43f;
                    float v=Max(0,Abs(y)-.5f);
                    fill=u*u+v*v<.092f&&(Abs(Abs(y)-.24f)>.083f||Abs(u)>.199f);break;
                case 8: // Snowmobile in profile
                    float sx=(i+.5f)*2/n-1;
                    fill=(sx>-.78f&&sx<.78f&&y>.025f&&y<.265f)||
                         (sx>-.68f&&sx<.03f&&y>-.18f&&y<=.08f)||
                         (sx>-.68f&&sx<.09f&&Abs(y-.475f)<.129f)||
                         (sx>.26f&&sx<.87f&&Abs(y-.475f)<.078f)||
                         (Abs(sx-.48f)<.094f&&y>.12f&&y<.52f)||
                         (sx>0&&sx<.7f&&y<.17f&&y>(sx-.62f)*.68f)||
                         (Abs(sx-.26f-.36f*y)<.096f&&y>-.55f&&y<0)||
                         (Abs(sx)<.18f&&Abs(y+.52f)<.078f);break;
            }
            pixels[j*n+i]=new Color32(255,255,255,fill?(byte)255:(byte)0);
        }
        image.SetPixels32(pixels);
        image.wrapMode=TextureWrapMode.Clamp;
        image.Apply(false,true);
        return image;
    }
    public MapUI() {
        marker=Symbol(0);arrow=Symbol(1);peak=Symbol(2);camp=Symbol(3);arch=Symbol(4);runout=Symbol(5);
        for(int i=1;i<=3;i++)looseIcon[i]=Symbol(5+i);
    }

    sealed class Relief {
        readonly int samples, resolution;
        readonly Land.Sample[] raw;
        readonly Color32[] pixels;
        readonly Texture2D chart;
        int site=-1;
        float centerX,centerZ,span;
        public Relief(int n) {
            samples=n;
            resolution=(samples-3)*2;
            raw=new Land.Sample[n*n];
            pixels=new Color32[resolution*resolution];
            chart=new Texture2D(resolution,resolution,TextureFormat.RGBA32,false);
            chart.wrapMode=TextureWrapMode.Clamp;
            chart.filterMode=FilterMode.Bilinear;
        }
        public void Render(Rect rect,Vector2 center,float metresPerPixel,bool detail,Land.Prop[] trees) {
            float crop=Max(rect.height,rect.width)*metresPerPixel;
            float nextSpan=crop*(detail?1.39f:1.28f);
            float margin=(nextSpan-crop)*.475f;
            if(site!=Land.Id||Abs(span-nextSpan)>.1f||
               Abs(centerX-center.x)>margin||Abs(centerZ-center.y)>margin){
                site=Land.Id;
                span=nextSpan;
                centerX=center.x;
                centerZ=center.y;
                Fill(nextSpan<=424,trees);
            }
            float w=rect.width*metresPerPixel/span,h=rect.height*metresPerPixel/span;
            Rect source=new Rect(.5f+(center.x-centerX)/span-w*.5f,
                                 .5f-(center.y-centerZ)/span-h*.5f,w,h);
            GUI.color=Color.white;
            GUI.DrawTextureWithTexCoords(rect,chart,source);
        }

        void Fill(bool detail,Land.Prop[] trees) {
            float step=span/(samples-3);
            float x0=centerX-span*.5f,z0=centerZ-span*.5f;
            Land.Grid(x0-step,z0-step,step,samples,raw);
            float interval=span<108?2:span<275?5:span<700?10:span<1800?25:span<3600?50:span<7600?100:200;
            var shadow=Ink(0x0c2434);
            var ridge=Ink(0x649097);
            var contour=Ink(0xc3dbd1);
            var highSnow=Ink(0xafd6de);
            var mineral=Ink(0x516374);
            var ice=Ink(0x3c9bb8);
            for(int j=0;j<resolution;j++) {
                int row=1+j/2;
                float tz=j%2==0?.25f:.75f;
                for(int i=0;i<resolution;i++) {
                    int k=row*samples+i/2+1;
                    float tx=i%2==0?.25f:.75f;
                    float a=raw[k].y,b=raw[k+1].y,c=raw[k+samples].y,d=raw[k+samples+1].y;
                    float height=Lerp(Lerp(a,b,tx),Lerp(c,d,tx),tz);
                    float dx=Lerp(b-a,d-c,tz)/step;
                    float dz=Lerp(c-a,d-b,tx)/step;
                    float slope=Sqrt(dx*dx+dz*dz);
                    float shade=Clamp01(.45f+(.60f*dx+.71f*dz)/Sqrt(1+slope*slope));
                    Color tone=Color.LerpUnclamped(shadow,ridge,shade);
                    float high=Clamp01((height-Land.Camp.y)/Max(1,Land.Peaks[Land.Id]-Land.Camp.y));
                    if(!detail)tone=Color.LerpUnclamped(tone,highSnow,.31f*high*high);
                    int material=raw[k].mat;
                    if(material==3&&span<940)tone=Color.Lerp(tone,ice,.56f);
                    if(detail&&material==4)tone=Color.Lerp(tone,mineral,.58f);
                    float index=Round(height/interval);
                    float gap=Abs(height-interval*index);
                    float thick=Max(.012f,Min(.42f*interval,slope*step*.62f));
                    float opacity=Clamp01(1-gap/thick)*(index%5==0?.56f:.26f);
                    pixels[(resolution-1-j)*resolution+i]=Color.LerpUnclamped(tone,contour,opacity);
                }
            }
            if(detail) {
                int count=Land.GetProps(centerX,centerZ,span*.72f,trees,trees.Length);
                Color32 treeInk=Ink(0x75b099);
                Color32 stoneInk=Ink(0x93a4ad);
                Color32 glacierInk=Ink(0x79c6e7);
                Color32 darkInk=Ink(0x10212e);
                for(int i=0;i<count;i++) {
                    var item=trees[i];
                    int x=(int)((item.pos.x-x0)*resolution/span);
                    int y=resolution-1-(int)((item.pos.z-z0)*resolution/span);
                    if(x<1||x>=resolution-1||y<1||y>=resolution-1)continue;
                    int k=y*resolution+x;
                    if(item.kind==0){
                        pixels[k-1]=pixels[k+1]=pixels[k]=pixels[k+resolution]=treeInk;
                        pixels[k-resolution]=darkInk;
                    }else{
                        int size=Clamp(RoundToInt(item.radius*resolution/span),1,7);
                        var tint=item.kind==3?glacierInk:stoneInk;
                        for(int dz=-size;dz<=size;dz++){
                            if(y+dz<0||y+dz>=resolution)continue;
                            int edge=RoundToInt(Sqrt(size*size-dz*dz));
                            for(int dx=-edge;dx<=edge;dx++){
                                if(x+dx<0||x+dx>=resolution)continue;
                                pixels[k+dz*resolution+dx]=dz*2+dx< -size?darkInk:tint;
                            }
                        }
                    }
                }
            }
            chart.SetPixels32(pixels);
            chart.Apply(false,false);
        }
    }

    // Each chart has its own pan/scale. The inset follows the player again
    // when the map closes but retains its selected width on the in-game HUD.
    int region=-1,drag,frame=-999;
    bool freeView;
    float overviewScale,localWidth,fontScale=1;
    Vector2 overviewCenter,insetOffset,dragPoint,dragCenter;
    static Color Muted=Ink(0x23505b),Water=Ink(0x0d2937,.94f);

    static void Fill(Rect area,Color color) {
        GUI.color=color;
        GUI.DrawTexture(area,Texture2D.whiteTexture);
        GUI.color=Color.white;
    }
    static void RoundPanel(Rect area,float radius,Color color){
        GUI.DrawTexture(area,Texture2D.whiteTexture,ScaleMode.StretchToFill,true,0,color,0,radius);
    }
    void Text(float x,float y,string value,int size,Color color,bool bold=false,int anchor=0) {
        label.fontSize=RoundToInt(size*fontScale);
        label.fontStyle=bold?FontStyle.Bold:FontStyle.Normal;
        label.alignment=anchor==2?TextAnchor.MiddleRight:anchor==1?TextAnchor.MiddleCenter:TextAnchor.MiddleLeft;
        label.normal.textColor=color;GUI.color=Color.white;
        var prev=GUI.matrix;GUI.matrix=Matrix4x4.identity;
        GUI.Label(new Rect(Round((x-anchor*310)*fontScale),Round((y-28)*fontScale),Round(620*fontScale),Round(56*fontScale)),value,label);
        GUI.matrix=prev;
    }
    static void Icon(Vector2 center,float size,Texture image,Color color) {
        GUI.color=color;
        GUI.DrawTexture(new Rect(center.x-size*.5f,center.y-size*.5f,size,size),image);
        GUI.color=Color.white;
    }
    void Point(Vector2 point,Texture2D image,Color color,float size) {
        Icon(point,size+5,marker,InkDark);
        Icon(point,size,image,color);
    }
    static bool ShowLoose(Movement p)=>p.HasLoose&&p.fallen==0&&p.crashGear>=1&&p.crashGear<=3;
    static string LooseMetres(Movement p){
        float m=Max(0,p.LooseDistance);
        return m<10?m.ToString("0.0")+" м":m<1000?RoundToInt(m)+" м":(m*.001f).ToString("0.00")+" км";
    }
    void GearPoint(Rect area,Movement p,Vector2 actual,Vector2 rider){
        // At low zoom gear often projects inside the rider marker. Keep both
        // readable without changing the distance shown in the legend.
        var d=actual-area.center;
        float k=Max(1,Max(Abs(d.x)/(area.width*.5f-16),Abs(d.y)/(area.height*.5f-16)));
        var at=area.center+d/k;
        if((at-rider).sqrMagnitude<29*29){
            var away=at-rider;
            if(away.sqrMagnitude<.002f)away=Vector2.right;
            var offset=away.normalized*31;
            var safe=new Rect(area.x+14,area.y+14,area.width-28,area.height-28);
            at=safe.Contains(rider+offset)?rider+offset:Vector2.MoveTowards(rider,area.center,31);
        }
        if(at.x<area.x+74&&at.y>area.yMax-42)at.y=area.yMax-47;
        if(area.width>400&&at.x<area.x+60&&at.y<area.y+104)at.x=area.x+64;
        var tint=p.Critical(p.crashGear)?BrokenTint:LooseTint;
        if(k>1)Icon(at,26,marker,tint);
        Point(at,looseIcon[p.crashGear],tint,18);
    }
    void GearStatus(Movement p,float x,float y){
        bool broken=p.Critical(p.crashGear);
        var tint=broken?BrokenTint:LooseTint;
        bool action=broken||p.CanRecover;
        RoundPanel(new Rect(x,y,192,action?66:34),8,InkDark);
        Icon(new Vector2(x+18,y+17),19,looseIcon[p.crashGear],tint);
        Text(x+35,y+16,LooseNames[p.crashGear],15,Cream,true);
        Text(x+181,y+16,LooseMetres(p),14,tint,true,2);
        if(!action)return;
        RoundPanel(new Rect(x+10,y+35,24,22),4,tint);
        Text(x+22,y+46,broken?"B":"E",14,InkDark,true,1);
        Text(x+43,y+46,broken?"Нужен ремонт":RecoverText[p.crashGear],15,tint,true);
    }

    static Vector2 Pos(Movement p)=>new Vector2(p.pos.x,p.pos.z);
    static Vector2 ClampCenter(Vector2 center){
        return new Vector2(Clamp(center.x,-11200,11200),Clamp(center.y,-11200,Land.Length+11200));
    }
    static float BaseScale(Rect rect,Movement p){
        float width=Max(260,Abs(p.pos.x)+75),height=Max(Land.Length*.5f,Abs(p.pos.z-Land.Length*.5f));
        return Max(2*width/(rect.width-140),2*height/(rect.height-110));
    }
    float LocalSpan(Movement p){
        return localWidth>0?localWidth:Land.Id!=5&&(p.pos-Land.Camp).sqrMagnitude<29*29?74:151;
    }
    void Reset(bool inset,Rect area,Movement p){
        drag=0;
        if(inset){localWidth=0;insetOffset=Vector2.zero;}
        else{freeView=false;overviewScale=BaseScale(area,p);overviewCenter=new Vector2(0,Land.Length*.5f);}
    }
    void Wheel(Rect area,bool inset,Movement p,Vector2 focus,float factor){
        drag=0;
        Vector2 delta=focus-area.center;
        if(inset){
            float next=Clamp(LocalSpan(p)*factor,24,280);
            insetOffset=ClampCenter(Pos(p)+insetOffset+delta*((LocalSpan(p)-next)/area.width))-Pos(p);
            localWidth=next;
        }else{
            float next=Clamp(overviewScale*factor,46f/area.width,Max(BaseScale(area,p),Min(35000f/area.width,2*BaseScale(area,p))));
            overviewCenter=ClampCenter(overviewCenter+delta*(overviewScale-next));
            overviewScale=next;freeView=true;
        }
    }
    void Interact(Rect primary,Rect nearby,Rect reset,Rect player,Rect plus,Rect minus,Movement p){
        var e=Event.current;
        var m=e.mousePosition;
        bool inset=nearby.Contains(m),onMap=primary.Contains(m)||inset;
        var area=inset?nearby:primary;
        if(e.rawType==EventType.MouseUp||e.rawType==EventType.MouseLeaveWindow||e.type==EventType.Ignore)drag=0;
        if(e.type==EventType.KeyDown&&e.keyCode==KeyCode.Home){
            Reset(false,primary,p);Reset(true,nearby,p);e.Use();return;
        }
        if(e.type==EventType.ScrollWheel&&onMap){
            Wheel(area,inset,p,m,Pow(1.088f,Clamp(e.delta.y,-8,8)));
            e.Use();return;
        }
        if(e.type==EventType.MouseDown&&e.button==0){
            if(reset.Contains(m)){Reset(false,primary,p);Reset(true,nearby,p);}
            else if(player.Contains(m)){
                drag=0;overviewCenter=Pos(p);freeView=true;
                overviewScale=Min(overviewScale,360/primary.width);insetOffset=Vector2.zero;
            }else if(plus.Contains(m)||minus.Contains(m)){
                Wheel(primary,false,p,primary.center,plus.Contains(m)?.68f:1/.68f);
            }else if(onMap){
                if(e.clickCount==2)Reset(inset,area,p);
                else{
                    drag=inset?2:1;
                    dragPoint=m;dragCenter=inset?Pos(p)+insetOffset:overviewCenter;
                }
            }else return;
            e.Use();return;
        }
        if(e.type==EventType.MouseDrag&&e.button==0&&drag!=0){
            if(drag==2){
                insetOffset=ClampCenter(dragCenter-(m-dragPoint)*(LocalSpan(p)/nearby.width))-Pos(p);
            }else{
                overviewCenter=ClampCenter(dragCenter-(m-dragPoint)*overviewScale);freeView=true;
            }
            e.Use();
        }
    }
    void Button(Rect r,string value,bool accent=false){
        bool hovered=r.Contains(Event.current.mousePosition);
        RoundPanel(r,6,hovered?Mint:accent?Muted:Water);
        Text(r.center.x,r.center.y,value,value.Length==1?24:15,hovered?InkDark:Cream,true,1);
    }
    void Bearing(Rect area,Vector2 target,Texture2D icon,Color color,float size){
        Vector2 v=target-area.center;
        float k=Max(Abs(v.x)/(area.width*.5f-13),Abs(v.y)/(area.height*.5f-13));
        if(k>1)Point(area.center+v/k,icon,color,size);
    }
    void Tag(Rect area,Vector2 destination,Texture2D icon,string name,Color tint){
        if(!area.Contains(destination))return;
        float width=name=="Вершина"?84:68;
        float x=destination.x+width+28<area.xMax?destination.x+18:destination.x-18-width;
        RoundPanel(new Rect(x,destination.y-12,width,24),5,Ink(0x061924,.79f));
        Text(x+width*.5f,destination.y,name,14,tint,true,1);
        Point(destination,icon,tint,19);
    }
    void ShowScale(Rect rect,float scale,bool inset){
        float span=scale*(inset?rect.width*.19f:rect.width*.146f);
        float unit=Pow(10,Floor(Log10(Max(.1f,span))));
        float metres=unit*(span>=5*unit?5:span>=2*unit?2:1);
        float width=metres/scale;
        string caption=metres>=1000?(metres/1000).ToString("0.#")+" км":RoundToInt(metres)+" м";
        float left=rect.x+10,baseline=rect.yMax-9;
        RoundPanel(new Rect(left-5,baseline-24,Max(width+11,inset?47:63),30),4,Ink(0x061924,.82f));
        Fill(new Rect(left,baseline,width,1.8f),Cream);
        Fill(new Rect(left,baseline-3,1.5f,4),Cream);
        Fill(new Rect(left+width-1.5f,baseline-3,1.5f,4),Cream);
        Text(left,baseline-13,caption,inset?12:14,Cream,true);
    }
    void Map(Rect area,Movement p,bool detailed,bool full) {
        Vector2 center=detailed?Pos(p)+(full?insetOffset:Vector2.zero):overviewCenter;
        float scale=detailed?LocalSpan(p)/area.width:overviewScale;
        Vector2 Project(Vector3 point){
            return area.center+(new Vector2(point.x,point.z)-center)/scale;
        }
        RoundPanel(new Rect(area.x-4,area.y-4,area.width+8,area.height+8),5,InkDark);
        (detailed?local:overview).Render(area,center,scale,detailed,vegetation);
        var bounds=new Rect(area.x+14,area.y+14,area.width-28,area.height-28);
        Vector2 summit=Project(Vector3.zero),baseCamp=Project(Land.Camp),cave=Project(Land.Door);
        if(detailed){
            if(bounds.Contains(summit))Point(summit,peak,Cream,15);
            if(Land.Id==5){
                if(bounds.Contains(baseCamp))Point(baseCamp,runout,Mint,16);
            }else{
                foreach(var offset in Scenery.Tents){
                    var tent=Project(Land.Camp+offset);
                    if(bounds.Contains(tent))Point(tent,camp,Mint,13);
                }
                foreach(var fire in Scenery.Stove){
                    var location=Project(Land.Camp+fire);
                    if(bounds.Contains(location))Point(location,marker,Ink(0xffb965),5);
                }
            }
        }else{
            Tag(bounds,summit,peak,"Вершина",Cream);
            Tag(bounds,baseCamp,BaseSymbol,Land.Id==5?"Выкат":"Лагерь",Mint);
        }
        Bearing(area,baseCamp,BaseSymbol,Mint,13);
        Bearing(area,summit,peak,Cream,13);
        if(Land.Id!=5&&p.discovered&&bounds.Contains(cave)){
            if(!detailed&&Vector2.Distance(cave,baseCamp)<23)cave.x-=23;
            if(bounds.Contains(cave))Point(cave,arch,CaveBlue,17);
        }
        Vector2 rider=Project(p.pos);
        if(bounds.Contains(rider)){
            Icon(rider,29,marker,InkDark);
            var prev=GUI.matrix;
            GUI.matrix=prev*Matrix4x4.TRS(new Vector3(rider.x,rider.y,0),Quaternion.Euler(0,0,180-p.heading),Vector3.one)*Matrix4x4.Translate(new Vector3(-rider.x,-rider.y,0));
            Icon(rider,22,arrow,Ember);
            GUI.matrix=prev;
        }else Bearing(area,rider,marker,Ember,10);
        ShowScale(area,scale,detailed);
        if(ShowLoose(p))GearPoint(area,p,Project(p.LoosePosition),rider);
    }
    void CursorMark(Vector2 m,bool hand){
        Icon(m,hand?13:10,marker,InkDark);
        Icon(m,hand?8:6,marker,hand?Ember:Cream);
        if(!hand)return;
        Fill(new Rect(m.x-11,m.y-.85f,5,1.7f),Cream);
        Fill(new Rect(m.x+6,m.y-.85f,5,1.7f),Cream);
        Fill(new Rect(m.x-.85f,m.y-11,1.7f,5),Cream);
        Fill(new Rect(m.x-.85f,m.y+6,1.7f,5),Cream);
    }
    public void Draw(Movement p,bool full,float w,float h,Font font){
        var e=Event.current;
        var tint=GUI.color;
        label.font=font;
        fontScale=Screen.width/w;
        if(region!=Land.Id){region=Land.Id;localWidth=0;freeView=false;insetOffset=Vector2.zero;drag=0;}
        if(!full){
            drag=0;insetOffset=Vector2.zero;
            if(e.type==EventType.Repaint){
                Map(new Rect(w-214,30,184,184),p,true,false);
                if(ShowLoose(p))GearStatus(p,w-218,224);
            }
            GUI.color=tint;return;
        }
        float width=Min(1190,w-56),height=Min(840,h-52);
        float x=(w-width)/2,y=(h-height)/2,r=x+width,b=y+height,side=r-292;
        Rect primary=new Rect(x+28,y+83,width-354,height-156);
        Rect nearby=new Rect(side,y+116,264,264);
        Rect back=new Rect(r-145,y+21,118,39),player=new Rect(r-269,y+21,115,39);
        Rect plus=new Rect(primary.x+12,primary.y+12,35,35),minus=new Rect(primary.x+12,primary.y+52,35,35);
        if(!freeView){
            overviewScale=BaseScale(primary,p);
            overviewCenter=new Vector2(0,Land.Length*.5f);
        }
        if(frame<Time.frameCount-1)drag=0;
        frame=Time.frameCount;
        Interact(primary,nearby,back,player,plus,minus,p);
        if(e.type!=EventType.Repaint)return;
        Fill(new Rect(0,0,w,h),Ink(0x02101a,.7f));
        RoundPanel(new Rect(x,y,width,height),16,InkDark);
        Text(x+27,y+39,Land.Names[Land.Id],30,Cream,true);
        float regionX=x+(Land.Id==5?301:196);
        Text(regionX,y+42,Land.Areas[Land.Id],17,Pale);
        Button(player,"К игроку",true);Button(back,"Сбросить");
        Map(primary,p,false,true);
        Button(plus,"+");Button(minus,"−");
        Text(side,y+91,"Мини-карта",18,Cream,true);
        Text(side+264,y+91,RoundToInt(LocalSpan(p))+" м",15,Pale,false,2);
        Map(nearby,p,true,true);
        float top=y+416;
        Point(new Vector2(side+11,top),arrow,Ember,17);
        Text(side+35,top,"Высота",16,Pale);
        Text(side+264,top,RoundToInt(p.pos.y)+" м",17,Cream,true,2);
        Point(new Vector2(side+11,top+40),peak,Cream,17);
        Text(side+35,top+40,"Вершина",16,Pale);
        Text(side+264,top+40,RoundToInt(Land.Peaks[Land.Id])+" м",17,Cream,true,2);
        Point(new Vector2(side+11,top+80),BaseSymbol,Mint,17);
        Text(side+35,top+80,Land.Id==5?"До выката":"До лагеря",16,Pale);
        Text(side+264,top+80,RoundToInt(Vector2.Distance(Pos(p),new Vector2(0,Land.Length)))+" м",17,Mint,true,2);
        if(Land.Id!=5&&p.discovered){
            Point(new Vector2(side+11,top+120),arch,CaveBlue,17);
            Text(side+35,top+120,"Пещера",16,Pale);
            Text(side+264,top+120,RoundToInt(Vector2.Distance(Pos(p),new Vector2(Land.Door.x,Land.Door.z)))+" м",17,CaveBlue,true,2);
        }
        if(ShowLoose(p)){
            float row=top+(p.discovered&&Land.Id!=5?160:120);
            bool broken=p.Critical(p.crashGear);
            var gearColor=broken?BrokenTint:LooseTint;
            Point(new Vector2(side+11,row),looseIcon[p.crashGear],gearColor,19);
            Text(side+35,row,LooseNames[p.crashGear],16,gearColor,true);
            Text(side+264,row,LooseMetres(p),16,gearColor,true,2);
            if(broken)Text(side+35,row+24,"Критический износ",14,gearColor);
        }
        Vector2 cursor=e.mousePosition;
        if(primary.Contains(cursor)&&!plus.Contains(cursor)&&!minus.Contains(cursor)){
            Vector2 location=overviewCenter+(cursor-primary.center)*overviewScale;
            float elevation=Land.Height(location.x,location.y);
            var box=new Rect(primary.xMax-178,primary.yMax-39,166,30);
            RoundPanel(box,5,Water);
            Text(box.x+11,box.center.y,"Под курсором",13,Pale);
            Text(box.xMax-10,box.center.y,RoundToInt(elevation)+" м",14,Cream,true,2);
        }
        Fill(new Rect(x+27,b-50,width-54,1),Muted);
        Text(x+28,b-26,"ЛКМ   Перемещение       Колесо   Масштаб       Home   Сбросить",15,Pale,true);
        Text(r-28,b-26,"M   Закрыть карту",15,Cream,true,2);
        CursorMark(cursor,drag!=0);
        GUI.color=tint;
    }
}

