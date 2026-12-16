Shader "DescentLine/Alpine"
{
 SubShader
 {
  Tags { "RenderType"="Opaque" "Queue"="Geometry" }
  Cull Off
  Pass
  {
   Tags {"LightMode"="ForwardBase"}
   CGPROGRAM
   #pragma target 3.5
   #pragma multi_compile_instancing
   #pragma vertex vert
   #pragma fragment frag
   #pragma multi_compile_fwdbase nolightmap nodirlightmap nodynlightmap novertexlight
   #include "UnityCG.cginc"
   #include "AutoLight.cginc"
   #include "Lighting.cginc"
   struct InputVertex { float4 vertex : POSITION; float3 normal:NORMAL; float4 color:COLOR; float2 uv:TEXCOORD0; UNITY_VERTEX_INPUT_INSTANCE_ID };
   struct Inter { float4 pos:SV_POSITION; float3 p:TEXCOORD0; float3 normal:TEXCOORD1; float4 col:COLOR; float2 mat:TEXCOORD2; SHADOW_COORDS(3) };
   float4 _Skyline, _Day, _Headlamp, _Beam, _Camp, _Tunnel, _Fires[8], _RiderEye;
   float _Treeline, _FineDetail;
   sampler2D _FirNeedles, _IcePowder, _PowderSlope, _PowderAO, _Shale, _ShaleSlope, _ShaleAO;
   Inter vert(InputVertex v){
    UNITY_SETUP_INSTANCE_ID(v);
    Inter o;
    o.pos=UnityObjectToClipPos(v.vertex);
    o.p=mul(unity_ObjectToWorld,v.vertex).xyz;
    if(v.uv.y<-.305&&v.uv.y>-.5){
     float flex=saturate((-v.uv.y-.31)*6.25);
     float phase=dot(o.p.xz,float2(.614,.337))+_Time.y*2.85;
     o.p.xz+=flex*float2(.036,.015)*(sin(phase)+sin(phase*.47+o.p.y*.76)*.48);
     o.pos=mul(UNITY_MATRIX_VP,float4(o.p,1));
    }
    o.normal=UnityObjectToWorldNormal(v.normal);
    o.col=v.color;
    o.mat=v.uv;
    TRANSFER_SHADOW(o)
    return o;
   }
   float hash(float2 p){
    float3 t=frac(p.xyx*float3(.1031,.1030,.0973));
    t+=dot(t,t.yzx+33.33);
    return frac((t.x+t.y)*t.z);
   }
   float noise(float2 p){
    float2 i=floor(p),a=frac(p);a=a*a*(3-2*a);
    return lerp(lerp(hash(i),hash(i+float2(1,0)),a.x),lerp(hash(i+float2(0,1)),hash(i+1),a.x),a.y);
   }
   float ridge(float2 p){return 1-abs(2*noise(p)-1);}
   // Blend planar projections in world space with the same orientation as
   // the imported normal maps. The maps repeat in metres across adjacent crags.
   float3 Slate(float3 pos,inout float3 normal,float n,float layer,float d){
    float3 weight=pow(abs(normal),5);
    weight/=max(.0001,dot(weight,float3(1,1,1)));
    float3 t=pos*.493;
    t.y+=pos.x*.113-pos.z*.065;
    float3 diffuse=tex2D(_Shale,t.zy).rgb*weight.x+tex2D(_Shale,t.xz).rgb*weight.y+tex2D(_Shale,t.xy).rgb*weight.z;
    float3 grey=dot(diffuse,float3(.26,.65,.09)).xxx;
    diffuse=lerp(grey*float3(.88,.96,1.015),diffuse,.27+.33*_Day.w);
    float cavity=tex2D(_ShaleAO,t.zy).r*weight.x+tex2D(_ShaleAO,t.xz).r*weight.y+tex2D(_ShaleAO,t.xy).r*weight.z;
    float2 nx=tex2D(_ShaleSlope,t.zy).rg-.467;
    float2 ny=tex2D(_ShaleSlope,t.xz).rg-.467;
    float2 nz=tex2D(_ShaleSlope,t.xy).rg-.467;
    float3 bumps=float3(0,nx.yx)*weight.x+float3(ny.x,0,ny.y)*weight.y+float3(nz,0)*weight.z;
    normal=normalize(normal+bumps*lerp(2.06,1.4,smoothstep(14,150,d)));
    float veins=.885+.18*layer+.14*n;
    float2 seam=t.xy*float2(1.7,5.6)+t.z*.64;
    float fracture=ridge(seam+.34*noise(seam*3.1)+.14*noise(seam*7.7));
    veins*=1-.123*smoothstep(.68,.995,fracture)*smoothstep(.26,.65,layer);
    diffuse*=veins*saturate(.17+1.02*cavity);
    return diffuse*lerp(float3(.94,.97,.99),float3(.95,.74,.62),_Day.w);
   }
   float4 frag(Inter i):SV_Target{
    float3 p=i.p;
    float3 V=(_WorldSpaceCameraPos-p);
    float d=max(.00001,length(V));
    V/=d;
    float3 N=normalize(i.normal);
    if(dot(V,N)<0&&i.mat.y>-.5)N=-N;
    float3 L=normalize(_WorldSpaceLightPos0.xyz);
    float3 albedo=i.col.rgb;
    float glow=i.mat.y;
    float ice=i.mat.x;
    float day=_Day.x;
    float sh=SHADOW_ATTENUATION(i);
    float2 q=p.xz+float2(.287,.575)*p.y;
    float sheen=0;
    if(glow<-.5){
     bool solid=glow< -1.5;
     float2 stratum=float2(.7*p.x+.32*p.z,1.9*p.y+.18*p.x-.21*p.z);
     float n=noise(q*.058), a=ridge(stratum*.16+noise(q*.066));
     float b=noise(q*.0099);
     float rough=noise(q*1.83);
     float exposure=N.y+.17*(n-.5)+.18*(a-.5)+.15*(b-.5);
     float rock=solid?1:max(i.col.a,1-smoothstep(.59,.845,exposure));
     if(!solid){
      float crust=rough-.5+.47*(noise(q*5.2)-.5);
      rock=smoothstep(.013,1.05,rock+.32*crust+.11*(n-.5));
      if(_Treeline< -900)rock*=smoothstep(390,720,abs(p.x));
     }
     float3 stoneNormal=N;
     float3 stone=float3(.30,.32,.36)*(.44+.57*a+.20*b);
     [branch] if(rock>.005 && d<1050){
      float3 face=Slate(p,stoneNormal,n,a,d);
      if(!solid)face*=float3(1.03,1.08,1.13);
      stone=lerp(face,stone,smoothstep(220,1040,d));
     }
     if(solid){
      float glacier=step(glow,-2.5);
      float band=noise(stratum*float2(.36,.97)+b*.58);
      float3 blue=lerp(float3(.19,.42,.55),float3(.684,.886,.931),saturate(.23+.52*band+.31*rough));
      stone=lerp(stone,blue*(.81+.32*a),glacier)*(.842+.21*i.mat.x)*lerp(.54,1,i.col.a);
      rock=1-smoothstep(.30,.59,exposure+(rough-.5)*.49+(stoneNormal.y-N.y)*.65+(band-.5)*.22-i.mat.x*.16);
      ice=glacier*.55*rock;
      albedo=float3(.958,.976,.986);
      N=normalize(lerp(N,float3(0,1,0),.32*(1-rock)));
     }
     float2 wind=float2(q.x*.63+q.y*.36,q.y*2.7-q.x*.92);
     float ripple=noise(wind*.69+.29*rough);
     float lip=ridge(wind*.13+n*.46+.17*ripple);
     float drift=smoothstep(.52,.98,lip)*smoothstep(.24,.76,n);
     float grain=0;
     float glaze=smoothstep(.35,.76,noise(wind*.047+float2(1.34,2.1)*n))*(1-rock);
     [branch] if(d<255 && rock<.998){
      float2 uv=p.xz*float2(.38,.41)+p.y*float2(.095,.16);
      uv+=float2(noise(p.xz*.19),noise(p.zx*.26+.74))*.67;
      float2 uv2=float2(uv.x*.21-uv.y*.14,uv.y*.21+uv.x*.14);
      float flake=max(-.085,tex2D(_IcePowder,uv).r-.647);
      float concave=max(-.073,tex2D(_PowderAO,uv).r-.55);
      float2 s1=tex2D(_PowderSlope,uv).rg-.577;
      float2 s2=tex2D(_PowderSlope,uv2).rg-.577;
      float2 bump=(s1*.53+s2*.45+float2(-.058,.091)*(drift-.25))*(1-smoothstep(57,250,d));
      N=normalize(N+float3(bump.x,0,bump.y)*(1-.81*ice));
      albedo*=1+(flake*.66+concave*.54)*(1-smoothstep(18,132,d));
      grain=hash(floor(p.xz*118));
     }
     float3 loam=lerp(float3(.856,.905,.96),float3(1.0,1.0,.993),saturate(n*.54+.24*lip+b*.39));
     albedo*=loam*(.889+.084*n+.064*b+.033*ripple+.05*drift);
     N=normalize(lerp(N,stoneNormal,rock));
     albedo=lerp(albedo,stone,rock);
     if(d>240&&p.y<_Treeline+95){
      float stands=noise(p.xz*.011)*.64+noise(p.xz*.046)*.36;
      float forest=smoothstep(.15,.83,stands)*smoothstep(240,830,d)*(1-smoothstep(_Treeline-140,_Treeline+90,p.y))*smoothstep(.59,.87,N.y);
      albedo=lerp(albedo,float3(.177,.327,.362)*(.72+.5*rough),forest*.96);
     }
     if(ice>.01&&!solid){
      float crack=abs(noise(float2(q.x*.29,q.y*1.33)+.067*rough+.21*ripple)-.5);
      float3 frost=float3(.51,.682,.767)*(.82+.21*n+.16*rough)+(1-smoothstep(0,.014,crack))*.19;
      albedo=lerp(albedo,frost,ice*(.83-.45*smoothstep(88,430,d)));
     }
     float spec=saturate(dot(N,normalize(V+L)));
     float glint=smoothstep(.996,1,grain)*(1-smoothstep(1,12,d));
     float facing=1-saturate(dot(V,N));
     sheen=sh*day*((1-rock)*(.069*pow(spec,14)+.058*facing*facing+.19*glint+.052*glaze*pow(spec,47))+.031*pow(spec,31)+ice*(pow(spec,104)*.33+.14*pow(facing,4)));
    }else if(glow<.1){
     [branch] if(glow<-.3){
      float4 tuft=tex2Dbias(_FirNeedles,float4(i.mat.x,(-glow-.31)*6.25,0,-.16));
      clip(tuft.a-.37);
      albedo=lerp(albedo*tuft.r*1.65,float3(.84,.91,.94),tuft.g);
     }
     if(glow<-.15 && d<11){
      float3 axis=_RiderEye.xyz-_WorldSpaceCameraPos;
      float len=length(axis);
      float u=dot(-V*d,axis)/max(.001,len);
      float dist=length(-V*d-axis*(u/max(.001,len)));
      float back=1-smoothstep(len-.08,len+.25,u);
      float clear=max(1-smoothstep(1.05,1.31,d),back*(1-smoothstep(1.05,1.36,dist)));
      if(_RiderEye.w<.6)clear=1-smoothstep(.54,.79,d);
      if(clear>0)clip(1-clear-.0003-hash(floor(i.pos.xy)));
     }
     albedo*=.916+.144*noise(q*5.4+p.y*.55);
    }
    float lambert=saturate(dot(N,L));
    float bright=smoothstep(0,.9,albedo.g);
    float scattered=saturate(.46+.54*dot(N,L));
    lambert=lerp(lambert,scattered,.22*bright);
    float coverage=.76+.24*noise(p.xz*.0023+_Time.y*float2(-.021,.003));
    sh*=coverage;
    float3 ambient=lerp(float3(.214,.288,.409),float3(.487,.583,.717),day)*(.745+.255*saturate(N.y));
    float3 illum=ambient+sh*lambert*_LightColor0.rgb;
    float distCamp=distance(p.xz,_Camp.xz);
    float cave=(_Tunnel.w>0 && d<70)?_Tunnel.w:0;
    illum=lerp(illum,float3(.086,.203,.296),max(cave,step(1.5,glow)*.6));
    if(_Headlamp.w>.5 && d<68){
     float3 toP=p-_Headlamp.xyz;
     float beam=smoothstep(.818,.974,dot(normalize(toP),_Beam.xyz));
     illum+=float3(.88,.96,1)*beam*(1-smoothstep(0,55,length(toP)))*(.23+.91*saturate(-dot(N,normalize(toP))));
    }
    if(distCamp<42 && d<110){
     [unroll]for(int k=0;k<8;k++){
      float3 D=_Fires[k].xyz-p;
      float sq=dot(D,D);
      float light=saturate(1-sq/80);
      illum+=float3(1,.50,.177)*light*light*(.28+saturate(dot(normalize(D),N)))*_Fires[k].w/(.7+.23*sq);
     }
    }
    float3 col=albedo*illum+sheen;
    if(glow<-.15&&glow>-.5){
     float transmit=pow(saturate(-dot(L,V)),4)*.25*day;
     col+=albedo*transmit;
    }
    if(glow>.5&&glow<1.5)col=albedo*1.26;
    float3 fog=lerp(float3(.39,.55,.72)*(.25+.75*day),_Skyline.xyz,smoothstep(180,5800,d));
    fog+=pow(saturate(-dot(V,L)),9)*float3(.17,.105,.05);
    float mist=1-exp(-d*_Skyline.w);
    float altitude=saturate((_WorldSpaceCameraPos.y-p.y)*.0016);
    col=lerp(col,fog,saturate(mist+altitude*.14));
    col=lerp(col,_Skyline.xyz,smoothstep(7100,11900,d));
    return float4(col,1);
   }
   ENDCG
  }
  Pass {
   Name "SHADOWCASTER"
   Tags { "LightMode"="ShadowCaster" }
   ZWrite On ZTest LEqual Cull Off
   CGPROGRAM
   #pragma target 3.5
   #pragma multi_compile_shadowcaster
   #pragma multi_compile_instancing
   #pragma vertex cast
   #pragma fragment coverage
   #include "UnityCG.cginc"
   sampler2D _FirNeedles;
   float4 _RiderEye;
   struct caster { V2F_SHADOW_CASTER; float2 uv:TEXCOORD1; float3 wp:TEXCOORD2; };
   caster cast(appdata_full v){
    UNITY_SETUP_INSTANCE_ID(v);
    caster o;
    o.uv=v.texcoord.xy;
    o.wp=mul(unity_ObjectToWorld,v.vertex).xyz;
    if(o.uv.y<-.305&&o.uv.y>-.5){
     float flex=saturate((-o.uv.y-.31)*6.25);
     float phase=dot(o.wp.xz,float2(.614,.337))+_Time.y*2.85;
     o.wp.xz+=flex*float2(.036,.015)*(sin(phase)+sin(phase*.47+o.wp.y*.76)*.48);
     v.vertex=mul(unity_WorldToObject,float4(o.wp,1));
    }
    TRANSFER_SHADOW_CASTER_NORMALOFFSET(o)
    return o;
   }
   float4 coverage(caster i):SV_Target{
    [branch] if(i.uv.y<-.15&&i.uv.y>-.5){
     float3 ray=i.wp-_WorldSpaceCameraPos;
     float3 axis=_RiderEye.xyz-_WorldSpaceCameraPos;
     float t=dot(axis,ray)/max(.0001,dot(axis,axis));
     if(_RiderEye.w<.6)clip(length(ray)-.67);
     else if(t<1.02&&dot(ray,ray)<121)clip(length(ray-t*axis)-1.2);
    }
    [branch] if(i.uv.y<-.305&&i.uv.y>-.5){
     float2 tc=float2(i.uv.x,(-i.uv.y-.31)*6.25);
     clip(tex2Dbias(_FirNeedles,float4(tc,0,-.55)).a-.37);
    }
    SHADOW_CASTER_FRAGMENT(i)
   }
   ENDCG
  }
 }
}
