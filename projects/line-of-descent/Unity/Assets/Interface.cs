using UnityEngine;
using static UnityEngine.Mathf;

public partial class Freeride {
 Font font,bold;
 GUIStyle face;
 Texture2D shade,disc,dial;
 float width,height,scale;
 Vector2 mouse,lastMouse;
 readonly string[] HomeRows={"Начать игру","Быстрый спуск","Выбрать гору","Режим","Настройки","Управление","Выход"};
 readonly string[] PauseRows={"Продолжить","Сохранить","На вершину","В лагерь","Настройки","Управление","Пройти обучение","Главное меню","Сохранить и выйти"};
 readonly string[] PlateauStarts={"Пешком с вершины","Лыжи с вершины","Сноуборд с вершины","Снегоход с вершины","Назад"};
 readonly string[] SettingsRows={"Режим игры","Графика","Во весь экран","Общая громкость","Звуки природы","Музыка","Снегопад","Расширение обзора на скорости","Чувствительность мыши","Готово"};
 readonly string[] StartRows={"Пешком из лагеря","Лыжи с вершины","Сноуборд с вершины","Снегоход в лагере","Назад"};
 readonly string[] Lessons={
  "W и S — шаг вперёд и назад. Пешком поворачивайтесь мышью.\nНа месте нажатие A или D разворачивает до 90°. Shift — бег.",
  "Полностью остановитесь, затем нажмите 1, 2, 3 или 4.\n1 — пешком, 2 — лыжи, 3 — сноуборд, 4 — снегоход.",
  "R — на вершину. B — в лагерь, на Снежном плато — на выкат.\nВ движении рулите A и D. Сменить вид можно по F или нажатием колеса.",
  "На лыжах W включает толчки палками. На доске W снимает тормоз.\nСкорость на доске даёт склон. Для остановки держите S или Ctrl.",
  "Нажмите пробел, в воздухе — Z, X, C или V. Для сальто нужна высота.\nУ лыж и доски разные трюки. На Снежном плато падения отключены.",
  "Удерживайте W для разгона. Коробка передач автоматическая.\nQ — передача ниже, T — выше. Ручной режим действует несколько секунд.",
  "После падения найдите снаряжение на карте M. Подойдите и нажмите E.\nПри износе от 90% нужен ремонт. Нажмите B или смените снаряжение.",
  "В палатках можно выпить чай по клавише E. На плато лагеря нет.\nВо время езды мышь управляет обзором. На карте колесо меняет масштаб.",
  "Игра сохраняется автоматически. F5 — сохранить сейчас, F9 — загрузить.\nN меняет время суток, L включает фонарь. Esc — пауза, F1 — управление."
 };
 readonly string[] Topics={"Первые шаги","Выбор снаряжения","Свободный спуск","Лыжи и сноуборд","Трюки","Снегоход","После падения","Отдых и обзор","Сохранение поездки"};
 static readonly Color Ink=Hex(0x06161f),Cream=Hex(0xf6faf8),Mist=Hex(0xbcd0d6),Fire=Hex(0xff673a),Mint=Hex(0x7cead7),Honey=Hex(0xffc472);
 static readonly Color Panel=Hex(0x071c28,.91f),LineTint=Hex(0x98c0cd,.28f);
 static Color Hex(int rgb,float alpha=1){Color c=Geometry.Tint(rgb);c.a=alpha;return c;}
 int CountRows(){
  switch(page){
   case Page.Home:return HomeRows.Length;
   case Page.Pause:return PauseRows.Length;
   case Page.Settings:return SettingsRows.Length;
   case Page.Mountains:return Land.Names.Length+1;
   case Page.Start:return StartRows.Length+(profile.visits[chosen]==null?0:1);
   case Page.Help:return 2;
   default:return 1;
  }
 }
 const int GaugePixels=288;
 int lastGauge=-1;
 readonly Color32[] gaugeImage=new Color32[GaugePixels*GaugePixels];
 readonly int[] ringPoint=new int[GaugePixels*GaugePixels];
 readonly float[] ringAngle=new float[GaugePixels*GaugePixels];
 readonly float[] ringAlpha=new float[GaugePixels*GaugePixels];
 int ringCount;
 void InitUI(){
  face=new GUIStyle(GUI.skin.label);
  face.padding=new RectOffset();face.margin=new RectOffset();face.wordWrap=false;
  face.clipping=TextClipping.Overflow;
  shade=new Texture2D(256,1,TextureFormat.RGBA32,false);
  shade.wrapMode=TextureWrapMode.Clamp;
  for(int i=0;i<256;i++)shade.SetPixel(i,0,Hex(0x03141e,.98f*(1-SmoothStep(0,1,i/255f))));
  shade.Apply(false,true);
  disc=new Texture2D(128,128,TextureFormat.RGBA32,true);
  for(int j=0;j<128;j++)for(int i=0;i<128;i++){
   float dx=i-63.5f,dy=j-63.5f;
   disc.SetPixel(i,j,new Color(1,1,1,Clamp01(63.5f-Sqrt(dx*dx+dy*dy))));
  }
  disc.Apply(true,true);
  dial=new Texture2D(GaugePixels,GaugePixels,TextureFormat.RGBA32,false);
  // Precompute the anti-aliased tick mask once. The live speed changes only
  // a narrow arc of pixels and does not issue one draw call per tick.
  float halfGauge=GaugePixels*.5f;
  for(int j=0;j<GaugePixels;j++)for(int i=0;i<GaugePixels;i++){
   float dx=i+.5f-halfGauge,dy=j+.5f-halfGauge,r=Sqrt(dx*dx+dy*dy);
   int pixel=j*GaugePixels+i;
   float a=Atan2(dx,dy)*Rad2Deg;
   float t=(a+132)/264;
   float major=Abs(Repeat(t*8+.5f,1)-.5f);
   float minor=Abs(Repeat(t*40+.5f,1)-.5f);
   float alpha=Clamp01(143-r);
   Color c=Color.Lerp(Hex(0x142e3a,.91f),Hex(0x03131e,.948f),r/141);
   if(r>139)c=Color.Lerp(c,Hex(0x819ca4,.65f),Clamp01(1-Abs(r-141)*.73f));
   if(Abs(a)<=132.5f){
    float dash=Max(Clamp01(1.7f-major*65)*Clamp01(r-100),Clamp01(1.3f-minor*13)*Clamp01(r-109));
    c=Color.Lerp(c,Mist,dash*Clamp01(117-r)*.91f);
    if(r>=120&&r<131){
     ringPoint[ringCount]=pixel;ringAngle[ringCount]=t;
     ringAlpha[ringCount++]=Clamp01(5.2f-Abs(r-125.5f));
    }
   }
   c.a*=alpha;gaugeImage[pixel]=c;
  }
 }
 void DialProgress(int speed){
  speed=Clamp(speed,0,160);
  if(lastGauge==speed)return;
  lastGauge=speed;
  float fraction=speed/160f;
  for(int i=0;i<ringCount;i++){
   var active=ringAngle[i]<=fraction;
   Color c=active?(ringAngle[i]>.794f?Honey:Mint):ringAngle[i]>.794f?Hex(0x974f41):Hex(0x47616d);
   gaugeImage[ringPoint[i]]=Color.Lerp(Ink,c,ringAlpha[i]);
  }
  dial.SetPixels32(gaugeImage);dial.Apply(false,false);
 }
 void Img(Rect area,Texture tex,Color col){
  GUI.color=col;GUI.DrawTexture(area,tex);GUI.color=Color.white;
 }
 void Box(float x,float y,float w,float h,Color c){Img(new Rect(x,y,w,h),Texture2D.whiteTexture,c);}
 void Plate(float x,float y,float w,float h,float radius,Color color){
  GUI.DrawTexture(new Rect(x,y,w,h),Texture2D.whiteTexture,ScaleMode.StretchToFill,true,0,color,0,radius);
 }
 void Dot(float x,float y,float r,Color color){Img(new Rect(x-r,y-r,r*2,r*2),disc,color);}
 void Text(string content,float x,float y,int size,Color color,int weight=0,int align=0){
  face.font=weight==2?bold:font;face.fontStyle=weight==0?FontStyle.Normal:FontStyle.Bold;
  face.fontSize=RoundToInt(size*scale);
  face.alignment=align==1?TextAnchor.MiddleCenter:align==2?TextAnchor.MiddleRight:TextAnchor.MiddleLeft;
  face.normal.textColor=color;GUI.color=Color.white;
  // Rasterise at the display resolution to keep small text sharp at 125–200%.
  var old=GUI.matrix;GUI.matrix=Matrix4x4.identity;
  GUI.Label(new Rect(Round((x-550*align)*scale),Round((y-55)*scale),Round(1100*scale),Round(110*scale)),content,face);
  GUI.matrix=old;
 }
 void Line(Vector2 a,Vector2 b,float thickness,Color c){
  var old=GUI.matrix;var v=b-a;
  GUI.matrix=old*Matrix4x4.TRS(new Vector3(a.x,a.y,0),Quaternion.Euler(0,0,Atan2(v.y,v.x)*Rad2Deg),Vector3.one)*Matrix4x4.Translate(new Vector3(-a.x,-a.y,0));
  Box(a.x,a.y-thickness*.5f,v.magnitude,thickness,c);GUI.matrix=old;
 }
 void Ridge(float x,float y,float s,Color c){
  var o=new Vector2(x,y);
  var a=o+new Vector2(6,-10)*s;
  var b=o+new Vector2(13,0)*s;
  var d=o+new Vector2(16,-15)*s;
  Line(o,a,2*s,c);Line(a,b,2*s,c);Line(o+new Vector2(9,-5)*s,d,2*s,c);Line(d,o+new Vector2(25,0)*s,2*s,c);
 }
 string Alt(int i)=>i==4?"8 848,86 м":Land.Peaks[i].ToString("N0").Replace(","," ")+" м";
 string Hour()=>((int)hour%24).ToString("00")+":"+((int)(hour*60)%60).ToString("00");
 string Mode=>profile.immortal?"Бессмертие":"Обычный";
 void Row(int index,float x,float y,float w,float h,string title,string value=""){
  var area=new Rect(x,y,w,h);
  if(area.Contains(mouse)&&!testing&&(mouse!=lastMouse||Event.current.type==EventType.MouseDown)){
   selection=index;
   if(page==Page.Mountains&&index<Land.Names.Length)ChooseMountain(index);
   if(Event.current.type==EventType.MouseDown&&Event.current.button==0){
    Event.current.Use();
    if(page==Page.Settings&&index<SettingsRows.Length-1&&mouse.x<x+w-70)Adjust(-1);else Action();
    GUIUtility.ExitGUI();
   }
  }
  if(Event.current.type!=EventType.Repaint)return;
  bool active=selection==index;
  Plate(x,y,w,h,7,active?Hex(0xfa6334):Hex(0x122d39,.91f));
  if(active)Plate(x+6,y+h*.27f,3,h*.46f,1.5f,Cream);
  Text(title,x+20,y+h*.49f,18,Cream,active?1:0);
  if(!string.IsNullOrEmpty(value))Text(value,x+w-18,y+h*.49f,16,active?Cream:Mist,1,2);
  else if(active){
   Vector2 peak=new Vector2(x+w-21,y+h*.5f);
   Line(peak+new Vector2(-6,-6),peak,2,Cream);Line(peak,peak+new Vector2(-6,6),2,Cream);
  }
 }
 void Menu(){
  float x=width*.067f,y=(height-720)/2;
  Img(new Rect(0,0,width*.75f,height),shade,Color.white);
  if(page==Page.Home||page==Page.Pause||page==Page.Mountains||page==Page.Start){
   Ridge(x+1,y+55,1.12f,Fire);
   Text(page==Page.Pause?"ЛИНИЯ СПУСКА":"ФРИРАЙД",x+44,y+47,15,Cream,1);
   if(page==Page.Home){
    Text("ЛИНИЯ",x-3,y+113,70,Cream,2);
    Text("СПУСКА",x-3,y+182,70,Cream,2);
    for(int i=0;i<HomeRows.Length;i++){
     bool continued=i==0&&profile.last>=0;
     Row(i,x,y+250+i*55,368,47,continued?"Продолжить":HomeRows[i],continued?Land.Names[profile.last]:i==3?"‹   "+Mode+"   ›":"");
    }
   }else if(page==Page.Pause){
    Text("Пауза",x,y+108,49,Cream,2);
    Text(Land.Names[Land.Id]+"   /   "+RoundToInt(p.pos.y)+" м   /   "+Hour(),x,y+157,17,Mist);
    for(int i=0;i<PauseRows.Length;i++)Row(i,x,y+199+49*i,335,42,i==3&&Land.Id==5?"На выкат":PauseRows[i]);
   }else if(page==Page.Mountains){
    Text("Выбор горы",x,y+118,46,Cream,2);
    int regions=Land.Names.Length;
    for(int i=0;i<regions;i++){
     Row(i,x,y+183+i*61,390,52,Land.Names[i],Alt(i));
     if(profile.visits[i]!=null)Dot(x+10,y+190+i*61,3,Mint);
    }
    Row(regions,x,y+196+regions*61,390,46,"Назад");
   }else{
    Text(Land.Names[chosen],x,y+132,chosen==5?40:52,Cream,2);
    Text(Land.Areas[chosen]+"   /   "+Alt(chosen),x,y+190,19,Cream,1);
    if(chosen==5)Text("Тренировка без падений и урона",x,y+222,16,Mint,1);
    int offset=profile.visits[chosen]==null?0:1;
    if(offset==1)Row(0,x,y+256,376,47,"Продолжить",RoundToInt(profile.visits[chosen].pos.y)+" м");
    var starts=chosen==5?PlateauStarts:StartRows;
    for(int i=0;i<starts.Length;i++)Row(i+offset,x,y+256+56*(i+offset),376,47,starts[i]);
    if(offset==1)Text("Новый старт заменит поездку на этой горе.",x,y+610,15,Mist);
   }
   Text("↑ ↓   Выбор       Enter   Подтвердить",x,height-y-46,15,Mist,1);
   Plate(width-x-307,height-y-80,307,51,9,Hex(0x071920,.85f));
   Ridge(width-x-285,height-y-48,.89f,Mint);
   Text(Land.Names[Land.Id]+"    /    "+Alt(Land.Id),width-x-19,height-y-56,17,Cream,1,2);
   return;
  }
  Box(0,0,width,height,Hex(0x051520,.61f));
  bool settings=page==Page.Settings;
  float span=settings?568:948;
  x=(width-span)*.5f;
  Plate(x-38,y+27,span+76,666,15,Hex(0x071921,.976f));
  if(settings){
   Text("Настройки",x,y+77,35,Cream,2);
   string[] values={Mode,profile.detail?"Высокая":"Базовая",profile.fullscreen?"Да":"Нет",profile.master*10+" %",profile.nature*10+" %",profile.music*10+" %",
   profile.snow==0?"Ясно":profile.snow==1?"Лёгкий":"Сильный",profile.dynamicFov?"Да":"Нет",profile.sensitivity.ToString()};
   for(int i=0;i<values.Length;i++)Row(i,x,y+119+49*i,span,43,SettingsRows[i],"‹   "+values[i]+"   ›");
   Row(SettingsRows.Length-1,x,y+574,span,47,"Готово");
   Text("← →   Изменить      F11   Во весь экран      Esc   Назад",x,y+656,15,Mist);
  }else if(page==Page.Help){
   Text("Управление",x,y+76,36,Cream,2);
   string[] left={"W / S","A / D","Мышь","F / СКМ","Колесо","Shift","Ctrl","Пробел","1 / 2","3 / 4","E","Q / T","R / B"};
   string[] right={"Вперёд / шаг назад или торможение","Поворот, пешком на месте — до 90°","Пешком — курс, при езде — только обзор","Первое или третье лицо","Дистанция камеры или масштаб карты","Бег / низкая стойка / усиленный газ","Затормозить до остановки","Прыжок пешком, на лыжах или доске","Пешком / лыжи","Сноуборд / снегоход","Снять, надеть, подобрать / чай в палатке","Передача ниже / выше, затем автомат","Вершина / ремонт в лагере или на выкате"};
   string[] more={"Z","X","C","V","M","ЛКМ","Home","N / L","H / F3","F5 / F9","F11","Esc","F1"};
   string[] desc={"Орёл  /  Инди-грэб","Даффи  /  Метод","Вертолёт 360°  /  Сальто вперёд","Сальто назад  /  Корк 360°","Открыть или закрыть карту","Перетащить карту","Сбросить вид карты","Время суток / налобный фонарь","Интерфейс / телеметрия","Сохранить / загрузить","Во весь экран","Пауза или назад","Справка"};
   Text("ДВИЖЕНИЕ",x,y+127,14,Mint,1);
   Text("ТРЮКИ     /     ЛЫЖИ И ДОСКА",x+494,y+127,14,Mint,1);
   Box(x+466,y+123,1,385,LineTint);
   for(int i=0;i<left.Length;i++){
    float row=y+158+i*28;
    Text(left[i],x,row,16,Cream,1);Text(right[i],x+94,row,16,Mist);
    Text(more[i],x+494,row,16,Cream,1);Text(desc[i],x+582,row,16,Mist);
   }
   Box(x,y+514,span,1,LineTint);
   Text("Рулите только в движении. На лыжах W включает толчки палками, на доске — снимает тормоз.",x,y+534,15,Mist);
   Text("После падения найдите значок на карте. Рядом нажмите E или цифру снаряжения. Вдали можно выбрать другое.",x,y+556,15,Mint);
   Text("С 90% износа снаряжению нужен ремонт. Нажмите B для возврата в лагерь или на выкат Снежного плато.",x,y+578,15,Mist);
   Text("Снаряжение меняется после остановки. Во время игры поездка сохраняется автоматически.",x,y+600,15,Mist);
   Row(0,x,y+620,214,44,"Назад");Row(1,x+span-214,y+620,214,44,"Об игре");
  }else{
   Text("Линия спуска   /   2.3",x,y+103,38,Cream,2);
   Text("РЕЛЬЕФ",x,y+169,16,Mint,1);
   Text("Высоты Copernicus GLO-30, игровые ущелья, пещеры, ледники и лагеря.",x,y+206,18,Cream);
   Text("produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and",x,y+251,16,Mist);
   Text("Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.",x,y+278,16,Mist);
   Text("Лицензиар и участники программы Copernicus не несут ответственности за эти данные и их использование.",x,y+305,15,Mist);
   Text("ЗВУК",x,y+382,16,Mint,1);
   Text("Голос — HaelDB. Шаги по сухому снегу — Iwan «qubodup» Gabovitch. OpenGameArt, CC0.",x,y+420,17,Cream);
   Text("Для игры создана инструментальная композиция и синтезированы звуки движения и ветра.",x,y+455,17,Mist);
   Row(0,x,y+603,189,47,"Назад");
  }
 }
 void GaugeBar(float x,float y,float w,float ratio,Color color){
  Plate(x,y,w,4,2,Hex(0x56717c,.58f));
  if(ratio>0)Plate(x,y,Max(2,w*Clamp01(ratio)),4,2,color);
 }
 void Telemetry(){
  const float x=26,y=26,w=272;
  bool worn=!p.immortal&&p.gear!=0&&p.gearDamage>.0049f;
  float h=(p.immortal?77:126)+(worn?31:0);
  Plate(x,y+3,w,h,12,Hex(0x041420,.2f));
  Plate(x,y,w,h,12,Panel);
  Ridge(x+16,y+33,.78f,Mint);
  Text(Land.Names[Land.Id],x+46,y+24,Land.Id==5?17:20,Cream,1);
  Text(Hour(),x+w-16,y+25,15,Mist,1,2);
  Text(RoundToInt(p.pos.y).ToString("N0").Replace(","," ")+" м",x+16,y+54,17,Cream,1);
  if(torch){
   var pt=new Vector2(x+120,y+54);
   Box(pt.x-8,pt.y-2,7,4,Honey);Box(pt.x-1,pt.y-4,2,8,Honey);
   for(int i=-1;i<=1;i++)Line(pt+new Vector2(4,2*i),pt+new Vector2(9,4*i),1.5f,Honey);
  }
  Text(p.fallen>0?"Падение":Gear[p.gear],x+w-16,y+54,16,Mist,1,2);
  if(!p.immortal){
   Box(x+16,y+73,w-32,1,LineTint);
   Color hp=p.hp<26?Hex(0xff8664):Mint;
   Color warmth=p.warmth<23?Hex(0xbde9ff):Honey;
   Text("Здоровье",x+16,y+91,14,Mist);
   Text(RoundToInt(p.hp).ToString(),x+128,y+91,14,hp,1,2);
   Text("Тепло",x+144,y+91,14,Mist);
   Text(RoundToInt(p.warmth)+"%",x+w-16,y+91,14,warmth,1,2);
   GaugeBar(x+16,y+105,112,p.hp*.01f,hp);
   GaugeBar(x+144,y+105,112,p.warmth*.01f,warmth);
  }
  if(worn){
   float bottom=y+h-24;
   Text("Износ",x+16,bottom,14,Mist);
   Color wear=p.gearDamage>.67f?Fire:Honey;
   GaugeBar(x+77,bottom-1,130,p.gearDamage,wear);
   Text(RoundToInt(p.gearDamage*100)+"%",x+w-16,bottom,14,wear,1,2);
  }
  if(debug){
   var top=y+h+7;
   Plate(x,top,w,69,10,Panel);
   Text(RoundToInt(frameRate)+" кадр/с   •   Уклон "+RoundToInt(Acos(Clamp01(p.normal.y))*Rad2Deg)+"°",x+16,top+21,15,Cream);
   Text(RoundToInt(p.distance)+" м   •   Макс. "+RoundToInt(p.topSpeed*3.6f)+" км/ч",x+16,top+47,15,Mist);
  }
 }
 void Speedometer(){
  if(p.gear==0||p.fallen>0||p.unloaded)return;
  bool motor=p.gear==3;
  float x=108,y=height-(motor?164:107);
  int kph=RoundToInt(Max(0,p.speed*3.6f));
  DialProgress(kph);
  Img(new Rect(x-81,y-81,162,162),dial,Color.white);
  float marker=Lerp(-132,132,kph/160f)*Deg2Rad;
  Vector2 dir=new Vector2(Sin(marker),-Cos(marker));
  Vector2 origin=new Vector2(x,y);
  Line(origin+dir*56,origin+dir*74,4,Ink);
  Line(origin+dir*56,origin+dir*75,2.5f,Cream);
  Dot(x+dir.x*70.5f,y+dir.y*70.5f,4.4f,Fire);
  Text(kph.ToString(),x,y-9,kph>=100?39:45,Cream,2,1);
  Text("км/ч",x,y+21,15,Mist,1,1);
  if(motor){
   Plate(x-47,y+38,94,25,6,p.manualGear?Honey:Mint);
   Text((p.manualGear?"РУЧН.   ":"АВТО   ")+p.transmission,x,y+50,14,Ink,1,1);
   Plate(x-81,y+86,162,52,10,Panel);
   Color tint=p.rpm>.87f?Fire:Mint;
   Text("Обороты",x-66,y+103,14,Cream,1);
   Text(RoundToInt(Clamp01(p.rpm)*100)+"%",x+66,y+103,15,tint,1,2);
   for(int i=0;i<15;i++)Box(x-66+i*9,y+119,7,7,p.rpm*15>i?(i<12?tint:Fire):Hex(0x425968));
  }else{
   Box(x-9,y+44,18,3,Mint);
  }
 }
 void Hud(){
  float w=width,h=height;
  if(!p.immortal&&p.impact>0)Box(0,0,w,h,Hex(0xf24b22,p.impact*.14f));
  if(!p.immortal&&p.hp<=0){
   Box(0,0,w,h,Hex(0x051520,.67f));
   Text("Спасатели рядом",w/2,h/2-26,37,Cream,2,1);Text(Land.Id==5?"Enter    Вернуться на выкат":"Enter    Вернуться в лагерь",w/2,h/2+32,20,Mint,1,1);return;
  }
  if(!showHud)return;
  map.Draw(p,false,w,h,font);
  Telemetry();Speedometer();
  if(p.drink==0&&p.fallen==0){
   Vector2 mid=new Vector2(w/2,(profile.firstPerson||p.tent>=0?.5f:.387f)*h);
   Dot(mid.x,mid.y,3.8f,Hex(0x031728,.73f));Dot(mid.x,mid.y,2.1f,Cream);
   for(int i=0;i<4;i++){
    Vector2 dir=new Vector2(Sin(i*PI/2),Cos(i*PI/2));
    Line(mid+dir*6,mid+dir*12,3,Hex(0x021528,.68f));
    Line(mid+dir*6,mid+dir*12,1.35f,Cream);
   }
  }
  if(training>=0&&training<Lessons.Length){
   float px=w/2-330,py=h-189;
   Plate(px,py,660,162,14,Hex(0x051b25,.969f));
   float segment=620f/Lessons.Length;
   for(int i=0;i<Lessons.Length;i++)Plate(px+23+i*segment,py+14,segment-6,3,1.5f,i<=training?Mint:LineTint);
   Text(Topics[training],px+24,py+41,20,Cream,1);
   Text((training+1).ToString("00")+"  /  "+Lessons.Length.ToString("00"),px+636,py+41,15,Mist,1,2);
   Text(Lessons[training],px+24,py+85,16,Cream);
   Text(training==Lessons.Length-1?"Enter   Завершить":"Enter   Дальше",px+24,py+135,15,Mint,1);
   Text("Backspace   Пропустить",px+636,py+135,15,Mist,0,2);
  }
 }
 void OnGUI(){
  if(!cam||font==null)return;
  if(face==null)InitUI();
  scale=Min(Screen.width/1110f,Screen.height/720f);
  width=Screen.width/scale;height=Screen.height/scale;
  GUI.matrix=Matrix4x4.Scale(new Vector3(scale,scale,1));
  mouse=Event.current.mousePosition;
  if(page==Page.Play){
   if(Event.current.type==EventType.Repaint)Hud();
  }else if(page==Page.Map)map.Draw(p,true,width,height,font);
  else{
   Menu();
   if(!testing){Dot(mouse.x,mouse.y,6,Ink);Dot(mouse.x,mouse.y,4.4f,Cream);}
  }
  if(infoTimer>0&&Event.current.type==EventType.Repaint){
   Plate(width/2-177,39,354,39,9,Panel);
   Text(info,width/2,58,17,Cream,1,1);
  }
  lastMouse=mouse;
  GUI.matrix=Matrix4x4.identity;GUI.color=Color.white;
 }
}
