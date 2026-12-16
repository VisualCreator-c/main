using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using UnityEngine;
using UnityEngine.Rendering;
using static UnityEngine.Mathf;

public static class Land {
 public static readonly string[] Names={"Снежка","Говерла","Фудзи","Денали","Эверест","Снежное плато"};
 public static readonly string[] Areas={"Крконоше","Карпаты","Япония","Аляска","Гималаи","Свободный парк"};
 public static readonly float[] Peaks={1603,2061,3776,6190,8848.86f,2800};
 static readonly float[] Lengths={1500,2300,4300,6500,8500,3000};
 public static int Id;
 public static float Length=>Lengths[Id];
 public static Vector3 Camp,Door;
 [StructLayout(LayoutKind.Sequential)] public struct Prop {
  public int kind;
  public Vector3 pos;
  public float yaw,scale,radius;
  public int seed;
 }
 [StructLayout(LayoutKind.Sequential)] public struct Sample { public float y;public int mat,hole; }
 [StructLayout(LayoutKind.Sequential)] public struct Corner { public Vector3 p;public int rgb; }
 const string Lib="Mountain";
 [DllImport(Lib)] static extern void SetMountain(int id);
 [DllImport(Lib)] public static extern float Height(float x,float z);
 [DllImport(Lib)] public static extern int SurfaceAt(float x,float z);
 [DllImport(Lib)] public static extern float Floor(float x,float y,float z);
 [DllImport(Lib)] public static extern float Cave(float x,float y,float z);
 [DllImport(Lib)] public static extern float Roof(float x,float z);
 [DllImport(Lib)] public static extern int Blocked(float x,float y,float z);
 [DllImport(Lib)] static extern void Entrance(out Vector3 xyz);
 [DllImport(Lib)] public static extern int GetProps(float x,float z,float r,[Out] Prop[] result,int max);
 [DllImport(Lib)] public static extern void Grid(float x,float z,float step,int size,[Out] Sample[] result);
 [DllImport(Lib)] public static extern int CaveMesh([Out] Corner[] result,int max);
 public static void Set(int i){
  Id=i;SetMountain(i);
  Camp=new Vector3(0,Height(0,Length),Length);
  Entrance(out Door);
 }
 public static Vector3 At(float x,float z)=>new Vector3(x,Height(x,z),z);
 public static float Bed(Vector3 p)=>Floor(p.x,p.y,p.z);
 public static float Inside(Vector3 p)=>Cave(p.x,p.y,p.z);
 public static Vector3 Normal(Vector3 p,float delta=.42f){
  Vector3 x=Vector3.right*delta,z=Vector3.forward*delta;
  return new Vector3(Bed(p-x)-Bed(p+x),delta*2,Bed(p-z)-Bed(p+z)).normalized;
 }
}
public class Geometry {
 public static Material Shared;
 public readonly List<Vector3> pos=new List<Vector3>(),norm=new List<Vector3>();
 public readonly List<Color32> colors=new List<Color32>();
 public readonly List<Vector2> uv=new List<Vector2>();
 public readonly List<int> indices=new List<int>();
 public static Color32 Tint(int c,int a=255)=>new Color32((byte)(c>>16),(byte)(c>>8),(byte)c,(byte)a);
 public void Vertex(Vector3 p,Vector3 n,Color32 color,Vector2 surface){
  pos.Add(p);norm.Add(n);colors.Add(color);uv.Add(surface);
 }
 public void Face(int a,int b,int c){
  indices.Add(a);indices.Add(b);indices.Add(c);
 }
 public void Tri(Vector3 a,Vector3 b,Vector3 c,int color,float type=0){
  int i=pos.Count;Vector3 n=Vector3.Cross(b-a,c-a).normalized;
  Vector2 mat=new Vector2(0,type);Color32 col=Tint(color);
  Vertex(a,n,col,mat);Vertex(b,n,col,mat);Vertex(c,n,col,mat);Face(i,i+1,i+2);
 }
 public void Quad(Vector3 a,Vector3 b,Vector3 c,Vector3 d,int color,float type=0){
  int i=pos.Count;Tri(a,b,c,color,type);
  Vertex(d,norm[i],colors[i],uv[i]);Face(i,i+2,i+3);
 }
 public void Clear(){pos.Clear();norm.Clear();colors.Clear();uv.Clear();indices.Clear();}
 public MeshFilter Apply(MeshFilter obj,string name,bool shadows=true){
  if(obj==null){
   obj=new GameObject(name).AddComponent<MeshFilter>();
   var renderer=obj.gameObject.AddComponent<MeshRenderer>();
   renderer.sharedMaterial=Shared;
   renderer.shadowCastingMode=shadows?ShadowCastingMode.TwoSided:ShadowCastingMode.Off;
   renderer.lightProbeUsage=LightProbeUsage.Off;
   renderer.reflectionProbeUsage=ReflectionProbeUsage.Off;
   obj.sharedMesh=new Mesh{name=name,indexFormat=IndexFormat.UInt32};
   obj.sharedMesh.MarkDynamic();
  }
  var mesh=obj.sharedMesh;mesh.Clear();
  mesh.SetVertices(pos);mesh.SetColors(colors);mesh.SetNormals(norm);mesh.SetUVs(0,uv);
  mesh.SetTriangles(indices,0);mesh.RecalculateBounds();
  Clear();return obj;
 }
 public static void Delete(MeshFilter obj){
  if(!obj)return;
  UnityEngine.Object.Destroy(obj.sharedMesh);UnityEngine.Object.Destroy(obj.gameObject);
 }
}
public class Landscape {
 class Ring {
  public MeshFilter mesh;
  public int cx=int.MinValue,cz,innerX,innerZ;
 }
 readonly Ring[] rings=new Ring[10];
 readonly Geometry buffer=new Geometry();
 readonly Land.Sample[] heights=new Land.Sample[161*161];
 MeshFilter cavern;
 int half=64;
 public Landscape(){
  for(int i=0;i<rings.Length;i++)rings[i]=new Ring();
 }
 public void Reset(bool detail){
  half=detail?64:48;
  foreach(Ring ring in rings)ring.cx=int.MinValue;
  var points=new Land.Corner[50000];
  int count=Land.CaveMesh(points,points.Length);
  for(int i=0;i+2<count;i+=3){
   var a=points[i];var b=points[i+1];var c=points[i+2];
   buffer.Tri(a.p,b.p,c.p,a.rgb,a.rgb==0xe7f0f7||a.rgb==0xdbeaf4?0:2);
  }
  cavern=buffer.Apply(cavern,"Ice chambers");
  Debug.Log("Cave "+Land.Door+" vertex count "+count);
 }
 public void Refresh(Vector3 center){
  for(int index=0;index<rings.Length;index++)RefreshRing(center,index);
 }
 void RefreshRing(Vector3 center,int index){
  Ring ring=rings[index];
  float step=.5f*(1<<index);
  int snap=half==64?16:12;
  int cx=RoundToInt(center.x/(step*snap))*snap,cz=RoundToInt(center.z/(step*snap))*snap;
  int ix=index>0?rings[index-1].cx/2:0,iz=index>0?rings[index-1].cz/2:0;
  if(ring.cx==cx&&ring.cz==cz&&ring.innerX==ix&&ring.innerZ==iz)return;
  ring.cx=cx;ring.cz=cz;ring.innerX=ix;ring.innerZ=iz;
  int size=2*half+1;
  Land.Grid((cx-half)*step,(cz-half)*step,step,size,heights);
  for(int i=1;i<size-1;i+=2){
   Stitch(i,1);Stitch(i+size*(size-1),1);
   Stitch(i*size,size);Stitch(i*size+size-1,size);
  }
  for(int j=0;j<size;j++)for(int i=0;i<size;i++){
   int k=j*size+i;
   var sample=heights[k];
   int x=cx+i-half,z=cz+j-half;
   Vector3 p=new Vector3(x*step,sample.y,z*step);
   float sx=heights[i==0?k:k-1].y-heights[i==size-1?k:k+1].y;
   float sz=heights[j==0?k:k-size].y-heights[j==size-1?k:k+size].y;
   Vector3 n=new Vector3(sx,2*step,sz).normalized;
   int color=sample.mat==0?0xd4e5f2:sample.mat==2?0xc8d7e5:sample.mat==5?0xc1bcb0:0xf2f9ff;
   buffer.Vertex(p,n,Geometry.Tint(color,sample.mat==4?255:0),new Vector2(sample.mat==3?1:0,-1));
   if(i==size-1||j==size-1||sample.hole!=0)continue;
   if(index>0&&x>=ix-half/2&&x<ix+half/2&&z>=iz-half/2&&z<iz+half/2)continue;
   if(((i+j)&1)!=0){buffer.Face(k,k+size,k+1);buffer.Face(k+1,k+size,k+size+1);}
   else{buffer.Face(k,k+size,k+size+1);buffer.Face(k,k+size+1,k+1);}
  }
  if(index>=4&&index<=6&&Land.Id<=2)DistantForest(index,cx,cz,ix,iz,size,step);
  ring.mesh=buffer.Apply(ring.mesh,"Elevation "+index,index<4);
 }
 // Far silhouettes share the same world grid as the terrain. Their roots are
 // embedded below each sampled slope so they stay anchored as the camera moves.
 void DistantForest(int index,int cx,int cz,int ix,int iz,int size,float step){
  float belt=Land.Id==0?1452:Land.Id==1?1690:2550;
  for(int j=0;j<size-1;j++)for(int i=0;i<size-1;i++){
   int x=cx+i-half,z=cz+j-half;
   if(x>=ix-half/2&&x<ix+half/2&&z>=iz-half/2&&z<iz+half/2)continue;
   int k=j*size+i;
   Vector3 p=buffer.pos[k];
   if(p.y>belt+46||buffer.norm[k].y<.71f||heights[k].mat>=3)continue;
   if(index==4&&(i-half)*(i-half)+(j-half)*(j-half)<(half==64?1580:756))continue;
   uint hash=unchecked((uint)(x*73856093^z*19349663)*747796405u);
   hash=unchecked(((hash>>16)^hash)*2246822519u);
   float tuft=PerlinNoise(81+p.x*.008f,86+p.z*.009f);
   if(tuft<.19f||p.y>belt+(tuft-.5f)*119f||(hash&255)>tuft*399)continue;
   int color=tuft>.58f?0x2d5157:0x426369;
   int n=index==4?1:index==5?2:4;
   var dx=buffer.pos[k+1]-p;
   var dz=buffer.pos[k+size]-p;
   for(int a=0;a<n;a++){
    hash=unchecked(hash*1664525u+1013904223u);
    Vector3 b=p+dx*((hash&255)/255f)+dz*(((hash>>8)&255)/255f);
    float h=4.4f+((hash>>16)&255)*.026f;
    float w=(index==6?.37f:.25f)*h;
    var low=b-Vector3.up*(step*.123f);
    var peak=b+Vector3.up*h;
    buffer.Tri(low-Vector3.right*w,low+Vector3.right*w,peak,color);
    buffer.Tri(low-Vector3.forward*w,low+Vector3.forward*w,peak,color);
   }
  }
 }
 void Stitch(int i,int delta){heights[i].y=(heights[i-delta].y+heights[i+delta].y)*.5f;}
}

