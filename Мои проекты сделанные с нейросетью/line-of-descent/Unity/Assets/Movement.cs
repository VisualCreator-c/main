using UnityEngine;
using static UnityEngine.Mathf;

public struct Actions {
 public float steer,drive,mouse;
 public bool brake,fast,jump;
}
public partial class Movement {
 public const int Walk=0,Skis=1,Board=2,Sled=3;
 public Vector3 pos,velocity,normal=Vector3.up;
 public float heading,edge,brake,stance,slip,landing,impact,air,flight,fallen,trickTime,hp=100,warmth=100;
 public float distance,topSpeed,lastLoss,drink,supportOffset;
 public int gear,carry=1,material,trick,doneTrick;
 public int tent=>Scenery.Shelter(pos);
 public float speed=>velocity.magnitude;
 public bool held,push,discovered,sliding,scared,unloaded,immortal,manualGear;
 public int transmission=1,crashSerial,crashGear;
 public float rpm,gearDamage,fallTime;
 public float[] damage=new float[4];
 public Vector3 crashOrigin,crashVelocity,crashNormal;
 public bool Practice=>Land.Id==5;
 public bool Grounded=>air==0&&fallen==0;
 public bool Safe=>Grounded&&!sliding&&normal.y>.785f&&hp>0;
 public Vector3 Direction=>Quaternion.Euler(0,heading,0)*Vector3.forward;
 public float TrickPhase=>trick==0?0:Clamp01(trickTime/TrickDuration);
 float TrickDuration=>trick>=3?.78f:.59f;
 float cooldown,jumpWait,fallLength,apex,manualFor,shiftDelay,settle,slideTime;
 bool explicitJump,inFlight;
 Quaternion takeoff;
 Quaternion GroundPose(){
  Vector3 n=normal;
  if(gear==Walk&&fallen==0)n=Vector3.RotateTowards(Vector3.up,n,sliding?.13f:.045f,0);
  return Quaternion.LookRotation(Tangent(Direction,n),n);
 }
 public Quaternion Rotation{
  get{
   if(inFlight)return takeoff;
   var pose=GroundPose();
   return settle>0&&fallen==0?Quaternion.Slerp(takeoff,pose,SmoothStep(0,1,1-settle/.21f)):pose;
  }
 }
 readonly Land.Prop[] nearby=new Land.Prop[256];
 int count;
 Vector3 lastQuery=Vector3.one*99999;
 public void Place(Vector3 where,float yaw,int choice,bool stopped=true){
  relocationId++;looseCount=crashGear=idleSign=0;idleTurn=0;recovered=crashObstacle=false;
  if(Critical(choice))choice=Walk;
  pos=where;pos.y=Land.Bed(pos);heading=yaw;gear=choice;
  if(choice==Skis||choice==Board)carry=choice;
  supportOffset=0;
  normal=Land.Normal(pos);
  material=Land.SurfaceAt(pos.x,pos.z);
  velocity=Vector3.zero;held=stopped;push=false;
  air=flight=fallen=impact=landing=brake=slip=stance=edge=jumpWait=drink=0;
  fallTime=cooldown=trickTime=settle=slideTime=manualFor=shiftDelay=rpm=0;
  sliding=scared=unloaded=manualGear=explicitJump=inFlight=false;
  gearDamage=damage[gear];transmission=1;
  trick=doneTrick=0;distance=topSpeed=lastLoss=0;
  lastQuery=Vector3.one*99999;Refresh();
  float top=Support(pos);
  if(top>pos.y&&where.y>=top-.2f){supportOffset=top-pos.y;pos.y=top;normal=Vector3.up;}
 }
 public bool Equip(int type){
  if(type<Walk||type>Sled||Critical(type))return false;
  if(HasLoose&&type==crashGear)return Recover();
  if(!Grounded||sliding||speed>.72f||hp<=0||tent>=0&&type!=Walk||type==Sled&&Land.Inside(pos)>0)return false;
  if(type==gear)return true;
  SelectGear(type);
  return true;
 }
 public bool Trick(int index){
  if(gear!=Skis&&gear!=Board||trick!=0||fallen>0||air==0||(!explicitJump&&flight==0))return false;
  // Reject a last-instant spin rather than snapping the upside-down body upright.
  float duration=(index>=3?.78f:.59f);
  var end=pos+velocity*duration+Physics.gravity*(.5f*duration*duration);
  if(end.y<Land.Bed(end)-.12f)return false;
  trick=index;trickTime=0;return true;
 }
 public void Tea(){
  if(tent<0||drink>0||gear!=Walk||!Grounded)return;
  drink=2.65f;
  hp=Min(100,hp+22);warmth=100;
 }
 public void Heat(float dt){
  if(immortal){hp=warmth=100;return;}
  bool safe=tent>=0;
  if(Land.Id!=5)foreach(Vector3 fire in Scenery.Stove)safe|=(pos-Land.Camp-fire).sqrMagnitude<12;
  warmth=Clamp(warmth+(safe?14:-.027f-.001f*speed)*dt,0,100);
  if(safe&&hp>0)hp=Min(100,hp+dt*1.6f);
 }
 static readonly float[] shiftSpeed={0,7.2f,13.4f,20.2f,27.8f,37.5f};
 public void Shift(int direction){
  if(gear!=Sled||fallen>0)return;
  transmission=Clamp(transmission+direction,1,5);
  manualGear=true;manualFor=4.5f;shiftDelay=.26f;
 }
 void Gearbox(float dt,bool throttle){
  manualFor=Max(0,manualFor-dt);manualGear=manualFor>0;
  shiftDelay=Max(0,shiftDelay-dt);
  if(!manualGear&&shiftDelay==0&&air==0){
   if(transmission<5&&speed>shiftSpeed[transmission]*.94f){transmission++;shiftDelay=.32f;}
   else if(transmission>1&&speed<shiftSpeed[transmission-1]*.77f){transmission--;shiftDelay=.32f;}
  }
  rpm=MoveTowards(rpm,Clamp01(.11f+.76f*speed/shiftSpeed[transmission]+(throttle?.14f:0)-shiftDelay*.64f),dt*2.7f);
 }
 void Spill(Vector3 away,Vector3 incoming,float hit,bool obstacle,float drop=0){
  if(Practice||fallen>0||cooldown>0)return;
  bool sled=gear==Sled;
  if(obstacle&&(gear==Walk||hit<(sled?11.2f:9.3f)))return;
  if(!obstacle&&(drop<=15.05f||hit<(sled?14.5f:9)))return;
  float severity=obstacle?Max(0,hit-9.8f):Min(Max(0,hit-7),Sqrt(Max(0,drop-15))*2.4f);
  if(!obstacle)severity*=(sled?.36f:1)*(material==1?.76f:.94f);
  lastLoss=immortal?0:Round(Clamp(severity*.49f+severity*severity*.015f,0,19));
  hp=Max(0,hp-lastLoss);
  if(!immortal&&gear!=Walk)gearDamage=damage[gear]=Clamp01(gearDamage+severity*.036f);
  Eject(away,incoming,obstacle);
 }
 void Eject(Vector3 away,Vector3 incoming,bool obstacle=false){
  if(Practice)return;
  bool keep=gear==Walk&&HasLoose;
  crashObstacle=obstacle;if(!keep)looseCount=0;
  crashNormal=away;crashVelocity=incoming;crashOrigin=pos;crashSerial++;
  fallen=.001f;fallTime=0;fallLength=Clamp(2.25f+incoming.magnitude*.029f,2.3f,3.21f);
  if(!keep)crashGear=gear!=Walk?gear:unloaded?Walk:carry;
  unloaded|=crashGear!=Walk;
  trick=0;flight=0;held=push=scared=false;impact=1;settle=0;drink=0;
  inFlight=false;
 }
 void Resolve(Vector3 outward){
  float into=-Vector3.Dot(velocity,outward);
  if(into<=0)return;
  var incoming=velocity;
  velocity+=outward*into;
  if(into>5&&gear!=Walk&&fallen==0){
   impact=Clamp01((into-5)/10);
   Spill(outward,incoming,into,true);
   if(fallen>0)velocity=velocity*.79f+outward*into*.26f+Vector3.Cross(outward,Vector3.up)*into*.21f;
  }
 }
 void Refresh(){
  if((lastQuery-pos).sqrMagnitude<=9)return;
  count=Land.GetProps(pos.x,pos.z,18,nearby,nearby.Length);lastQuery=pos;
 }
 float StepUp=>air>0?.018f:gear==Walk&&speed<7?.205f:Min(.14f,.023f+speed*.006f);
 float Support(Vector3 q){
  float top=LooseTop(q,Land.Bed(q));
  if(Land.Inside(q)>0)return top;
  for(int i=0;i<count;i++){
   var pr=nearby[i];
   if(pr.kind==0||Abs(q.x-pr.pos.x)>1.65f*pr.scale||Abs(q.z-pr.pos.z)>1.65f*pr.scale)continue;
   float h=Stonefield.HeightAt(pr,q);
   if(h<=Max(pos.y,q.y)+StepUp)top=Max(h,top);
  }
  return top;
 }
 public bool CameraBlocked(Vector3 p){
  if(Scenery.Hits(p)||Land.Blocked(p.x,p.y-.72f,p.z)!=0)return true;
  if(p.y<Land.Bed(p)+.21f)return true;
  if(Land.Inside(p)>0)return p.y>Land.Roof(p.x,p.z)-.23f;
  for(int i=0;i<count;i++){
   var prop=nearby[i];
   Vector3 delta=p-prop.pos;
   if(delta.y>prop.scale*(prop.kind==0?9:2.7f))continue;
   delta.y=0;
   if(prop.kind==0){if(delta.magnitude<prop.radius+.42f)return true;}
   else if(Stonefield.HeightAt(prop,p)>p.y-.15f)return true;
  }
  return false;
 }
 bool Blocked(Vector3 q)=>Scenery.Hits(q,gear==Sled&&fallen==0)||Land.Blocked(q.x,q.y,q.z)!=0||Land.Bed(q)-pos.y>.57f;
 void Move(float dt){
  Refresh();
  int n=Clamp(CeilToInt(speed*dt/.145f),1,14);
  for(int j=0;j<n;j++){
   var delta=velocity*(dt/n);var q=pos+delta;
   if(Blocked(q)){
    Vector3 x=new Vector3(q.x,q.y,pos.z),z=new Vector3(pos.x,q.y,q.z);
    if(!Blocked(x)&&Abs(delta.z)>.00001f){q=x;Resolve(new Vector3(0,0,-Sign(delta.z)));}
    else if(!Blocked(z)&&Abs(delta.x)>.00001f){q=z;Resolve(new Vector3(-Sign(delta.x),0,0));}
    else{Resolve(-Vector3.ProjectOnPlane(delta,Vector3.up).normalized);q=pos;q.y+=delta.y;}
   }
   if(gear==Sled&&fallen==0)HullContacts(ref q,delta);
   int localCount=Land.Inside(q)==0?count:0;
   for(int i=0;i<localCount;i++){
    var pr=nearby[i];
    Vector3 d=q-pr.pos;
    bool tree=pr.kind==0;
    if(d.y>(tree?8:2.9f)*pr.scale||d.y< -1.5f*pr.scale-1.82f)continue;
    float pad=gear==Sled&&fallen==0?.56f:.215f;
    float radius=(tree?pr.radius:pr.scale*1.64f)+pad;
    d.y=0;
    if(d.sqrMagnitude>=radius*radius)continue;
    var away=d.sqrMagnitude<.00001f?-Direction:d.normalized;
    if(!tree){
     var h=Stonefield.HeightAt(pr,q);
     if(h<=Max(pos.y,q.y)+StepUp){
      if(!float.IsNegativeInfinity(h)||supportOffset>.01f||air>0||Stonefield.HeightAt(pr,q-away*pad)<=q.y+.35f)continue;
      if(speed<7.5f)continue;
     }else{
      // Follow the local stone contour instead of teleporting to a distant radius.
      float dx=Stonefield.HeightAt(pr,q+Vector3.right*.06f),dz=Stonefield.HeightAt(pr,q+Vector3.forward*.06f);
      if(!float.IsInfinity(dx+dz)&&Abs(dx-h)+Abs(dz-h)>.012f)away=new Vector3(h-dx,0,h-dz).normalized;
     }
    }
    float approach=Vector3.Dot(delta,away);
    if(!tree&&approach>=0&&Stonefield.HeightAt(pr,pos)<=pos.y+.025f){
     Vector3 horizontal=new Vector3(delta.x,0,delta.z);
     if(horizontal.sqrMagnitude>.0000001f){away=-horizontal.normalized;approach=-horizontal.magnitude;}
    }
    if(approach<0){
     q-=away*approach;Resolve(away);
     if(!tree&&Stonefield.HeightAt(pr,q)>Max(pos.y,q.y)+StepUp){q.x=pos.x;q.z=pos.z;}
    }
   }
   ContactLoose(ref q,delta);
   pos=q;
  }
 }
 void Launch(bool intentional){
  if(fallen==0){takeoff=Rotation;inFlight=true;}
  apex=pos.y;air=.001f;explicitJump=intentional;held=push=false;supportOffset=0;
 }
 public void Step(Actions input,float dt){
  if(immortal)hp=warmth=100;
  if(hp<=0&&fallen==0)return;
  var prev=pos;
  impact=Max(0,impact-dt*2);landing=Max(0,landing-dt*2.7f);
  cooldown=Max(0,cooldown-dt);jumpWait=Max(0,jumpWait-dt);drink=Max(0,drink-dt);settle=Max(0,settle-dt);
  float cave=Land.Inside(pos);
  if((pos-Land.Door).sqrMagnitude<625||cave>0)discovered=true;
  material=supportOffset>.04f?4:Land.SurfaceAt(pos.x,pos.z);
  if(cave>0){
   float v=Land.Door.z-pos.z;material=(v>14&&v<29||v>37&&v<50)?3:0;
  }
  bool sled=gear==Sled;
  bool stopping=input.brake||(gear!=Walk&&input.drive<0);
  if(fallen>0)fallTime+=dt;
  if(sled&&fallen==0)Gearbox(dt,input.drive>0&&!stopping);
  if(fallen==0&&air==0)push=false;
  if(air==0)Ground(input,dt,stopping);
  if(air>0){
   if(!inFlight&&fallen==0){takeoff=Rotation;inFlight=true;apex=pos.y;}
   air+=dt;apex=Max(apex,pos.y);
   velocity+=Physics.gravity*dt;
   velocity*=1-.0017f*speed*dt;
   if(trick!=0){
    trickTime+=dt;
    if(trickTime>=TrickDuration){doneTrick=trick;trick=0;}
   }
  }
  Move(dt);
  float terrain=Land.Bed(pos),ground=Support(pos);
  if(air>0&&velocity.y<0&&prev.y>pos.y&&count>0)ground=Max(ground,Support(new Vector3(pos.x,prev.y,pos.z)));
  if(cave>0){
   float roof=Land.Roof(pos.x,pos.z);
   if(pos.y>roof-1.89f){pos.y=Max(ground,roof-1.89f);velocity.y=Min(velocity.y,0);}
  }
  float gap=pos.y-ground;
  bool stone=ground>terrain+.005f;
  if(air>0){
   scared=!Practice&&fallen==0&&!sled&&apex-pos.y>12&&velocity.y< -14&&gap>4.5f;
   if(gap<=.0014f&&(velocity.y<=.1f||prev.y>=ground-.02f||!stone&&ground>prev.y+.015f)){
    var incoming=velocity;
    normal=stone?Vector3.up:Land.Normal(pos);
    float hit=-Vector3.Dot(velocity,normal);
    if(fallen==0&&air>.14f&&hit>1.8f)landing=Clamp01(hit*.109f)*(sled?.63f:1);
    settle=inFlight&&(explicitJump||flight>0)?.21f:0;
    inFlight=scared=explicitJump=false;air=flight=0;trick=0;pos.y=ground;
    supportOffset=ground-terrain;
    velocity=Vector3.ProjectOnPlane(velocity,normal);
    if(stone)material=4;
    Spill(normal,incoming,hit,false,apex-ground);
   }else if(fallen==0&&(explicitJump||air>.13f&&gap>.16f))flight=air;
  }else{
   var next=stone?Vector3.up:Land.Normal(pos,.21f);
   float departure=Vector3.Dot(next,velocity);
   // Only a compressive ground force is possible. Never pull the rider down over a lip.
   if(gap>.0035f&&(departure>.61f&&speed>4.1f&&fallen==0||gap>.077f)){
    Launch(false);
   }else{
    pos.y=ground;supportOffset=ground-terrain;
    if(!stone&&next.y<.56f&&ground>prev.y+.035f&&Vector3.Dot(next,velocity)< -4.5f){
     Vector3 wall=new Vector3(next.x,0,next.z).normalized;
     Resolve(wall);velocity.y=Min(0,velocity.y);
    }
   }
  }
  distance+=(pos-prev).magnitude;topSpeed=Max(topSpeed,speed);
  Heat(dt);
 }
}
