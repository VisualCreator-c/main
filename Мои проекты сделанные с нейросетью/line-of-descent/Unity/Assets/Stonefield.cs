using System.IO;
using UnityEngine;
using static UnityEngine.Mathf;

// Mesh coordinates are normalized in Blender. Rotation and aspect ratios vary
// between independent batches while the contact radii follow the physics field.
public static class Stonefield {
 sealed class Scan{
  public Vector3[] p,n;
  public int[] idx;
  public Scan(BinaryReader reader){
   p=new Vector3[reader.ReadInt32()]; n=new Vector3[p.Length]; idx=new int[reader.ReadInt32()*3];
   for(int i=0;i<p.Length;i++){
    p[i]=Read(reader);n[i]=Read(reader);
   }
   for(int i=0;i<idx.Length;i++)idx[i]=reader.ReadUInt16();
  }
  static Vector3 Read(BinaryReader reader)=>new Vector3(reader.ReadSingle(),reader.ReadSingle(),reader.ReadSingle());
 }
 static Scan[] scans;
 static void Load(){
  scans=new Scan[9];
  var bytes=Resources.Load<TextAsset>("stones");
  using(var f=new BinaryReader(new MemoryStream(bytes.bytes))){
   for(int k=0;k<9;k++)scans[k]=new Scan(f);
  }
  Resources.UnloadAsset(bytes);
 }
 public static void Build(Geometry g,int kind,int lod,int v){
  if(scans==null)Load();
  bool crag=kind>1,ice=kind==3;
  float mode=ice?-3:-2;
  int shape=crag?(v==3?0:2):v%2;
  float height=crag?1.49f+.074f*v:.766f+.079f*v;
  Add(g,scans[shape*3+lod],new Vector3(0,crag?.52f:.12f,0),
      new Vector3(1.05f+.042f*v,height,crag?.955f:.99f),
      Quaternion.Euler(4-v*4,25+v*63,crag?v*5-8:v*10-18),mode,v);
  if(lod==2)return;
  // Secondary breaks in the rock face and small fragments of talus.
  for(int j=0;j<(crag?3:2);j++){
   float t=v*2.39f+j*2.16f;
   var pos=new Vector3(Cos(t),0,Sin(t))*(crag?.721f:.85f);
   float sz=crag?.365f+.084f*j:.174f+.064f*j;
   Add(g,scans[((j+v)%2)*3+lod+1],pos+Vector3.down*.038f,
       new Vector3(sz,sz*(crag?2.45f:1.04f),sz*.95f),Quaternion.Euler(-16+j*11,62+j*51,v*8-17),mode,v+j);
  }
  if(lod==0)Bake(g,(kind-1)*4+v);
 }
 // Rasterize the actual triangulated silhouette of each Blender variant once.
 // A missing sample is empty space, not the side of a bounding cylinder.
 const int N=81;
 static readonly float[][] caps=new float[12][];
 static void Bake(Geometry g,int id){
  float[] cap=caps[id]=new float[N*N];
  for(int i=0;i<cap.Length;i++)cap[i]=-100;
  for(int j=0;j<g.indices.Count;j+=3){
   Vector3 a=g.pos[g.indices[j]],b=g.pos[g.indices[j+1]],c=g.pos[g.indices[j+2]];
   int x0=Max(0,CeilToInt(Min(a.x,Min(b.x,c.x))*25+40)),x1=Min(N-1,FloorToInt(Max(a.x,Max(b.x,c.x))*25+40));
   int z0=Max(0,CeilToInt(Min(a.z,Min(b.z,c.z))*25+40)),z1=Min(N-1,FloorToInt(Max(a.z,Max(b.z,c.z))*25+40));
   b-=a;c-=a;float det=b.x*c.z-b.z*c.x;
   if(Abs(det)<1e-8f)continue;
   for(int z=z0;z<=z1;z++)for(int x=x0;x<=x1;x++){
    float u=(x-40)*.04f-a.x,w=(z-40)*.04f-a.z;
    float r=(u*c.z-w*c.x)/det,t=(b.x*w-b.z*u)/det;
    if(r>=0&&t>=0&&r+t<=1)cap[z*N+x]=Max(cap[z*N+x],a.y+r*b.y+t*c.y);
   }
  }
 }
 public static float HeightAt(Land.Prop pr,Vector3 where){
  if(pr.kind==0)return float.NegativeInfinity;
  var a=caps[(pr.kind-1)*4+(pr.seed&3)];
  Vector3 d=(where-pr.pos)/pr.scale;
  float sn=Sin(pr.yaw),cs=Cos(pr.yaw);
  float x=40+25*(cs*d.x-sn*d.z),z=40+25*(sn*d.x+cs*d.z);
  if(a==null||x<0||x>=N-1||z<0||z>=N-1)return float.NegativeInfinity;
  int i=(int)z*N+(int)x;
  float y;
  if(Min(Min(a[i],a[i+1]),Min(a[i+N],a[i+N+1]))< -50)y=a[RoundToInt(x)+RoundToInt(z)*N];
  else y=Lerp(Lerp(a[i],a[i+1],x-(int)x),Lerp(a[i+N],a[i+N+1],x-(int)x),z-(int)z);
  return y< -50?float.NegativeInfinity:pr.pos.y+pr.scale*y;
 }
 static void Add(Geometry g,Scan s,Vector3 o,Vector3 scale,Quaternion q,float mode,int id){
  int offset=g.pos.Count;
  Vector3 inv=new Vector3(1/scale.x,1/scale.y,1/scale.z);
  for(int i=0;i<s.p.Length;i++){
   Vector3 n=(q*Vector3.Scale(s.n[i],inv)).normalized;
   Vector3 pt=q*Vector3.Scale(s.p[i],scale)+o;
   float catchment=SmoothStep(0,1,InverseLerp(.36f,.84f,n.y))*Clamp01((pt.y+.35f)*2);
   pt.y+=catchment*.066f;
   float shade=Clamp01(.72f+.24f*pt.y+.11f*n.y);
   g.Vertex(pt,n,Geometry.Tint(mode< -2.5f?0x78acbd:0x938e86,(int)(255*shade)),new Vector2((id%4)*.23f,mode));
  }
  for(int k=0;k<s.idx.Length;k+=3)g.Face(offset+s.idx[k],offset+s.idx[k+1],offset+s.idx[k+2]);
 }
}
