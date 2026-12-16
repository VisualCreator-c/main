using UnityEngine;
using static UnityEngine.Mathf;
public partial class Freeride {
 void RideMeasurements(){
  Begin(2,0);p.immortal=false;
  Vector3 hill=FindSlope(32,3439);
  var n=Land.Normal(hill);
  float yaw0=Atan2(n.x,n.z)*Rad2Deg;
  for(int k=1;k<=3;k++){
   p.Place(hill,yaw0,k,false);
   p.velocity=p.Rotation*Vector3.forward*14;
   float stop=-1;
   for(int j=0;j<396;j++){
    p.Step(new Actions{drive=-1},Tick);
    if(stop<0&&p.speed<.05f)stop=(j+1)*Tick;
   }
   Debug.Log("DL BRAKE gear="+k+" dist="+p.distance+" stop="+stop+" endSpeed="+p.speed+" fall="+p.fallen);
   Expect(stop>0&&stop<2.8f&&p.held&&p.speed<.04f&&p.distance<22&&p.fallen==0,"brake on 32 degree slope "+k);
   p.Place(hill,yaw0,k,false);p.velocity=p.Rotation*Vector3.forward*14;
   int serial=p.crashSerial;
   float ride=0,nose=0;
   for(int j=0;j<106;j++){
    p.Step(new Actions{steer=1},Tick);
    if(j==89){
     ride=DeltaAngle(yaw0,Atan2(p.velocity.x,p.velocity.z)*Rad2Deg);
     nose=DeltaAngle(yaw0,p.heading);
     Expect(p.crashSerial==serial,"clear approach "+k);
    }
    if(p.crashSerial!=serial){Debug.Log("DL CONTACT "+k+" tick "+j+" pos "+p.pos+" impact normal "+p.crashNormal);break;}
   }
   // The turn runs into an outcrop on tick 102-104. Test the actual
   // tangent at 0.75s and the subsequent obstacle impact independently.
   if(k>=2)Expect(p.crashSerial==serial+1&&p.fallen>0,"outcrop contact on bend "+k);
   Debug.Log("DL CARVE gear="+k+" path="+ride+" yaw="+nose);
   Expect(ride>(k==3?15:23)&&Abs(nose-ride)<16,"actual downhill turn "+k);
  }
  Vector3 side=Land.At(-504,356);
  p.Place(side,Quaternion.LookRotation(Vector3.Cross(Vector3.up,Land.Normal(side))).eulerAngles.y,0);
  int initial=p.crashSerial;
  float recovered=-1;
  for(int j=0;j<1440;j++){
   p.Step(new Actions(),Tick);
   if(p.fallen==0&&p.crashSerial>initial&&recovered<0)recovered=(j+1)*Tick;
  }
  Debug.Log("DL RECOVER seconds="+recovered+" distance="+p.distance+" endSpeed="+p.speed+" falls="+(p.crashSerial-initial));
  Expect(recovered>0&&recovered<4.5f&&p.fallen==0&&p.crashSerial==initial+1,"regain control on steep traverse");
  Begin(5,2);
  for(int k=1;k<=3;k++){
   p.Place(Land.At(180,215),0,k,false);p.velocity=p.Rotation*Vector3.forward*19;
   float err=0;
   for(int j=0;j<165;j++){
    p.Step(new Actions{steer=j<83?1:-1},Tick);
    float yaw=Atan2(p.velocity.x,p.velocity.z)*Rad2Deg;
    err=Max(err,Abs(DeltaAngle(p.heading,yaw)));
   }
   Debug.Log("DL SLALOM gear="+k+" worst slip="+err);
   Expect(err<14,"slalom response "+k);
   Sim(420,new Actions{brake=true});
   var point=p.pos;
   Sim(90,new Actions{drive=1});
   Expect((point-p.pos).magnitude>.4f,"release brake and restart "+k);
  }
 }
}

