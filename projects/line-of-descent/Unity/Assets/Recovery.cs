using UnityEngine;
using static UnityEngine.Mathf;

// The dynamic debris publishes oriented shapes once per fixed tick. The player's
// capsule and the pickup action read exactly the same world-space transforms.
public partial class Movement {
 public const float CriticalWear=.9f;
 public int relocationId;
 public bool crashObstacle;
 struct LooseShape {
  public Vector3 center,half,velocity;
  public Quaternion orientation;
 }
 readonly LooseShape[] loose=new LooseShape[2];
 int looseCount;
 public void SetLoose(int index,Vector3 center,Quaternion rotation,Vector3 halfSize,Vector3 motion){
  if(index<0||index>=2||!unloaded||crashGear==0||float.IsNaN(center.sqrMagnitude))return;
  loose[index]=new LooseShape{center=center,half=halfSize,orientation=rotation,velocity=motion};
  looseCount=Max(looseCount,index+1);
 }
 public bool HasLoose=>unloaded&&looseCount>0&&crashGear>Walk;
 int Nearest=>looseCount>1&&(loose[1].center-pos).sqrMagnitude<(loose[0].center-pos).sqrMagnitude?1:0;
 public Vector3 LoosePosition=>loose[Nearest].center;
 public Quaternion LooseRotation=>loose[Nearest].orientation;
 public float LooseDistance=>HasLoose?Vector3.Distance(pos,LoosePosition):float.PositiveInfinity;
 public bool Critical(int type)=>!immortal&&type>Walk&&type<=Sled&&damage[type]>=CriticalWear;
 public bool CanRecover=>HasLoose&&Grounded&&gear==Walk&&hp>0&&tent<0&&LooseDistance<(crashGear==Sled?2.85f:2.4f)&&
    Abs(LoosePosition.y-pos.y)<1.85f&&loose[Nearest].velocity.sqrMagnitude<36;
 public bool Recover(){
  if(!CanRecover||Critical(crashGear))return false;
  var obj=loose[Nearest];
  if(Land.Normal(pos).y<.6f||Land.Inside(pos)>0&&crashGear==Sled)return false;
  Vector3 q=pos;
  Refresh();
  // A rider straps skis or a board on where they stand. For a rolled sled
  // right it at the hull, allowing a small sideways pull clear of an obstacle.
  if(crashGear==Sled){
   bool found=false;
   for(int i=0;i<=8;i++){
    var candidate=Vector3.Lerp(obj.center,pos,i*.125f);
    candidate.y=Land.Bed(candidate);
    if(Abs(candidate.y-obj.center.y)>1.85f||Land.Normal(candidate).y<.62f||
       Scenery.Hits(candidate,true)||Land.Inside(candidate)>0)continue;
    bool free=true;
    for(int k=0;k<count;k++){
     var pr=nearby[k];var d=pr.pos-candidate;d.y=0;
     if(pr.kind==0?d.magnitude<pr.radius+.49f:Stonefield.HeightAt(pr,candidate)>candidate.y+.19f){free=false;break;}
    }
    if(free){q=candidate;found=true;break;}
   }
   if(!found)return false;
  }
  for(int i=1;i<=4;i++){
   var step=Vector3.Lerp(pos,obj.center,i*.2f);
   if(Scenery.Hits(step)||Land.Blocked(step.x,step.y,step.z)!=0||Land.Bed(step)>step.y+.6f)return false;
  }
  Vector3 f=obj.orientation*Vector3.forward;
  if(f.x*f.x+f.z*f.z>.18f)heading=Atan2(f.x,f.z)*Rad2Deg;
  pos=q;normal=Land.Normal(pos);supportOffset=Max(0,pos.y-Land.Bed(pos));
  SelectGear(crashGear);
  return true;
 }
 void SelectGear(int type){
  gear=type;gearDamage=damage[gear];transmission=1;manualFor=rpm=0;manualGear=false;
  if(type==Skis||type==Board)carry=type;
  if(type!=Walk){unloaded=false;looseCount=0;crashGear=0;}
  held=true;velocity=Vector3.zero;drink=0;edge=slip=stance=brake=0;
  sliding=push=false;slideTime=0;settle=0;recovered=false;
  idleTurn=0;cooldown=.42f;
 }
 // Closest point between the walking capsule and the oriented wreck, including
 // its roof and runner edges. Cap push-out to avoid launching a nearby skier.
 float LooseTop(Vector3 q,float terrain){
  if(!HasLoose||gear!=Walk||fallen>0||crashGear==Sled)return terrain;
  for(int j=0;j<looseCount;j++){
   var b=loose[j];
   if((q-b.center).sqrMagnitude>3)continue;
   var n=b.orientation*Vector3.up;
   if(Abs(n.y)<.65f)continue;
   float t=(Sign(n.y)*b.half.y-Vector3.Dot(q-b.center,n))/n.y;
   if(q.y+t>pos.y+.17f||q.y+t<=terrain)continue;
   Vector3 point=Quaternion.Inverse(b.orientation)*(q+Vector3.up*t-b.center);
   if(Abs(point.x)<b.half.x+.048f&&Abs(point.z)<b.half.z)terrain=q.y+t;
  }
  return terrain;
 }
 void ContactLoose(ref Vector3 q,Vector3 delta){
  if(!HasLoose||gear!=Walk&&fallen==0||fallen>0&&fallTime<.27f)return;
  for(int j=0;j<looseCount;j++){
   var b=loose[j];
   if((q-b.center).sqrMagnitude>10)continue;
   Quaternion inv=Quaternion.Inverse(b.orientation);
   float radius=fallen>0?.31f:.268f;
   Vector3 penetration=Vector3.zero;float best=radius*radius;
   for(int h=0;h<(fallen>0?1:5);h++){
    var pt=inv*(q+Vector3.up*(radius+h*.30f)-b.center);
    var nearest=new Vector3(Clamp(pt.x,-b.half.x,b.half.x),Clamp(pt.y,-b.half.y,b.half.y),Clamp(pt.z,-b.half.z,b.half.z));
    Vector3 gap=b.orientation*(pt-nearest);
    if(gap.sqrMagnitude>=best)continue;
    best=gap.sqrMagnitude;penetration=gap;
   }
   if(best>=radius*radius)continue;
   if(crashGear!=Sled&&penetration.y>.05f&&air==0)continue;
   Vector3 away=new Vector3(penetration.x,0,penetration.z);
   if(away.sqrMagnitude<.00001f)away=Vector3.ProjectOnPlane(pos-b.center,Vector3.up);
   if(away.sqrMagnitude<.00001f)away=-Direction;
   away.Normalize();
   float depth=radius-Sqrt(best);
   var offset=away*Clamp(depth+.001f,0,.035f+delta.magnitude);
   if(!Blocked(q+offset))q+=offset;
   else q=pos+Vector3.up*delta.y;
   float into=Vector3.Dot(velocity-b.velocity,away);
   if(into<0)velocity+=away*Min(-into,Max(0,-Vector3.Dot(velocity,away))+1.2f);
  }
 }
}

