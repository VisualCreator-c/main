using UnityEngine;
using System.Collections.Generic;
using static UnityEngine.Mathf;
using static UnityEngine.Vector3;

public class Scenery {
 readonly Geometry g=new Geometry();
 const int Snow=0xeaf5ff,Steel=0x304257,Oak=0x764331,Dark=0x18202d,Amber=0xffb546;
 System.Random rng;
 float R(float a,float b)=>a+(b-a)*(float)rng.NextDouble();
 static Vector3 Rad(float a)=>new Vector3(Sin(a),0,Cos(a));
 readonly Land.Prop[] nearby=new Land.Prop[40000];
 class Group{
  public Mesh mesh;
  public readonly List<Matrix4x4> instances=new List<Matrix4x4>();
 }
 readonly List<Group> groups=new List<Group>();
 readonly Matrix4x4[] batch=new Matrix4x4[1023];
 Vector3 last;
 MeshFilter campMesh;
 public static readonly Vector3[] Tents={new Vector3(8,0,-6),new Vector3(-9,0,3),new Vector3(9,0,8)};
 public static readonly Vector3 Hut=new Vector3(-14,0,-11);
 public static readonly Vector3 TreePos=new Vector3(3.9f,0,2.1f);
 public static readonly Vector3[] Stove={new Vector3(-3.8f,0,-5),new Vector3(1,0,11)};
 public static readonly Vector3[] Lamp={new Vector3(-5,0,-13),new Vector3(5,0,-16),new Vector3(-4,0,10)};
 public static Quaternion TentRot(int t)=>Quaternion.LookRotation(-Tents[t],up);
 public static Vector3 TentLocal(Vector3 p,int t)=>Quaternion.Inverse(TentRot(t))*(p-Land.Camp-Tents[t]);
 public static int Shelter(Vector3 p){
  if(Land.Id==5||(p-Land.Camp).sqrMagnitude>625)return -1;
  for(int t=0;t<Tents.Length;t++){
   Vector3 a=TentLocal(p,t);
   if(Abs(a.x)<2.5f&&Abs(a.z)<2.45f)return t;
  }
  return -1;
 }
 public static bool Hits(Vector3 p,bool sled=false){
  Vector3 q=p-Land.Camp;
  if(Land.Id==5||q.sqrMagnitude>1024)return false;
  float r=sled?.58f:.28f;
  Vector3 d=q-Hut;
  if(Land.Id<=2&&Abs(d.x)<4.4f+r&&Abs(d.z)<3.15f+r)return true;
  if(Land.Id<=2&&(q-TreePos).sqrMagnitude<1.6f)return true;
  foreach(Vector3 fire in Stove)if((q-fire).sqrMagnitude<1.55f)return true;
  foreach(Vector3 lamp in Lamp)if((q-lamp).sqrMagnitude<.27f)return true;
  for(int t=0;t<Tents.Length;t++){
   var a=TentLocal(p,t);float x=Abs(a.x);
   if(x>2.65f+r||Abs(a.z)>2.58f+r)continue;
   if(sled||x>2.57f-r||a.z< -2.54f+r||a.z>2.46f-r&&x>1.17f-r)return true;
   if(a.z<.55f&&x>1.47f)return true;
   if(a.z< -1.32f)return true;
  }
  return false;
 }
 public Scenery(){
  Geometry.Shared.enableInstancing=true;
  for(int kind=0;kind<4;kind++)for(int lod=0;lod<3;lod++)for(int variant=0;variant<4;variant++){
   rng=new System.Random(6381+variant);
   if(kind==0)Conifers.Build(g,lod,variant);
   else Stonefield.Build(g,kind,lod,variant);
   var filter=g.Apply(null,"Model");
   var mesh=filter.sharedMesh;
   filter.gameObject.SetActive(false);Object.Destroy(filter.gameObject);
   groups.Add(new Group{mesh=mesh});
  }
 }
 public void Reset(){
  rng=new System.Random(7713);
  last=Vector3.one*90000;
  if(Land.Id==5){if(campMesh)campMesh.gameObject.SetActive(false);return;}
  BuildCamp();
  campMesh=g.Apply(campMesh,"Expedition base");
  campMesh.gameObject.SetActive(true);
  campMesh.transform.position=Land.Camp;
 }
 public void Draw(Vector3 center,bool detail){
  if((center-last).sqrMagnitude>36){
   last=center;
   float radius=detail?345:230;
   foreach(var group in groups)group.instances.Clear();
   int n=Land.GetProps(center.x,center.z,radius,nearby,nearby.Length);
   for(int i=0;i<n;i++){
    var prop=nearby[i];
    float d=(prop.pos-center).sqrMagnitude;
    int lod=d<(detail?1120:405)?0:d<(detail?12000:5700)?1:2;
    int variant=prop.seed&3;
    int key=prop.kind*12+lod*4+variant;
    groups[key].instances.Add(Matrix4x4.TRS(prop.pos,Quaternion.Euler(0,prop.yaw*Rad2Deg,0),one*prop.scale));
   }
  }
  for(int i=0;i<groups.Count;i++){
   var group=groups[i];
   var shadows=i%12<8?UnityEngine.Rendering.ShadowCastingMode.TwoSided:UnityEngine.Rendering.ShadowCastingMode.Off;
   for(int offset=0;offset<group.instances.Count;offset+=1023){
    int count=Min(1023,group.instances.Count-offset);
    group.instances.CopyTo(offset,batch,0,count);
    Graphics.DrawMeshInstanced(group.mesh,0,Geometry.Shared,batch,count,null,shadows,true,0,null,UnityEngine.Rendering.LightProbeUsage.Off);
   }
  }
 }
 void Box(Vector3 o,Vector3 dim,int col,float glow=0,Quaternion? rot=null){
  Quaternion q=rot??Quaternion.identity;
  Vector3 x=q*right*dim.x*.5f,y=q*up*dim.y*.5f,z=q*forward*dim.z*.5f;
  g.Quad(o-x-y+z,o+x-y+z,o+x+y+z,o-x+y+z,col,glow);
  g.Quad(o+x-y-z,o-x-y-z,o-x+y-z,o+x+y-z,col,glow);
  g.Quad(o+x-y+z,o+x-y-z,o+x+y-z,o+x+y+z,col,glow);
  g.Quad(o-x-y-z,o-x-y+z,o-x+y+z,o-x+y-z,col,glow);
  g.Quad(o-x+y+z,o+x+y+z,o+x+y-z,o-x+y-z,col,glow);
  g.Quad(o-x-y-z,o+x-y-z,o+x-y+z,o-x-y+z,col,glow);
 }
 void Rod(Vector3 a,Vector3 b,float ra,float rb,int col,int count=7,float glow=0){
  Quaternion rot=Quaternion.FromToRotation(up,b-a);
  Vector3 d=rot*forward;
  for(int i=1;i<=count;i++){
   Vector3 e=rot*Rad(i*PI*2/count);
   g.Quad(a+d*ra,a+e*ra,b+e*rb,b+d*rb,col,glow);
   if(rb>0)g.Tri(b,b+d*rb,b+e*rb,col,glow);
   d=e;
  }
 }
 void Tent(int t){
  Quaternion rot=TentRot(t);
  Vector3 P(float x,float y,float z)=>Tents[t]+rot*new Vector3(x,y,z);
  void Block(float x,float y,float z,float w,float h,float d,int col,float glow=0){
   Box(P(x,y,z),new Vector3(w,h,d),col,glow,rot);
  }
  int fabric=t==1?0xc64a27:0xf09828;
  Vector3[] arch={new Vector3(-2.6f,-.2f,0),new Vector3(-2.6f,1.61f,0),new Vector3(-2.01f,2.59f,0),new Vector3(-.84f,3.04f,0),
   new Vector3(.84f,3.04f,0),new Vector3(2.01f,2.59f,0),new Vector3(2.6f,1.61f,0),new Vector3(2.6f,-.2f,0)};
  for(int i=0;i<arch.Length-1;i++){
   Vector3 u=arch[i],v=arch[i+1];
   Vector3 A(float z)=>P(u.x,u.y,z);
   Vector3 B(float z)=>P(v.x,v.y,z);
   g.Quad(A(-2.5f),B(-2.5f),B(2.5f),A(2.5f),fabric);
   g.Tri(A(-2.5f),B(-2.5f),P(0,.01f,-2.5f),fabric);
   if(i>=2&&i<=4)g.Quad(A(-2.54f)+up*.069f,B(-2.54f)+up*.069f,B(2.54f)+up*.069f,A(2.54f)+up*.069f,Snow);
   for(int j=-2;j<=2;j++)Rod(A(j*1.25f),B(j*1.25f),.048f,.048f,Dark);
  }
  for(int sign=-1;sign<=1;sign+=2){
   float s=sign;
   g.Quad(P(1.14f*s,0,2.5f),P(2.6f*s,0,2.5f),P(2.6f*s,1.61f,2.5f),P(1.14f*s,2.24f,2.5f),fabric);
   g.Tri(P(2.6f*s,1.61f,2.5f),P(2.01f*s,2.59f,2.5f),P(1.14f*s,2.24f,2.5f),fabric);
   g.Tri(P(2.01f*s,2.59f,2.5f),P(.84f*s,3.04f,2.5f),P(1.14f*s,2.24f,2.5f),fabric);
   Rod(P(1.16f*s,0,2.5f),P(1.16f*s,2.26f,2.5f),.08f,.08f,Dark);
   Block(1.97f*s,.25f,-.33f,1.01f,.43f,2.05f,Oak);
   Block(1.97f*s,.55f,-.33f,1.05f,.19f,2.13f,sign>0?0x3e8983:0x9e4439);
   Block(1.97f*s,.74f,-1,1.01f,.21f,.54f,0xebe0c7);
   Block(2.57f*s,1.37f,0,.068f,.59f,1.43f,0xffaa4d,1);
   for(int i=0;i<6;i++)Block(2.57f*s,1.37f,-.72f+i*.29f,.08f,.62f,.034f,Dark);
  }
  g.Quad(P(-1.14f,2.24f,2.5f),P(-.84f,3.04f,2.5f),P(.84f,3.04f,2.5f),P(1.14f,2.24f,2.5f),fabric);
  Block(0,.015f,0,5.1f,.03f,5,0x403332);
  Block(0,.04f,0,2.61f,.025f,3.89f,0x963c26);
  for(int i=-4;i<=4;i++)Block(0,.058f,i*.392f,2.61f,.008f,.061f,0xe29d4f);
  Block(0,.36f,-1.92f,1.23f,.7f,.78f,Dark);
  Block(0,.81f,-1.55f,.81f,.5f,.088f,0xff7629,1);
  Block(0,1.09f,-1.9f,1.32f,.11f,.88f,Steel);
  Rod(P(.37f,1.1f,-2),P(.37f,3.66f,-2),.12f,.12f,Steel);
  Rod(P(-.24f,1.12f,-1.85f),P(-.24f,1.45f,-1.85f),.26f,.18f,0x68a6ab,12);
  Rod(P(-.32f,1.21f,-1.84f),P(-.59f,1.44f,-1.82f),.13f,.043f,0x68a6ab);
  for(int k=0;k<2;k++)Rod(P(.77f+k*.25f,.69f,-1.69f),P(.77f+k*.25f,.89f,-1.69f),.087f,.099f,Snow);
  Block(.92f,.33f,-1.86f,.55f,.68f,.6f,Oak);
  Rod(P(0,2.52f,0),P(0,3,0),.026f,.026f,Dark);
  Rod(P(0,2.24f,0),P(0,2.52f,0),.13f,.13f,Amber,10,1);
 }
 void BuildCamp(){
  for(int i=0;i<Tents.Length;i++)Tent(i);
  if(Land.Id<=2){
   for(int i=0;i<18;i++)Box(Hut+up*(.1f+i*.217f),new Vector3(8.7f,.208f,6.21f),i%2==0?Oak:0x884f35);
   for(int s=-1;s<=1;s+=2){
    var q=Quaternion.Euler(0,0,-s*28);
    Box(Hut+new Vector3(s*2.39f,4.96f,0),new Vector3(5.56f,.29f,7.53f),Dark,0,q);
    Box(Hut+new Vector3(s*2.39f,5.19f,0),new Vector3(5.64f,.21f,7.58f),Snow,0,q);
    g.Tri(Hut+new Vector3(-4.33f,3.83f,s*3.1f),Hut+new Vector3(4.33f,3.83f,s*3.1f),Hut+new Vector3(0,6.17f,s*3.1f),0x6d3926);
    for(int j=-1;j<=1;j++){
     Vector3 w=Hut+new Vector3(2.69f*j,2.1f,s*3.13f);
     Box(w,new Vector3(1.52f,1.71f,.14f),Amber,1);
     Box(w,new Vector3(.11f,1.74f,.2f),Dark);
     Box(w,new Vector3(1.56f,.09f,.2f),Dark);
     Box(w-down*(-.9f),new Vector3(1.75f,.15f,.36f),Snow);
    }
   }
   Box(Hut+new Vector3(-2,5.52f,1),new Vector3(.87f,2.9f,.89f),0x534450);
  }
  foreach(Vector3 stand in Lamp){
   Rod(stand,stand+up*2.87f,.11f,.08f,Oak);
   Rod(stand+up*2.82f,stand+up*3.26f,.21f,.27f,Amber,6,1);
   Rod(stand+up*3.26f,stand+up*3.53f,.37f,.03f,Snow,6);
  }
  for(int j=0;j<2;j++){
   Vector3 prev=Lamp[j]+up*3.25f;
   for(int i=1;i<=27;i++){
    float f=i/27f;
    Vector3 p=Vector3.Lerp(Lamp[j],Lamp[j+1],f)+up*(3.25f-.42f*Sin(f*PI));
    Rod(prev,p,.016f,.016f,Dark,4);
    Rod(p-down*.02f,p+down*.129f,.06f,.085f,i%3==0?0xff6542:i%3==1?0x52dcbf:0xffdf8f,6,1);
    prev=p;
   }
  }
  if(Land.Id<=2){
   int start=g.pos.Count;
   Conifers.Build(g,0,1);
   for(int k=start;k<g.pos.Count;k++)g.pos[k]=TreePos+g.pos[k]*.92f;
   Vector3 end=TreePos;
   for(int j=0;j<=126;j++){
    float f=j/126f;
    Vector3 ball=TreePos+Rad(2*PI*j/18)*(1.72f*(1-f)+.14f)+up*(.72f+f*5.96f);
    if(j>0)Rod(end,ball,.008f,.009f,0x262934,4);
    if(j%2==0)Rod(ball,ball+down*.089f,.042f,.037f,j%3==0?Amber:j%3==1?0xff7e39:0xffe6a1,6,1);
    end=ball;
   }
  }
  foreach(var fire in Stove){
   for(int i=0;i<12;i++){
    Vector3 d=Rad(i*PI/6);
    Rod(fire+d*.79f+down*.05f,fire+d*.79f+up*R(.165f,.29f),R(.239f,.302f),R(.145f,.211f),Steel,7,-2);
    Rod(fire+d*.48f+up*.035f,fire-d*.23f+up*R(.11f,.24f),.086f,.073f,i%2==0?0x362a28:0x49332b,9);
    Rod(fire+d*.32f+up*.092f,fire+up*R(.17f,.27f),.055f,.036f,i%2==0?0xff5d19:Amber,6,1);
   }
  }
 }
}
