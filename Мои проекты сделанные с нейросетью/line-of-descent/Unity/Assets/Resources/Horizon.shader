Shader "DescentLine/Horizon" {
 SubShader {
 Tags { "Queue"="Background" "RenderType"="Background" "PreviewType"="Skybox" }
 Cull Off ZWrite Off
 Pass {
 CGPROGRAM
 #pragma target 3.5
 #pragma vertex vert
 #pragma fragment frag
 #include "UnityCG.cginc"
 float4 _Skyline, _Day, _SunRay;
 struct SkyV {float4 pos:SV_POSITION;float3 dir:TEXCOORD0;};
 SkyV vert(float4 vertex:POSITION){
  SkyV o;o.pos=UnityObjectToClipPos(vertex);o.dir=vertex.xyz;return o;
 }
 float hash(float2 p) {
  float3 q=frac(p.xyx*float3(.1031,.1030,.0973));
  q+=dot(q,q.yzx+33.33);
  return frac((q.x+q.y)*q.z);
 }
 float noise(float2 p){
  float2 i=floor(p),u=frac(p);u=u*u*(3-2*u);
  return lerp(lerp(hash(i),hash(i+float2(1,0)),u.x),lerp(hash(i+float2(0,1)),hash(i+1),u.x),u.y);
 }
 float vapor(float2 p){
  float2 v=p;
  float total=0,s=.512;
  [unroll]for(int k=0;k<6;k++){
   total+=noise(v)*s;
   v=float2(v.x*1.67-v.y*1.22,v.x*1.22+v.y*1.67)+float2(6.6,14.4);
   s*=.497;
  }
  return total;
 }
 float4 frag(SkyV i):SV_Target{
  float3 dir=normalize(i.dir);
  float h=max(0,dir.y);
  float3 zenith=lerp(float3(.016,.032,.099),float3(.044,.276,.557),_Day.x);
  float3 sky=lerp(_Skyline.rgb,zenith,pow(saturate(h*1.52),.55));
  float2 uv=dir.xz/(h+.026);
  float2 st=uv*90;
  sky+=saturate((hash(floor(st))-.995)*320)*saturate(1-length(frac(st)-.5)*3)*smoothstep(.07,.4,h)*(1-_Day.x);
  // Finite atmospheric shell: distant cloud banks flatten gently, avoiding
  // the singular projection of an infinite plane near the horizon.
  float2 p=dir.xz*1.84/(sqrt(h*h+.14)+h)+float2(.0048*_Time.y,13);
  float lower=vapor(p*1.75);
  float upper=vapor(p*1.60+float2(.13,.41)-_SunRay.xz*.079);
  float density=smoothstep(.525-.156*_Day.z,.736,lower*.72+upper*.28)*smoothstep(-.012,.094,h);
  float3 silver=lerp(float3(.135,.18,.28),float3(1,.986,.96),_Day.x);
  float occlusion=.81+.18*smoothstep(-.13,.14,lower-upper);
  silver*=occlusion*lerp(float3(1,1,1),float3(1,.671,.56),_Day.y);
  float wisp=vapor(p*float2(1.33,5.51)+2.58);
  sky=lerp(sky,silver,smoothstep(.49,.81,wisp)*.47*smoothstep(0,.29,h));
  sky=lerp(sky,silver,density*.93);
  float s=saturate(dot(dir,_SunRay.xyz));
  float3 flare=lerp(float3(.58,.76,1),float3(1,.77,.44),_Day.x);
  return float4(sky+flare*(.18*pow(s,12)+.32*pow(s,110)+.39*pow(s,725)+smoothstep(.99991,.99997,s)),1);
 }
 ENDCG
 }
 }
}
