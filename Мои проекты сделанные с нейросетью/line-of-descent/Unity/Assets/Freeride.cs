using System;
using System.IO;
using UnityEngine;
using static UnityEngine.Mathf;

public partial class Freeride : MonoBehaviour {
 enum Page {Home,Mountains,Start,Pause,Play,Map,Settings,Help,Credits}
 Page page=Page.Home,parent;
 int selection,chosen;
 bool live,torch,showHud=true,debug,firstFrame=true,testing;
 float lookTimer;
 float hour=11,yaw,pitch,orbit,zoom,clock,accumulator,saveClock,tilt,infoTimer,frameRate=60;
 int training=-1;
 string info="";
 Movement p=new Movement();
 Landscape terrain;
 Scenery forest;
 Weather weather;
 Rider athlete;
 Camera cam;
 Optics optics;
 Light sun;
 AlpineAudio sound;
 Journal profile;
 MapUI map;
 Vector3 stable;
 Visit pendingLoose;
 float jumpBuffer;
 Vector4[] fires=new Vector4[8];
 static readonly string[] Gear={"Пешком","Лыжи","Сноуборд","Снегоход"};
 static readonly string[] TrickNames={"Орёл","Даффи","Вертолёт 360°","Сальто назад","Инди-грэб","Метод","Сальто вперёд","Корк 360°"};
 static readonly KeyCode[] TrickKeys={KeyCode.Z,KeyCode.X,KeyCode.C,KeyCode.V};
 [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
 static void Boot(){new GameObject("Линия спуска").AddComponent<Freeride>();}
 void Start(){
  var args=Environment.GetCommandLineArgs();
  testing=Array.IndexOf(args,"--alpine-test")>=0||Array.IndexOf(args,"--check-save")>=0;
  if(testing)Application.runInBackground=true;
  profile=Journal.Read(testing?Path.Combine(Directory.GetCurrentDirectory(),"test-profile"):Application.persistentDataPath,testing);
  cam=new GameObject("Камера").AddComponent<Camera>();
  cam.tag="MainCamera";cam.nearClipPlane=.065f;cam.farClipPlane=21500;
  cam.allowHDR=false;cam.allowMSAA=true;cam.renderingPath=RenderingPath.Forward;
  cam.gameObject.AddComponent<AudioListener>();
  optics=cam.gameObject.AddComponent<Optics>();
  sun=RenderSettings.sun;
  if(!sun){sun=new GameObject("Sun").AddComponent<Light>();sun.type=LightType.Directional;RenderSettings.sun=sun;}
  sun.shadows=LightShadows.Soft;sun.shadowBias=.035f;sun.shadowNormalBias=.24f;
  RenderSettings.skybox=new Material(Resources.Load<Shader>("Horizon"));
  Geometry.Shared=new Material(Resources.Load<Shader>("Alpine"));
  string[] maps={"_IcePowder","_PowderSlope","_PowderAO","_Shale","_ShaleSlope","_ShaleAO"};
  string[] channels={"Diffuse","nor_gl","AO"};
  for(int m=0;m<maps.Length;m++){
   var tex=Resources.Load<Texture2D>((m<3?"snow_02_":"rock_01_")+channels[m%3]);
   Shader.SetGlobalTexture(maps[m],tex);
  }
  terrain=new Landscape();forest=new Scenery();athlete=new Rider();weather=new Weather();map=new MapUI();
  sound=gameObject.AddComponent<AlpineAudio>();
  font=Font.CreateDynamicFontFromOSFont(new[]{"Segoe UI","Arial"},30);
  bold=Font.CreateDynamicFontFromOSFont(new[]{"Segoe UI Black","Arial Black","Arial"},60);
  ApplyGraphics();
  SelectWorld(0);TitlePose();
  LockMouse();
  if(testing)StartCoroutine(CheckPlayer(Array.IndexOf(args,"--check-save")>=0));
 }
 void ApplyGraphics(){
  QualitySettings.vSyncCount=testing?0:1;
  Application.targetFrameRate=testing?120:144;
  QualitySettings.antiAliasing=profile.detail?4:0;
  QualitySettings.shadows=profile.detail?ShadowQuality.All:ShadowQuality.HardOnly;
  QualitySettings.shadowResolution=profile.detail?ShadowResolution.VeryHigh:ShadowResolution.Medium;
  QualitySettings.shadowDistance=profile.detail?116:65;
  QualitySettings.shadowCascades=profile.detail?4:2;
  QualitySettings.shadowCascade4Split=new Vector3(.081f,.224f,.52f);
  QualitySettings.anisotropicFiltering=AnisotropicFiltering.Enable;
  optics.Configure(profile.detail);
  if(!testing&&Screen.fullScreen!=profile.fullscreen)Screen.fullScreen=profile.fullscreen;
 }
 void SelectWorld(int id){
  Land.Set(id);terrain.Reset(profile.detail);forest.Reset();weather.Reset();
  firstFrame=true;
 }
 void TitlePose(){
  live=false;
  p=new Movement();hour=Land.Id==0?15.7f:15.5f;torch=false;
  if(Land.Id==0)p.Place(Land.Camp,180,0);
  else p.Place(Land.At(-6,42),18,1);
 }
 void LockMouse(){
  if(testing)return;
  Cursor.visible=false;
  Cursor.lockState=page==Page.Play?CursorLockMode.Locked:CursorLockMode.Confined;
 }
 void Navigate(Page destination,int row=0){
  page=destination;selection=row;accumulator=0;
  LockMouse();orbit=mouseAcc=0;jumpBuffer=queueTime=0;
  if(destination==Page.Play)firstFrame=true;
 }
 void SaveGame(){
  if(!live||testing&&quitting)return;
  profile.last=Land.Id;
  profile.visits[Land.Id]=new Visit{valid=true,pos=p.hp>0?stable:Land.Camp,heading=p.heading,hp=p.hp>0?p.hp:100,
   gear=p.hp>0&&p.fallen==0?p.gear:0,carry=p.carry,unloaded=p.unloaded,damage=(float[])p.damage.Clone(),hour=hour,discovered=p.discovered,light=torch,warmth=p.warmth};
  if(p.HasLoose&&p.hp>0){
   var slot=profile.visits[Land.Id];
   slot.looseType=p.crashGear;slot.looseCenter=p.LoosePosition;slot.looseRotation=p.LooseRotation;
  }
  if(!profile.Save())Notify("Ошибка записи сохранения");
  saveClock=0;
 }
 void Notify(string msg){info=msg;infoTimer=1.5f;}
 void ResetView(){stable=p.pos;mouseAcc=lookTimer=0;tilt=0;weather.Reset();firstFrame=true;pitch=orbit=zoom=saveClock=0;infoTimer=0;showHud=true;}
 void Relocate(bool summit,int gear){
  pendingLoose=null;
  if(p.hp<=0||!summit){p.hp=100;p.warmth=100;}
  p.Place(summit?Land.At(0,2):Land.Camp,summit?0:180,gear,!summit&&Land.Id!=5);
  if(!summit){System.Array.Clear(p.damage,0,4);p.gearDamage=0;}
  Navigate(Page.Play);ResetView();
 }
 bool Free(Vector3 candidate){
  if(Scenery.Hits(candidate)||Land.Blocked(candidate.x,candidate.y,candidate.z)!=0)return false;
  if(Land.Inside(candidate)>0)return true;
  Land.Prop[] nearby=new Land.Prop[32];
  int n=Land.GetProps(candidate.x,candidate.z,6,nearby,nearby.Length);
  for(int j=0;j<n;j++){
   var v=nearby[j].pos-candidate;v.y=0;
   if(v.magnitude>=nearby[j].radius+.7f)continue;
   if(nearby[j].kind==0||Stonefield.HeightAt(nearby[j],candidate)>candidate.y+.2f)return false;
  }
  return true;
 }
 void Begin(int id,int gear,bool resume=false){
  if(id!=Land.Id)SelectWorld(id);
  pendingLoose=null;
  live=true;p=new Movement{immortal=profile.immortal};hour=10.6f;torch=false;
  var visit=profile.visits[id];
  p.discovered=visit?.discovered??false;
  if(resume&&visit!=null){
   Vector3 spot=visit.pos;
   if(Abs(spot.x)>12000||Abs(spot.z)>23000||float.IsNaN(spot.sqrMagnitude))spot=Land.Camp;
   if(visit.legacy)spot.y=Land.Height(spot.x,spot.z);
   if(spot.y<Land.Bed(spot)||spot.y>Land.Bed(spot)+24)spot.y=Land.Bed(spot);
   if(!Free(spot)){
    Vector3 original=spot;spot=Land.Camp;
    for(int k=1;k<=50;k++){
     Vector3 alternate=Land.At(original.x+Cos(k*2.4f)*k*.34f,original.z+Sin(k*2.4f)*k*.34f);
     if(Free(alternate)){spot=alternate;break;}
    }
   }
   if(visit.damage!=null&&visit.damage.Length==4)p.damage=(float[])visit.damage.Clone();
   p.Place(spot,visit.heading,Clamp(visit.gear,0,3));p.unloaded=visit.unloaded;
   if(p.gear==0&&p.unloaded&&visit.looseType>=1&&visit.looseType<=3&&
      visit.looseCenter.sqrMagnitude<9e8f&&Quaternion.Dot(visit.looseRotation,visit.looseRotation)>.8f){
    p.crashGear=visit.looseType;pendingLoose=visit;
   }
   p.carry=Clamp(visit.carry,1,2);p.hp=Clamp(visit.hp,1,100);p.warmth=Clamp(visit.warmth,0,100);
   hour=visit.hour;torch=visit.light;Navigate(Page.Play);ResetView();
  }else Relocate(gear==1||gear==2||id==5,gear);
  if(p.immortal)p.hp=p.warmth=100;
  training=profile.trained?-1:0;
 }
 void TutorialNext(bool skip){
  if(skip||++training>=Lessons.Length){training=-1;profile.trained=true;profile.Save();}
 }
 void ReturnHome(){
  SaveGame();training=-1;SelectWorld(0);TitlePose();Navigate(Page.Home);
 }
 void Back(){
  if(page==Page.Play){Navigate(Page.Pause);return;}
  if(page==Page.Map||page==Page.Pause){Navigate(Page.Play);return;}
  if(page==Page.Home){selection=HomeRows.Length-1;return;}
  if(page==Page.Mountains){SelectWorld(0);TitlePose();Navigate(Page.Home,2);return;}
  if(page==Page.Start){Navigate(Page.Mountains,chosen);return;}
  if(page==Page.Credits){Navigate(Page.Help);return;}
  if(page==Page.Settings)profile.Save();
  Navigate(parent);
 }
 void ChooseMountain(int i){
  if(i<0||i>=Land.Names.Length)return;
  chosen=i;
  if(Land.Id!=i){SelectWorld(i);TitlePose();}
 }
 void Action(){
  sound.Cue(0);
  if(page==Page.Home){
   int id=Max(0,profile.last);
   switch(selection){
    case 0:Begin(id,0,profile.last>=0);break;
    case 1:Begin(id,1);break;
    case 2:ChooseMountain(id);Navigate(Page.Mountains,id);break;
    case 3:ToggleMode();break;
    case 4:parent=page;Navigate(Page.Settings);break;
    case 5:parent=page;Navigate(Page.Help);break;
    case 6:Application.Quit();break;
   }
  }else if(page==Page.Pause){
   switch(selection){
    case 0:Navigate(Page.Play);break;
    case 1:SaveGame();Navigate(Page.Play);break;
    case 2:Relocate(true,p.gear==0?p.carry:p.gear);break;
    case 3:Relocate(false,0);break;
    case 4:parent=page;Navigate(Page.Settings);break;
    case 5:parent=page;Navigate(Page.Help);break;
    case 6:training=0;Navigate(Page.Play);break;
    case 7:ReturnHome();break;
    case 8:SaveGame();Application.Quit();break;
   }
  }else if(page==Page.Mountains){
   if(selection==Land.Names.Length){Back();return;}
   ChooseMountain(selection);Navigate(Page.Start);
  }else if(page==Page.Start){
   int slot=selection-(profile.visits[chosen]==null?0:1);
   if(slot==4)Back();else Begin(chosen,Max(slot,0),slot<0);
  }else if(page==Page.Settings){
   if(selection==SettingsRows.Length-1)Back();else Adjust(1);
  }else if(page==Page.Help){if(selection==0)Back();else Navigate(Page.Credits);}
  else Back();
 }
 void ToggleMode(){
  p.immortal=profile.immortal=!profile.immortal;
  if(p.immortal)p.hp=p.warmth=100;
  profile.Save();
 }
 void Adjust(int direction){
  switch(selection){
   case 0:ToggleMode();break;
   case 1:profile.detail=!profile.detail;ApplyGraphics();terrain.Reset(profile.detail);forest.Reset();break;
   case 2:profile.fullscreen=!profile.fullscreen;ApplyGraphics();break;
   case 3:profile.master=(profile.master+11+direction)%11;break;
   case 4:profile.nature=(profile.nature+11+direction)%11;break;
   case 5:profile.music=(profile.music+11+direction)%11;break;
   case 6:profile.snow=(profile.snow+3+direction)%3;break;
   case 7:profile.dynamicFov=!profile.dynamicFov;break;
   case 8:profile.sensitivity=1+(profile.sensitivity+9+direction)%10;break;
  }
 }
 static bool Hit(KeyCode k)=>Input.GetKeyDown(k);
 static bool Down(KeyCode a,KeyCode b)=>Input.GetKey(a)||Input.GetKey(b);
 void SwitchView(){
  profile.firstPerson=!profile.firstPerson;
  pitch=orbit=lookTimer=0;firstFrame=true;
  profile.Save();
 }
 void Keys(){
  if(Hit(KeyCode.F11)){profile.fullscreen=!profile.fullscreen;ApplyGraphics();profile.Save();}
  if(Hit(KeyCode.Escape)){Back();return;}
  if(page==Page.Map){if(Hit(KeyCode.M)||Hit(KeyCode.Tab)||Hit(KeyCode.Return))Back();return;}
  if(page!=Page.Play){
   int steps=(Hit(KeyCode.DownArrow)||Hit(KeyCode.S)?1:0)-(Hit(KeyCode.UpArrow)||Hit(KeyCode.W)?1:0);
   if(steps!=0){
    int n=CountRows();selection=(selection+n+steps)%n;
    if(page==Page.Mountains)ChooseMountain(selection);
   }
   if(page==Page.Home&&selection==3&&(Hit(KeyCode.LeftArrow)||Hit(KeyCode.RightArrow)||Hit(KeyCode.A)||Hit(KeyCode.D)))ToggleMode();
   if(page==Page.Settings){
    if(Hit(KeyCode.LeftArrow)||Hit(KeyCode.A))Adjust(-1);
    if(Hit(KeyCode.RightArrow)||Hit(KeyCode.D))Adjust(1);
   }
   if(Hit(KeyCode.Return)||Hit(KeyCode.Space))Action();
   return;
  }
  if(Hit(KeyCode.F1)){parent=Page.Pause;Navigate(Page.Help);return;}
  if(Hit(KeyCode.Tab)||Hit(KeyCode.M)){Navigate(Page.Map);return;}
  if(Hit(KeyCode.F3))debug=!debug;
  if(Hit(KeyCode.H))showHud=!showHud;
  if(Hit(KeyCode.F5))SaveGame();
  if(Hit(KeyCode.F9)&&profile.visits[Land.Id]!=null){Begin(Land.Id,0,true);return;}
  if(Hit(KeyCode.N))hour=hour<8||hour>=20?10.4f:hour<16?17.44f:22.3f;
  if(Hit(KeyCode.L)){torch=!torch;sound.Cue(1);}
  if(Hit(KeyCode.F)||Input.GetMouseButtonDown(2))SwitchView();
  if(Hit(KeyCode.Q))p.Shift(-1);
  if(Hit(KeyCode.T))p.Shift(1);
  if(training>=0){
   if(Hit(KeyCode.Return))TutorialNext(false);
   if(Hit(KeyCode.Backspace))TutorialNext(true);
  }
  if(Hit(KeyCode.B)||p.hp<=0&&Hit(KeyCode.Return)){Relocate(false,0);return;}
  if(Hit(KeyCode.R)){Relocate(true,p.gear==0?p.carry:p.gear);return;}
  int gear=-1;
  for(int i=0;i<4;i++)if(Hit((KeyCode)((int)KeyCode.Alpha1+i)))gear=i;
  if(Hit(KeyCode.E)){
   if(p.tent>=0){p.Tea();sound.Cue(2);}
   else gear=p.HasLoose?p.crashGear:p.gear==0?p.carry:0;
  }
  if(gear>=0&&p.Equip(gear)){sound.Cue(1);firstFrame=true;mouseAcc=orbit=lookTimer=0;stable=p.pos;}
  if(Hit(KeyCode.Space)&&p.fallen==0&&p.gear!=3&&p.tent<0&&p.air<.11f)jumpBuffer=.105f;
  for(int i=0;i<4;i++)if(Hit(TrickKeys[i])){trickQueued=i+1;queueTime=.28f;}
 }
 bool quitting,wasPOV;
 int trickQueued;
 float queueTime,mouseAcc;
 void InputStep(float dt){
  float sensitivity=.24f+.146f*profile.sensitivity;
  float mouseX=Input.GetAxisRaw("Mouse X")*sensitivity*1.52f;
  float mouseY=Input.GetAxisRaw("Mouse Y")*sensitivity*1.32f;
  if(p.gear!=0||p.fallen>0){
   mouseAcc=0;
   if(Abs(mouseX)>.01f){orbit=Clamp(orbit+mouseX,-139,139);lookTimer=1.35f;}
   lookTimer=Max(0,lookTimer-dt);
   if(Input.GetMouseButtonDown(1)){orbit=pitch=lookTimer=0;}
   if(lookTimer<=0&&!Input.GetMouseButton(1))orbit=LerpAngle(orbit,0,1-Exp(-dt*5));
  }else if(Input.GetMouseButton(1))orbit+=mouseX;
  else{mouseAcc+=mouseX;orbit=LerpAngle(orbit,0,dt*10);}
  pitch=Clamp(pitch-mouseY,-49,62);
  zoom=Clamp(zoom-Input.mouseScrollDelta.y*.43f,-1.47f,3.8f);
  var a=new Actions{
   steer=(Down(KeyCode.D,KeyCode.RightArrow)?1:0)-(Down(KeyCode.A,KeyCode.LeftArrow)?1:0),
   drive=(Down(KeyCode.W,KeyCode.UpArrow)?1:0)-(Down(KeyCode.S,KeyCode.DownArrow)?1:0),
   brake=Down(KeyCode.LeftControl,KeyCode.RightControl)||p.gear!=0&&Down(KeyCode.S,KeyCode.DownArrow),fast=Down(KeyCode.LeftShift,KeyCode.RightShift)
  };
  accumulator+=Min(dt,.14f);
  const float step=1/120f;
  int ticks=FloorToInt(accumulator/step);
  if(ticks>0){a.mouse=mouseAcc/ticks;mouseAcc=0;}
  for(int i=0;i<ticks;i++){
   a.jump=jumpBuffer>0&&p.Grounded;
   jumpBuffer=Max(0,jumpBuffer-step);
   athlete.AdvanceWreckage(p,step);
   p.Step(a,step);accumulator-=step;
   if(a.jump&&p.air>0){jumpBuffer=0;sound.Cue(5);}
   if(p.Safe)stable=p.pos;
   if(queueTime>0&&p.Trick(trickQueued)){sound.Cue(4);queueTime=0;}
   queueTime-=step;
  }
  hour=Repeat(hour+dt*.01f,24);
  if(Abs(p.pos.x)>11200||p.pos.z< -11200||p.pos.z>Land.Length+11200||float.IsNaN(p.pos.x))Relocate(false,0);
  saveClock+=dt;
  if(saveClock>=15)SaveGame();
 }
 void OnApplicationQuit(){if(!testing&&live)SaveGame();quitting=true;}
 void OnApplicationFocus(bool focus){
  if(testing||!cam)return;
  if(!focus&&page==Page.Play){Navigate(Page.Pause);SaveGame();}
  if(focus)LockMouse();
 }
 void Update(){
  float dt=Min(.1f,Time.unscaledDeltaTime);
  clock+=dt;frameRate=Lerp(frameRate,1/Max(.001f,dt),.035f);
  infoTimer=Max(0,infoTimer-dt);
  if(!testing)Keys();
  if(page==Page.Play&&!testing)InputStep(dt);
  if(!testing&&Cursor.visible)Cursor.visible=false;
  bool active=page==Page.Play;
  float cave=Land.Inside(p.pos),camp=Land.Id==5?0:1-Clamp01((p.pos-Land.Camp).magnitude/53);
  bool fp=live&&(profile.firstPerson||p.tent>=0)&&p.fallen==0;
  if(fp!=wasPOV){firstFrame=true;wasPOV=fp;}
  float animationDt=active||!live?dt:0;
  athlete.Show(p.drink<=0);
  athlete.Prepare(p,animationDt);
  athlete.Pose(p.pos,p.Rotation,p.gear,p.carry,p.speed,p.edge,p.brake,p.stance,p.push,p.flight,p.landing,p.fallen,p.trick,p.TrickPhase,fp,animationDt);
  if(pendingLoose!=null&&live){
   athlete.RestoreLoose(p,pendingLoose.looseCenter,pendingLoose.looseRotation.normalized);
   pendingLoose=null;
  }
  CameraPose(fp,animationDt);
  if(testing&&review)FrameReview();
  float daylight=Sky(cave);
  terrain.Refresh(cam.transform.position);
  forest.Draw(cam.transform.position,profile.detail);
  weather.Frame(p,cam,animationDt,profile.snow*.38f,daylight);
  sound.Prepare(p);
  sound.Mix(dt,p.gear,p.material,p.speed,p.slip,p.push||p.gear==3&&p.brake<.25f&&Input.GetKey(KeyCode.W),p.flight,p.impact,p.landing,cave,camp,p.tent>=0,!active,testing?0:profile.master*.1f,profile.nature*.1f,profile.music*.1f);
  firstFrame=false;
 }
 void CameraPose(bool fp,float dt){
  Vector3 eye;Quaternion aim;
  if(!live){
   bool portrait=Land.Id==0;
   float angle=(portrait?34:p.heading-18)+Sin(clock*.15f)*(portrait?6:3);
   Vector3 f=Quaternion.Euler(0,angle,0)*Vector3.forward;
   eye=p.pos-f*(portrait?1.95f:3.92f)+Vector3.up*(portrait?1.46f:1.36f);
   eye.y=Max(eye.y,Land.Height(eye.x,eye.z)+1.2f);
   var right=Vector3.Cross(Vector3.up,f);
   aim=Quaternion.LookRotation(p.pos+Vector3.up*(portrait?1.29f:1.21f)-eye-right*(portrait?.63f:1.67f));
   cam.fieldOfView=portrait?43:55;
  }else{
   float groundAngle=Asin(Clamp(Vector3.Dot(Quaternion.Euler(0,p.heading+orbit,0)*Vector3.forward,p.normal),-.73f,.78f))*Rad2Deg;
   float target=p.heading+orbit;
   yaw=firstFrame||fp?target:LerpAngle(yaw,target,1-Exp(-dt*13));
   if(firstFrame)tilt=groundAngle;
   else if(p.air==0)tilt=Lerp(tilt,groundAngle,1-Exp(-dt*5));
   float speed=profile.dynamicFov?SmoothStep(0,1,InverseLerp(6,38,p.speed)):0;
   float fov=(fp?76:60)+speed*15;
   cam.fieldOfView=firstFrame?fov:Lerp(cam.fieldOfView,fov,dt*4);
   if(fp){
    aim=Quaternion.Euler(Clamp(pitch+tilt*.83f+(p.gear==0?4:p.gear==3?14:16),-67,83),yaw,-p.edge*(p.gear==0?0:3));
    Vector3 headLift=Vector3.Slerp(Vector3.up,p.Rotation*Vector3.up,p.gear==0?.1f:.54f);
    eye=p.pos+headLift*(athlete.EyeHeight(p.gear)-p.landing*.14f-p.stance*.14f)+p.Direction*(p.gear==3?-.17f:.09f);
    eye.y=Max(eye.y,Land.Bed(eye)+.45f);
   }else{
    float fallView=p.fallen==0?0:SmoothStep(0,1,Min(1,p.fallTime*3.8f))*(1-SmoothStep(0,1,InverseLerp(.74f,1,p.fallen)));
    float angle=Clamp(Lerp(pitch+tilt*.86f+14,Clamp(pitch+tilt*.55f+34,14,68),fallView),-26,76);
    aim=Quaternion.Euler(angle,yaw,0);
    Vector3 pivot=Vector3.Lerp(p.pos+Vector3.up*(p.gear==0?1.31f:1.21f),
       p.pos+p.normal*.43f+Vector3.up*.14f,fallView);
    float dist=Clamp((p.gear==3?5.9f:4.15f)+zoom+speed*2.1f,2.7f,9.5f);
    Vector3 behind=aim*Vector3.back;
    for(float i=.48f;i<=dist;i+=.23f)
     if(p.CameraBlocked(pivot+behind*i)||p.CameraBlocked(pivot+behind*i-Vector3.up*.34f)){
      dist=Max(.55f,i-.25f);break;
     }
    eye=pivot+behind*dist;
    eye.y=Max(Land.Bed(eye)+.33f,eye.y);
   }
  }
  cam.transform.SetPositionAndRotation(eye,aim);
  Vector3 focus=p.pos+Vector3.up*1.14f;
  Shader.SetGlobalVector("_RiderEye",new Vector4(focus.x,focus.y,focus.z,fp?.46f:1f));
 }
 float Sky(float cave){
  float theta=(hour-6)*PI/12,e=Sin(theta);
  float light=SmoothStep(0,1,InverseLerp(-.25f,.31f,e));
  float dusk=1-SmoothStep(0,1,InverseLerp(.01f,.48f,Abs(e)));
  Vector3 ray=new Vector3(.92f*Cos(theta)+.56f,.076f+.70f*Abs(e),-.53f+.19f*Cos(theta)).normalized;
  sun.transform.rotation=Quaternion.LookRotation(-ray);
  sun.color=Color.Lerp(new Color(1,.915f,.784f),new Color(1,.57f,.291f),dusk);
  sun.intensity=.218f+.636f*light;
  Color sky=Color.Lerp(new Color(.151f,.222f,.345f),new Color(.83f,.902f,.991f),light);
  sky=Color.Lerp(sky,new Color(.99f,.578f,.391f),dusk*.82f);
  Shader.SetGlobalVector("_Skyline",new Vector4(sky.r,sky.g,sky.b,.000265f+profile.snow*.000107f));
  Shader.SetGlobalFloat("_Treeline",Land.Id==0?1452:Land.Id==1?1690:Land.Id==2?2550:Land.Id==5?-1200:-600);
  Shader.SetGlobalVector("_Day",new Vector4(light,dusk,profile.snow*.38f,Land.Id==2?1:0));
  Shader.SetGlobalVector("_SunRay",ray);
  Shader.SetGlobalVector("_Tunnel",new Vector4(0,0,0,cave));
  Shader.SetGlobalVector("_Camp",Land.Camp);
  Vector3 origin=p.pos+Vector3.up*1.52f+p.Direction*.33f;
  Shader.SetGlobalVector("_Headlamp",new Vector4(origin.x,origin.y,origin.z,torch||p.gear==3&&p.fallen==0?1:0));
  Shader.SetGlobalVector("_Beam",Quaternion.Euler(tilt+pitch+10,p.heading,0)*Vector3.forward);
  for(int i=0;i<8;i++){
   Vector3 lamp=Land.Camp+(i<3?Scenery.Tents[i]+Vector3.up*1.74f:i<5?Scenery.Stove[i-3]+Vector3.up*.71f:Scenery.Lamp[i-5]+Vector3.up*3);
   float lum=i<3?1.58f:i<5?2.36f+.27f*Sin(clock*18):3.94f*(1-light);
   fires[i]=new Vector4(lamp.x,lamp.y,lamp.z,Land.Id==5?0:lum);
  }
  Shader.SetGlobalVectorArray("_Fires",fires);
  return light;
 }
}
