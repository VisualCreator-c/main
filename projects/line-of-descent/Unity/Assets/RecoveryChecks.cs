using UnityEngine;
using System.Collections;
using static UnityEngine.Mathf;

public partial class Freeride {
 IEnumerator ReturnToRide(){
  for(int k=1;k<=3;k++){
   Begin(4,k);p.Place(Land.Camp+new Vector3(19,0,-16),0,k,false);ResetView();
   p.pos.y+=32;p.air=.001f;p.velocity=Vector3.forward*5.4f;
   for(int j=0;j<210&&p.fallen==0;j++){Sim(2,new Actions());if(j%4==0)yield return null;}
   yield return null;
   Expect(p.fallen>0&&p.HasLoose&&!p.Critical(k),"loose equipment created "+k);
   int shot=0;float[] phases={.22f,.41f,.93f,1.82f,2.23f,2.66f};
   for(int j=0;j<240&&p.fallen>0;j++){
    Sim(2,new Actions());yield return null;
    if(k==3&&shot<phases.Length&&p.fallTime>phases[shot]){
     yield return Photo("fallStage"+shot++);
    }
   }
   Sim(120,new Actions());yield return null;
   float wear=p.damage[k];
   Expect(p.Grounded&&p.gear==0&&p.HasLoose&&p.LooseDistance<30,"post-fall control "+k+" distance "+p.LooseDistance);
   if(k==3){
    var seen=p.LoosePosition;SaveGame();Begin(4,0,true);yield return null;yield return null;
    Expect(p.HasLoose&&(p.LoosePosition-seen).magnitude<.5f&&p.damage[3]==wear,"reload nearby sled");
    profile.visits[4]=null;profile.last=-1;
   }
   if(p.HasLoose){
    for(int j=0;j<900&&!p.CanRecover;j++){
     var d=p.LoosePosition-p.pos;p.heading=Atan2(d.x,d.z)*Rad2Deg;
     Sim(1,new Actions{drive=1});
    }
    if(k==3){
     Sim(45,new Actions());ResetView();yield return Photo("returnSled");
     var d=p.LoosePosition-p.pos;d.y=0;d.Normalize();p.heading=Atan2(d.x,d.z)*Rad2Deg;
     Sim(195,new Actions{drive=1});
     float ahead=Vector3.Dot(p.LoosePosition-p.pos,d);
     Expect(ahead>.4f&&p.CanRecover,"capsule blocked by loose sled "+ahead);
     yield return Photo("atSled");
     p.damage[k]=.92f;
     Expect(!p.Equip(k)&&p.HasLoose&&p.gear==0,"broken sled refuses remount");
     p.damage[k]=wear;
    }
    bool ok=p.Equip(k);yield return null;
    Expect(ok&&p.gear==k&&!p.HasLoose&&athlete.Loose==0&&p.gearDamage==wear,"remount without repair or duplicate "+k);
    if(k==3){
     Sim(230,new Actions{drive=1});yield return null;
     Expect(p.speed>3,"drive after recovery");
     yield return Photo("ridingAgain");
    }
   }
  }
  Begin(5,2);
  for(int i=1;i<=3;i++){
   p.Place(Land.At(0,2),0,i,false);
   bool clean=true;
   int lips=0;float maxGap=0;
   for(int j=0;j<3600;j++){
    float old=p.flight;
    p.Step(new Actions{drive=1,fast=true},Tick);
    if(old==0&&p.flight>0)lips++;
    maxGap=Max(maxGap,p.pos.y-Land.Bed(p.pos));
    clean&=p.gear==i&&p.fallen==0&&!p.unloaded&&!p.scared;
   }
   Expect(clean&&p.pos.z>240&&lips>=1&&maxGap>.15f,"30s unbroken ramp run "+i+" distance "+p.pos.z+" jumps "+lips);
  }
  for(int k=1;k<=3;k++){
   p.Place(Land.At(210,330),90,k,true);
   Sim(144,new Actions{steer=-1,drive=1});
   Expect(p.speed>1&&Abs(DeltaAngle(90,p.heading))>10,"start across slope "+k);
  }
  for(int k=0;k<=2;k++){
   p.Place(Land.At(240,210),74,k,false);p.velocity=p.Rotation*Vector3.forward*(k==0?3:13);
   var track=p.velocity;track.y=0;
   Sim(1,new Actions{jump=true});
   var launched=p.velocity;launched.y=0;
   float gap=0;
   for(int j=0;j<165&&p.air>0;j++){
    gap=Max(gap,p.pos.y-Land.Bed(p.pos));
    Sim(1,new Actions());
   }
   Expect(gap>.45f&&gap<1.36f&&Vector3.Angle(launched,track)<.5f&&p.Grounded,"jump without lateral impulse "+k+" clearance "+gap);
  }
 }
}
