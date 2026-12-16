using UnityEngine;
using static UnityEngine.Mathf;

public partial class Movement {
 bool recovered;
 float idleTurn;
 int idleSign;
 Vector3 Tangent(Vector3 dir,Vector3 n){
  // Keep the horizontal bearing independent of crossfall.
  dir.y=-(n.x*dir.x+n.z*dir.z)/Max(.25f,n.y);
  return dir.normalized;
 }
 void Tumble(Vector3 gravity,float dt,bool brace){
  // The slide starts with the collision impulse. Dig the boots/elbows into
  // the slope after a short delay. There is no speed gate on regaining control.
  float dig=SmoothStep(0,1,InverseLerp(.17f,brace?.65f:1.22f,fallTime));
  float strength=Lerp(material==3?1.9f:3.75f,gravity.magnitude+13.5f,dig);
  velocity+=gravity*dt;
  velocity=Vector3.MoveTowards(velocity,Vector3.zero,(strength+.045f*velocity.sqrMagnitude)*dt);
  if(fallen<.65f)fallen=Min(.65f,fallen+dt*.65f/(fallLength-.95f));
  else fallen+=dt*.35f/.95f;
  if(fallen>=1){
   fallen=fallTime=0;gear=Walk;gearDamage=rpm=0;manualGear=false;
   held=!sliding;velocity=Vector3.zero;cooldown=1.3f;edge=stance=slip=brake=0;
   recovered=true;slideTime=0;idleSign=0;
  }
 }
 void Footing(Actions input,Vector3 gravity,Vector3 f,float dt,bool stopping,float steep,bool ice){
  if(sliding){
   // After getting up, keep a controlled downhill drift. Crossing the slope
   // remains possible, and another tumble requires reaching firm ground first.
   Vector3 down=gravity.normalized;
   Vector3 across=Vector3.Cross(normal,down);
   float side=Clamp(Vector3.Dot(f,across)*input.drive+Vector3.Dot(Vector3.Cross(normal,f),across)*input.steer,-1,1);
   float drift=Clamp(.5f+(steep-35)*.115f,.5f,4.5f);
   if(stopping||input.drive<0)drift*=.48f;
   if(recovered||Practice){
    velocity=Vector3.MoveTowards(velocity,down*drift+across*(side*2.85f),dt*10.5f);
   }else{
    velocity+=dt*(gravity+across*(side*2.8f));
    velocity=Vector3.MoveTowards(velocity,Vector3.zero,dt*((ice?1.6f:2.45f)+.015f*velocity.sqrMagnitude));
    if(steep<42)velocity=Vector3.ClampMagnitude(velocity,drift+1.8f);
   }
   slip=1;held=false;
  }else{
   if(steep<32&&cooldown<=0)recovered=false;
   float goal=stopping||drink>0?0:input.drive*(input.drive<0?2.65f:input.fast?6.35f:3.35f);
   if(tent>=0)goal*=.51f;
   if(f.y*goal>0)goal*=1-.55f*SmoothStep(0,1,steep/37);
   velocity=Vector3.MoveTowards(velocity,f*goal,dt*(ice?11:20));
   slip=ice?Clamp01((velocity-f*goal).magnitude*.22f):0;
   held=speed<.01f;
  }
 }
 void Ride(Actions input,Vector3 gravity,Vector3 f,float dt,bool stop,float steep,bool ice,bool rock){
  bool sled=gear==Sled,board=gear==Board;
  if(input.drive>0&&!stop)held=false;
  if(!sliding&&stop&&speed<.38f)held=true;
  push=input.drive>0&&gear==Skis&&!stop&&speed<10&&!sliding;
  if(held){velocity=Vector3.zero;slip=0;return;}
  float drive=0;
  if(input.drive>0&&!stop&&!sliding){
   if(sled){
    float ratio=speed/shiftSpeed[transmission];
    drive=(input.fast?5.4f:4.5f)*(1-.105f*(transmission-1))*Clamp01((1.12f-ratio)*6);
    if(shiftDelay>.19f)drive*=.3f;
    if(f.y>0)drive*=1-SmoothStep(0,1,InverseLerp(18,30,steep));
   }else if(!board)drive=2.65f*Clamp01(1-speed/10);
  }
  if(rock)drive*=.56f;
  if(!immortal)drive*=1-.32f*gearDamage;
  velocity+=(gravity+f*drive)*dt;
  float v=speed;
  Vector3 side=Vector3.Cross(normal,f);
  float along=Vector3.Dot(velocity,f),across=Vector3.Dot(velocity,side);
  float steepFade=SmoothStep(0,1,InverseLerp(36,54,steep));
  float grip=(ice?7.9f:sled?9.9f:board?13.1f:14.2f)*(1-.81f*steepFade);
  if(sliding&&v<3)grip=Min(grip,2.25f);
  if(!stop&&input.drive>0&&v<2.2f&&gravity.magnitude>1)
    grip*=SmoothStep(0,1,InverseLerp(.58f,2.2f,v));
  float sideways=MoveTowards(across,0,grip*dt);
  if(along>.8f&&!sliding)along=Sqrt(Max(0,along*along+(across*across-sideways*sideways)*.8f));
  float drag=sled?.0056f:Lerp(.0045f,.0032f,stance);
  float friction=rock?1.6f:sled?.94f:ice?.09f:material==1?.82f:.36f;
  if(rock)drag+=sled?.047f:.068f;
  float resistance=friction+v*v*drag+Abs(edge)*Min(1.15f,v*.05f);
  var tangent=f*along+side*sideways;
  // Braking opposes actual motion, including transverse skids. Allow a stop
  // on ordinary descents; only an unholdable slope forces a residual slide.
  float downhill=Max(0,Vector3.Dot(tangent.normalized,gravity));
  float bite=stop?Max(.67f,brake):brake*.42f;
  resistance+=bite*Min(14.8f,(ice?5.7f:sled?8.9f:8.4f)+downhill*.86f);
  velocity=Vector3.MoveTowards(tangent,Vector3.zero,resistance*dt);
  if(sliding){
   Vector3 down=gravity.normalized;
   float floor=Clamp(.68f+(steep-36)*.196f,.48f,6);
   if(stop)floor*=.65f;
   float deficit=floor-Vector3.Dot(velocity,down);
   if(deficit>0)velocity+=down*Min(deficit,dt*5.5f);
   if(stop&&v<floor+1.3f)velocity=Vector3.MoveTowards(velocity,down*floor,dt*12);
  }else if(stop&&speed<.38f){held=true;velocity=Vector3.zero;}
  slip=Lerp(slip,Clamp01(Abs(across)/5.5f+brake+steepFade*.46f),dt*10);
 }
 void Ground(Actions input,float dt,bool stopping){
  bool walk=gear==Walk,sled=gear==Sled;
  bool ice=material==3,rock=material==4||supportOffset>.04f;
  normal=supportOffset>0?Vector3.up:Land.Normal(pos,sled?.55f:walk?.29f:.38f);
  Vector3 gravity=Vector3.ProjectOnPlane(Physics.gravity,normal);
  float steep=Acos(Clamp01(normal.y))*Rad2Deg;
  float limit=walk?37f:ice?35.5f:38.5f;
  sliding=steep>limit-(sliding?1.45f:0);
  slideTime=sliding?slideTime+dt:0;
  if(sliding)held=false;
  Vector3 approach=velocity;
  velocity=Vector3.ProjectOnPlane(velocity,normal);
  if(fallen==0&&cooldown==0&&!recovered&&((walk&&steep>42&&slideTime>.38f)||(steep>59&&slideTime>.19f)))
   Eject(normal,velocity);
  if(fallen>0){Tumble(gravity,dt,stopping||input.drive<0);return;}

  float v=speed;
  float motion=SmoothStep(0,1,InverseLerp(.05f,sled?2.75f:1.5f,v));
  float steer=input.steer;
  brake=MoveTowards(brake,stopping?1:0,dt*(stopping?10:13));
  stance=MoveTowards(stance,input.fast&&!walk&&!stopping?1:0,dt*5);
  if(walk){
   edge=MoveTowards(edge,steer,dt*12);
   float yaw=steer*162*dt;
   int sign=steer>0?1:steer<0?-1:0;
   if(sign!=idleSign||v>.18f){idleSign=sign;idleTurn=0;}
   if(v<=.18f){yaw=Sign(yaw)*Min(Abs(yaw),Max(0,90-idleTurn));idleTurn+=Abs(yaw);}
   heading=Repeat(heading+yaw+input.mouse,360);
  }else{
   // Carving rotates both the bearing and tangential momentum. Previously only
   // the model turned, so a high-speed turn left the player going straight.
   float response=sled?5.2f:gear==Board?8.5f:9.8f;
   edge=MoveTowards(edge,steer*motion,dt*(steer==0?response*1.7f:response));
   float turnRate=sled?Min(76,910/(v+4)):Min(132,(gear==Board?1410:1510)/(v+4));
   float yaw=edge*turnRate*dt*motion;
   Vector3 before=Tangent(Direction,normal);
   heading=Repeat(heading+yaw,360);
   if(Abs(yaw)>.00001f&&v>.05f){
    float arc=Vector3.SignedAngle(before,Tangent(Direction,normal),normal);
    float coupling=(ice?.76f:sled?.86f:.964f)*(1-.48f*SmoothStep(0,1,InverseLerp(39,58,steep)));
    velocity=Quaternion.AngleAxis(arc*coupling,normal)*velocity;
   }
  }
  Vector3 f=Tangent(Direction,normal);
  if(walk)Footing(input,gravity,f,dt,stopping,steep,ice);
  else Ride(input,gravity,f,dt,stopping,steep,ice,rock);
  if(input.jump&&!sled&&jumpWait==0&&tent<0&&!sliding&&drink<=0){
   Launch(true);
   // Vertical impulse leaves the horizontal velocity untouched, including
   // on a traverse. Gravity alone bends the trajectory after takeoff.
   if(input.steer==0&&!stopping&&approach.sqrMagnitude>.15f){
    velocity.x=approach.x;velocity.z=approach.z;
    velocity.y=-(normal.x*velocity.x+normal.z*velocity.z)/Max(.45f,normal.y);
   }
   velocity.y+=walk?4.32f:4.55f+stance*.32f;jumpWait=.36f;
  }
 }
}

