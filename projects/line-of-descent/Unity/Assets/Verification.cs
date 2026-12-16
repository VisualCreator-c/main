using UnityEngine;
using System.IO;
using System.Collections;
using static UnityEngine.Mathf;
public partial class Freeride {
 int errors;
 bool review;
 Vector3 reviewEye,reviewFocus;
 float reviewFOV;
 IEnumerator Review(string title,Vector3 from,float target,float fov){
  review=true;showHud=false;
  reviewEye=from;reviewFocus=Vector3.up*target;reviewFOV=fov;
  for(int j=0;j<8;j++)yield return null;
  yield return Photo(title);
  review=false;showHud=true;firstFrame=true;
 }
 void FrameReview(){
   var origin=p.pos+Quaternion.Euler(0,p.heading,0)*reviewEye;
   cam.transform.SetPositionAndRotation(origin,Quaternion.LookRotation(p.pos+reviewFocus-origin));
   cam.fieldOfView=reviewFOV;
 }
 void Expect(bool value,string label){
  Debug.Log("DL "+(value?"PASS ":"FAIL ")+label);
  if(!value)errors++;
 }
 IEnumerator Photo(string title){
  yield return null;
  yield return null;
  if(!Application.isBatchMode){
   ScreenCapture.CaptureScreenshot(Path.Combine(Directory.GetCurrentDirectory(),title+".png"));
   for(int i=0;i<4;i++)yield return null;
  }else{
   RenderTexture target=RenderTexture.GetTemporary(Screen.width,Screen.height,24,RenderTextureFormat.ARGB32);
   var prev=RenderTexture.active;
   cam.targetTexture=target;
   cam.Render();
   RenderTexture.active=target;
   Texture2D pixels=new Texture2D(target.width,target.height,TextureFormat.RGB24,false);
   pixels.ReadPixels(new Rect(0,0,target.width,target.height),0,0);
   pixels.Apply();File.WriteAllBytes(title+".png",pixels.EncodeToPNG());Destroy(pixels);
   cam.targetTexture=null;RenderTexture.active=prev;RenderTexture.ReleaseTemporary(target);
  }
  Debug.Log("DL Frame "+title+" "+p.pos+" speed "+p.speed);
 }
 const float Tick=1f/120;
 void WalkCavern(){
  p.Place(Land.Door+Vector3.forward*2,180,0);
  for(int j=0;j<2550&&Land.Door.z-p.pos.z<52;j++){
   float v=Land.Door.z-p.pos.z+1.35f;
   float x=Land.Door.x+(Land.Id%2==0?1:-1)*SmoothStep(0,1,Clamp01(v/11))*(3.1f*Sin(v*.21f)-2.4f*Sin(v*.12f)+.115f*v);
   p.heading=180-Atan2(x-p.pos.x,1.35f)*Rad2Deg;
   p.Step(new Actions{drive=1},Tick);
  }
  Expect(Land.Door.z-p.pos.z>=52&&Land.Inside(p.pos)>.9f&&Free(p.pos),"walk both cave chambers "+Land.Id);
 }
 void Sim(int count,Actions keys){
  for(int j=0;j<count;j++){
   athlete.AdvanceWreckage(p,Tick);
   p.Step(keys,Tick);
   keys.jump=false;
   if(p.Grounded)stable=p.pos;
  }
 }
 Vector3 FindSlope(float degrees,float high){
  float angle=Cos(degrees*Deg2Rad),best=1e8f;
  Vector3 result=Land.At(0,0);
  for(int z=90;z<=1600;z+=7)for(int x=-540;x<=540;x+=6){
   var q=Land.At(x,z);
   float diff=Abs(Land.Normal(q).y-angle);
   if(diff>.05f)continue;
   float score=diff*1400+Abs(q.y-high);
   if(score>=best||!Free(q))continue;
   var d=Vector3.ProjectOnPlane(Vector3.down,Land.Normal(q));
   bool clear=true;
   for(int k=1;k<=5;k++){
    var s=Land.At(q.x+k*d.x,q.z+k*d.z);
    if(!Free(s)||Land.Normal(s).y>angle+.077f){clear=false;break;}
   }
   if(clear){best=score;result=q;}
  }
  Debug.Log("DL slope "+result+" degrees "+Acos(Land.Normal(result).y)*Rad2Deg);
  return result;
 }
 void CheckRocks(){
  Land.Prop[] nearby=new Land.Prop[2400];
  int n=Land.GetProps(0,500,165,nearby,nearby.Length);
  bool found=false;
  for(int j=0;j<n;j++){
   var rock=nearby[j];
   if(rock.kind!=1||rock.scale<.78f||rock.scale>1.8f)continue;
   var q=rock.pos;
   float top=Stonefield.HeightAt(rock,q);
   if(top<q.y+.36f||top>q.y+.92f||Land.Normal(q).y<.83f)continue;
   p.Place(q,0,0);p.hp=100;
   Sim(1,new Actions{jump=true});Sim(137,new Actions());
   if(Abs(p.pos.y-top)<.1f&&p.Grounded&&p.hp==100&&p.supportOffset>.32f){found=true;break;}
  }
  Expect(found,"boot jump lands on stone mesh without HP loss");
 }
 IEnumerator SlopeChecks(){
  Begin(2,0);
  var q=FindSlope(45,3439);
  float heading=Quaternion.LookRotation(Vector3.Cross(Vector3.up,Land.Normal(q))).eulerAngles.y;
  for(int i=0;i<4;i++){
   p.Place(q,heading,i);ResetView();
   Sim(34,new Actions{brake=i!=0});
   Expect(p.pos.y<q.y-.035f&&p.speed>.5f&&!p.held,"sideways starts sliding "+i);
   if(i==0){
    Expect(Vector3.Angle(p.Rotation*Vector3.up,Vector3.up)<9,"walker gravity upright");
    yield return Photo("fujiSlip");
   }
   for(int j=0;j<55;j++){Sim(2,new Actions{drive=-1,brake=true});if(i==0)yield return null;}
   Expect(p.pos.y<q.y-.85f,"brakes cannot pin sideways "+i+" drop "+(q.y-p.pos.y));
   if(i==0){
    Expect(p.fallen>0&&p.unloaded&&athlete.Loose==4,"backpack skis and poles follow their own path");
    yield return Photo("fujiTumble");
   }
  }
  var wall=FindSlope(65,3450);
  var n=Land.Normal(wall);
  p.Place(wall,Quaternion.LookRotation(new Vector3(-n.x,0,-n.z)).eulerAngles.y,3);
  Sim(120,new Actions{drive=1,fast=true,brake=false});
  Expect(n.y<.56f&&p.pos.y<wall.y-.55f,"cannot drive up a wall");
  CheckRocks();
  Begin(5,2);
  Expect(Land.GetProps(0,1500,3300,new Land.Prop[12],12)==0&&!Scenery.Hits(Land.Camp+Scenery.Stove[0]),"unobstructed park");
  p.Place(Land.Camp,0,2);
  Sim(480,new Actions{drive=1,steer=1,mouse=4});
  Expect(p.speed==0&&p.heading==0,"board no propulsion on flat and no idle spin");
  p.Place(Land.At(120,58),0,3,false);
  Sim(240,new Actions{drive=1,fast=true,mouse=1.6f});
  Expect(p.heading==0&&p.speed<17&&p.transmission>=2,"sled two seconds "+p.speed*3.6f+" km/h, keyboard steering only");
  int old=p.transmission;
  p.Shift(-1);Sim(15,new Actions{drive=1});
  Expect(p.manualGear&&p.transmission==old-1,"manual downshift");
  p.Shift(1);Sim(566,new Actions{drive=1});
  Expect(!p.manualGear&&p.transmission>=3,"automatic gearbox returns");
  yield return Photo("parkSled");
  for(int i=1;i<=3;i++){
   p.Place(Land.At(-.6f,99),3,i,false);
   p.velocity=p.Rotation*Vector3.forward*18;
   ResetView();yield return null;
   var parts=athlete.Probes();
   var offsets=new Vector3[parts.Length];var rotations=new Quaternion[parts.Length];
   for(int j=0;j<110&&p.air==0;j++){
    for(int k=0;k<parts.Length;k++){rotations[k]=parts[k].rotation;offsets[k]=parts[k].position-p.pos;}
    Sim(3,new Actions{steer=j>47?.45f:0});yield return null;
   }
   var pose=p.Rotation;
   float yaw0=p.heading;
   bool launch=p.air>0;
   float deviation=0;
   float meshDrift=0,meshAngle=0;
   for(int j=0;j<580&&p.air>0;j++){
    p.Step(new Actions{steer=1,mouse=3},Tick);
    deviation=Max(deviation,Quaternion.Angle(pose,p.Rotation));
    if(j%4==0||p.air==0){
     yield return null;
     for(int k=0;k<parts.Length;k++){
      if(!parts[k].gameObject.activeInHierarchy)continue;
      meshAngle=Max(meshAngle,Quaternion.Angle(rotations[k],parts[k].rotation));
      meshDrift=Max(meshDrift,(offsets[k]-(parts[k].position-p.pos)).magnitude);
     }
    }
    if(i==2&&j==45){yield return Photo("parkJump");}
   }
   Expect(meshDrift<.003f&&meshAngle<.1f,"visual poses held "+i+" angle "+meshAngle+" offset "+meshDrift);
   Expect(launch&&p.air==0&&Abs(yaw0-p.heading)<.01f&&deviation<.15f,"ramp takeoff through contact gear "+i+" max angle delta "+deviation);
  }
  for(int i=0;i<4;i++){
   p.Place(Land.Camp,0,i);p.hp=100;
   p.pos.y+=15;p.air=.001f;
   Sim(265,new Actions());
   Expect(p.hp==100&&p.Grounded,"15m safe "+i);
  }
  for(int mode=0;mode<2;mode++){
   for(int gear=0;gear<4;gear++){
    p.Place(Land.Camp,0,gear,false);p.immortal=mode==1;p.hp=100;
    p.pos.y+=110;p.air=.001f;p.velocity=Vector3.forward*11;
    int serial=p.crashSerial;
    bool upright=true;
    for(int t=0;t<820;t++){
     p.Step(new Actions(),Tick);
     upright&=!p.scared&&p.fallen==0&&p.gear==gear&&p.hp==100&&p.crashSerial==serial;
    }
    Expect(upright&&p.Grounded&&!p.HasLoose&&p.gearDamage==0,"plateau 110m landing no falls mode "+mode+" gear "+gear);
   }
  }
  Begin(4,1);
  float loss=0;
  for(int i=2;i<=3;i++){
   p.Place(Land.Camp,0,i);p.hp=100;p.pos.y+=44;p.air=.001f;
   Sim(245,new Actions());
   Expect(p.scared==(i==2),"fear only without sled "+i);
   Sim(160,new Actions());
   Expect(p.hp<100&&p.fallen>0&&p.gearDamage>0&&(i==2||100-p.hp<loss),"major impact attenuation "+i+" loss "+(100-p.hp));
   loss=100-p.hp;
  }
  ToggleMode();
  p.Place(Land.Camp,0,1);p.pos.y+=44;p.air=.001f;
  Sim(418,new Actions());
  Expect(p.immortal&&p.hp==100&&p.warmth==100&&p.gearDamage==0&&p.fallen>0,"freedom mode keeps physical ejection");
  Begin(5,2);
  p.Place(Land.At(0,63),0,2,false);Sim(225,new Actions{drive=1});ResetView();
  yield return Photo("freedom");
  SwitchView();Sim(75,new Actions{drive=1});yield return Photo("boardView");
  Expect(profile.firstPerson&&(cam.transform.position-p.pos).magnitude<2,"board POV");
  SwitchView();ToggleMode();Begin(4,1);
 }
 IEnumerator CheckPlayer(bool resume){
  Debug.Log("DL Unity "+Application.unityVersion+" "+SystemInfo.graphicsDeviceName);
  yield return null;
  if(System.Array.IndexOf(System.Environment.GetCommandLineArgs(),"--reel")>=0){
   yield return CaptureMotion();
   Application.Quit(0);yield break;
  }
  if(resume){
   Expect(profile.visits[0]==null&&profile.visits[1]==null&&profile.visits[2]==null&&profile.visits[3]==null,"empty saves remain empty");
   selection=0;Action();
   Expect(page==Page.Play&&Land.Id==4&&p.gear==2&&p.hp==91&&p.discovered&&torch&&Abs(p.pos.z-212)<.5f&&training<0,"restore in new process");
   Expect(profile.visits.Length==6&&Abs(p.gearDamage-.34f)<.01f,"restore equipment state and six slots");
   yield return Photo("restored");
   Debug.Log("DL DONE "+errors);Application.Quit(errors);yield break;
  }
  profile.trained=profile.immortal=profile.firstPerson=false;
  RideMeasurements();SelectWorld(0);TitlePose();Navigate(Page.Home);profile.last=-1;
  yield return Photo("menu");
  selection=0;Action();
  Expect(page==Page.Play&&training==0,"tutorial");
  yield return Photo("tutorial");TutorialNext(true);
  yield return Photo("camp");
  yield return Review("portrait",new Vector3(.80f,1.63f,1.22f),1.46f,39);
  yield return Review("coat",new Vector3(-1.05f,1.63f,-1.23f),1.31f,47);
  Sim(161,new Actions{steer=1});Expect(Abs(p.heading-270)<.1f&&p.speed==0,"limited walking turn at rest");p.heading=180;
  Sim(26,new Actions{jump=true,drive=1});Expect(p.flight>.1f,"jump on foot");
  Sim(118,new Actions());Expect(p.Grounded,"foot landing");
  p.Place(Land.Camp,180,0);
  Sim(50,new Actions{drive=1,fast=true});
  yield return Review("running",new Vector3(3.21f,1.14f,.57f),.95f,42);
  var tent=Land.Camp+Scenery.Tents[0];
  var f=Scenery.TentRot(0)*Vector3.forward;
  p.Place(tent+f*4,Quaternion.LookRotation(-f).eulerAngles.y,0);
  Sim(139,new Actions{drive=1});Sim(36,new Actions());
  Expect(p.tent==0,"walk through tent entrance");
  p.hp=70;p.warmth=47;p.Tea();Sim(135,new Actions());ResetView();
  Expect(p.hp>90&&p.warmth==100&&p.drink>0,"tea and warmth");
  yield return Photo("tea");
  p.Place(Land.Camp+new Vector3(3.9f,0,-8),0,0);
  float preHit=p.hp;
  Sim(240,new Actions{drive=1,fast=true});Expect(p.hp==preHit&&p.pos.z<Land.Length+1,"running impact no HP loss");
  p.Place(Land.Door+Vector3.forward*3,180,0);
  torch=true;Sim(200,new Actions{drive=1});ResetView();
  Expect(Land.Inside(p.pos)>.25f,"subterranean opening");
  yield return Photo("cave");
  Sim(30,new Actions());p.heading=0;Sim(260,new Actions{drive=1});
  Expect(Land.Inside(p.pos)==0,"cave exit");
  torch=false;
  p.Place(Land.Camp,180,3);
  Sim(110,new Actions{drive=1});ResetView();
  Expect(p.speed>2&&p.speed<6,"sled throttle");yield return Photo("sled");
  SwitchView();yield return Photo("driver");
  Expect(profile.firstPerson&&(cam.transform.position-p.pos).magnitude<2,"sled POV");
  SwitchView();
  p.Place(Land.Camp,180,0);hour=22;ResetView();yield return Photo("night");
  Navigate(Page.Map);yield return Photo("map");
  Navigate(Page.Help);yield return Photo("help");
  Navigate(Page.Settings);yield return Photo("settings");
  Navigate(Page.Play);hour=10.4f;
  for(int gear=1;gear<=2;gear++)for(int k=1;k<=4;k++){
   p.Place(Land.At(0,35),0,gear,false);p.velocity=p.Rotation*Vector3.forward*13;
   Sim(1,new Actions{jump=true});
   bool started=p.Trick(k);
   Sim(41,new Actions());ResetView();
   for(int f1=0;f1<6;f1++)yield return null;
   yield return Photo("trick"+gear+k);
   Sim(64,new Actions());Expect(started&&p.doneTrick==k,"trick "+gear+" "+k);
   Sim(170,new Actions());Expect(p.hp>0,"landing");
  }
  p.Place(Land.Camp+new Vector3(3.9f,0,-13),0,1,false);
  p.velocity=Vector3.forward*21;
  for(int j=0;j<47;j++){Sim(2,new Actions());yield return null;}var collision=p.pos;
  Expect(p.fallen>0&&p.hp>=81,"soft collision, fall");for(int j=0;j<13;j++){Sim(2,new Actions());yield return null;}
  Expect((p.pos-collision).magnitude>.19f,"inertial sliding");yield return Photo("fall");
  Sim(410,new Actions());Expect(p.fallen==0&&p.gear==0&&p.unloaded&&p.damage[1]>0,"recovery without equipment");
  p.Place(Land.Camp+new Vector3(3.9f,0,-12),0,3,false);p.velocity=Vector3.forward*31;
  ResetView();
  for(int j=0;j<59;j++){Sim(2,new Actions());yield return null;}
  Expect(p.fallen>0&&p.unloaded&&p.gearDamage>.55f&&athlete.Loose==1&&!p.scared,"sled crash and separate damaged chassis");
  yield return Photo("ejection");
  p.Place(Land.Camp,0,1);p.air=.01f;p.pos+=Vector3.up*.001f;Sim(1,new Actions());
  Expect(p.flight==0,"one millimeter ignored");
  for(int i=0;i<5;i++){
   ChooseMountain(i);Begin(i,1);
   var objects=new Land.Prop[6000];
   int total=Land.GetProps(0,0,320,objects,objects.Length),spires=0,ice=0;
   for(int k=0;k<total;k++){
    if(objects[k].kind==2)spires++;
    if(objects[k].kind==3)ice++;
   }
   Expect(spires>40&&(i<3||ice>50),"rock and ice groups "+i+" total "+total+" stone "+spires+" ice "+ice);
   Sim(300,new Actions{drive=1});
   for(int j=0;j<20;j++){Sim(2,new Actions{drive=1});yield return null;}
   Expect(p.pos.z>5,"ski descent "+i);
   yield return Photo("ski"+i);
   if(i==0){
    yield return Review("plant",new Vector3(3.31f,1.00f,1.75f),.92f,39);
    yield return Review("skier",new Vector3(-1.48f,1.24f,2.77f),.9f,44);
    profile.firstPerson=true;pitch=17;firstFrame=true;
    yield return Photo("first");profile.firstPerson=false;pitch=0;firstFrame=true;
    p.Place(Land.At(-6,Land.Length*.68f),0,2,false);p.velocity=p.Direction*14;
    for(int j=0;j<20;j++){Sim(2,new Actions{drive=1});yield return null;}
    yield return Photo("forest");
    p.Place(Land.At(15,Land.Length*.59f),18,2,false);p.velocity=p.Direction*11;
    for(int j=0;j<20;j++){Sim(2,new Actions{drive=1});yield return null;}
    ResetView();yield return Photo("grove");
    // Measure real elapsed time without writing screenshots during this run.
    for(int warm=0;warm<8;warm++)yield return null;
    double before=Time.realtimeSinceStartupAsDouble;
    for(int j=0;j<90;j++){Sim(2,new Actions{drive=1,steer=Sin(j*.07f)*.44f});yield return null;}
    Debug.Log("DL forest "+(90/(Time.realtimeSinceStartupAsDouble-before)).ToString("F1")+" fps "+Screen.width+"x"+Screen.height);
   }
   WalkCavern();
   if(i==0){torch=true;ResetView();yield return Photo("chamber");torch=false;}
  }
  yield return SlopeChecks();
  yield return ReturnToRide();
  Begin(4,1);
  p.Place(Land.At(0,96)+Vector3.up*20,0,1,false);
  p.pos.y+=42;p.air=.01f;p.velocity=Vector3.forward*18;
  Sim(189,new Actions());ResetView();Expect(p.flight>1.45f,"long flight");yield return Photo("freefall");
  float startHp=p.hp;Sim(360,new Actions());
  Expect(p.hp>=startHp-19&&p.hp<startHp,"landing damage capped");
  p.Place(Land.At(0,212),0,2);stable=p.pos;p.hp=91;p.discovered=true;torch=true;p.damage[2]=.34f;
  SaveGame();Expect(File.Exists(Path.Combine(Directory.GetCurrentDirectory(),"test-profile/freeride.json")),"save");
  Debug.Log("DL DONE "+errors);
  Application.Quit(errors);
 }
 // Record a sequence of fully simulated frames with a deterministic clock.
 // The regular game and the checks above never enter this capture path.
 IEnumerator CaptureMotion(){
  profile.trained=true;profile.firstPerson=false;profile.detail=true;
  Time.captureDeltaTime=1f/30;
  string dir=Directory.CreateDirectory("motion").FullName;
  int index=0;
  var target=RenderTexture.GetTemporary(Screen.width,Screen.height,24,RenderTextureFormat.ARGB32);
  var tex=new Texture2D(target.width,target.height,TextureFormat.RGB24,false);
  int[] count={45,64,65,136,66,57,65};
  for(int shot=0;shot<count.Length;shot++){
   Begin(shot==3||shot==4?5:shot==6?2:0,shot==0?0:shot==2?2:1);
   profile.firstPerson=shot==4;
   hour=shot==0?15.7f:shot==1?10.6f:shot==2?15.52f:10.4f;
   if(shot>0&&shot<3){
    p.Place(Land.At(0,shot==2?33:15),0,shot==2?2:1,false);
    p.velocity=p.Rotation*Vector3.forward*(shot==1?6:shot==2?12:19);
   }
   if(shot==3){p.Place(Land.At(-.6f,99),3,2,false);p.velocity=p.Rotation*Vector3.forward*18;}
   if(shot==4){p.Place(Land.At(40,39),0,3,false);p.velocity=p.Rotation*Vector3.forward*22;hour=14;}
   if(shot==5){p.Place(Land.Camp+new Vector3(3.9f,0,-18),0,3,false);p.velocity=Vector3.forward*32;hour=15.4f;}
   if(shot==6){var spot=Land.At(-504,356);p.Place(spot,Quaternion.LookRotation(Vector3.Cross(Vector3.up,Land.Normal(spot))).eulerAngles.y,0);}
   ResetView();showHud=false;
   review=shot!=4;
   for(int f=-5;f<count[shot];f++){
    float t=Clamp01((float)f/(count[shot]-1));
    if(shot==0){
     reviewEye=new Vector3(.86f-.75f*t,1.56f,1.32f+.38f*t);
     reviewFocus=new Vector3(.16f,1.42f,0);reviewFOV=43;
    }else if(shot==1){
     float a=1.89f-t*1.56f;
     reviewEye=new Vector3(Sin(a)*3.94f,1.10f+1.23f*t,Cos(a)*3.94f);
     reviewFocus=Vector3.up*.92f;reviewFOV=39;
     Sim(4,new Actions{drive=1});
    }else if(shot==2){
     reviewEye=new Vector3(-3.96f+t*2.15f,1.46f,1.39f+t*2.23f);
     reviewFocus=Vector3.up*.78f;reviewFOV=43;
     Sim(4,new Actions{drive=1,jump=f==12});
     if(f==14)Expect(p.Trick(2),"filmed Method");
    }else if(shot==3){
     reviewEye=new Vector3(-4.4f,1.28f,-2.61f+3.1f*t);reviewFocus=Vector3.up*.83f;reviewFOV=43;
     Sim(4,new Actions{steer=f>=32&&f<41?.39f:0});
     if(f==count[shot]-1)Debug.Log("DL park touchdown air="+p.air+" velocity="+p.velocity);
    }else if(shot==4){
     Sim(4,new Actions{drive=1,steer=Sin(t*6.28f)*.19f});
    }else if(shot==5){
     reviewEye=new Vector3(-5.31f,2.53f+.49f*t,-3.21f);
     reviewFocus=Vector3.up*.85f;reviewFOV=49;
     Sim(4,new Actions());
    }else{
     reviewEye=new Vector3(-3.18f,2.54f,3.17f);reviewFocus=Vector3.up*.86f;reviewFOV=51;
     Sim(4,new Actions());
    }
    yield return null;
    if(f<0)continue;
    var before=RenderTexture.active;
    cam.targetTexture=target;
    cam.Render();RenderTexture.active=target;
    tex.ReadPixels(new Rect(0,0,target.width,target.height),0,0,false);
    tex.Apply(false);
    File.WriteAllBytes(Path.Combine(dir,"clip"+index.ToString("D4")+".jpg"),tex.EncodeToJPG(95));
    cam.targetTexture=null;RenderTexture.active=before;
    index++;
   }
   Debug.Log("DL reel shot "+shot+" frame "+index+" position "+p.pos);
  }
  Destroy(tex);RenderTexture.ReleaseTemporary(target);
 }
}

public sealed partial class Rider {
 internal int Loose=>wreckCount;
 internal Transform[] Probes()=>new[]{root,jacket,helmet,arms[0],arms[1],sleeves[0],sleeves[1],gloves[0],gloves[1],boots[0],boots[1],skis[0],skis[1],board,chassis,sled};
}
