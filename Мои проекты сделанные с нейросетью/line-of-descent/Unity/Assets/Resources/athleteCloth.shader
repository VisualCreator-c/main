Shader "DescentLine/Equipment" {
 SubShader {
  Tags { "Queue"="Geometry" "RenderType"="Opaque" }
  Cull Off
  Pass {
   Tags { "LightMode"="ForwardBase" }
   CGPROGRAM
   #pragma target 3.5
   #pragma vertex vert
   #pragma fragment frag
   #pragma multi_compile_fwdbase nolightmap nodirlightmap nodynlightmap novertexlight
   #include "UnityCG.cginc"
   #include "AutoLight.cginc"
   #include "Lighting.cginc"
   float4 _Day, _Fires[8], _Tunnel, _Skyline, _SunRay;
   struct Vertex { float4 vertex : POSITION; float3 normal : NORMAL; float4 color : COLOR; };
   struct Inter { float4 pos : SV_POSITION; float3 normal : TEXCOORD0; float3 wp : TEXCOORD1;
                  float4 color : COLOR; float3 local : TEXCOORD2; SHADOW_COORDS(3) };
   Inter vert(Vertex v) {
    Inter o;
    o.pos = UnityObjectToClipPos(v.vertex);
    o.wp = mul(unity_ObjectToWorld,v.vertex).xyz;
    o.normal = UnityObjectToWorldNormal(v.normal);
    o.color = v.color;
    o.local = v.vertex.xyz;
    TRANSFER_SHADOW(o)
    return o;
   }
   float grain(float3 p) {
    p=frac(p*float3(.1031,.1030,.0973));
    p+=dot(p,p.zyx+31.71);
    return frac((p.x+p.y)*p.z);
   }
   // Blend adjacent cells for the irregular nap of a membrane shell. The
   // coordinates follow individual arm and glove pieces as the rider moves.
   float brushed(float3 p) {
    float3 f=frac(p);
    f=f*f*(3-2*f);
    p=floor(p);
    float2 pair0=lerp(float2(grain(p),grain(p+float3(0,0,1))),
                      float2(grain(p+float3(1,0,0)),grain(p+float3(1,0,1))),f.x);
    float2 pair1=lerp(float2(grain(p+float3(0,1,0)),grain(p+float3(0,1,1))),
                      float2(grain(p+float3(1,1,0)),grain(p+1)),f.x);
    float2 col=lerp(pair0,pair1,f.y);
    return lerp(col.x,col.y,f.z)-.5;
   }
   // The reflective coating uses view-space Fresnel over an analytic alpine
   // horizon. The sun, sky colour and dusk are the scene's lighting uniforms.
   float3 reflectedView(float3 ray) {
    float t=atan2(ray.z,ray.x);
    float ridge=.068+.077*sin(4*t)+.042*sin(11*t+.45)+.023*sin(27*t)+.011*sin(59*t);
    float relative=ray.y-ridge;
    float h=saturate(ray.y*1.8);
    float3 sky=lerp(_Skyline.rgb,float3(.061,.244,.49),sqrt(h));
    float3 mountain=lerp(float3(.105,.18,.27),float3(.55,.69,.8),
                         saturate(1.05+relative*5+.42*sin(t*53)));
    float3 snow=lerp(float3(.52,.675,.83),float3(.93,.955,.98),saturate(-ray.y));
    float3 ground=lerp(snow,mountain,smoothstep(-.17,-.05,ray.y));
    float3 visible=lerp(ground,sky,smoothstep(-.004,.008,relative));
    float sun=saturate(dot(ray,_SunRay.xyz));
    visible+=float3(1,.777,.492)*(pow(sun,60)*.29+pow(sun,870)*1.58);
    return lerp(visible*(.19+.81*_Day.x),float3(.042,.134,.18),_Tunnel.w);
   }
   float4 frag(Inter i) : SV_Target {
    float3 N=normalize(i.normal);
    float3 V=normalize(_WorldSpaceCameraPos-i.wp);
    if(dot(V,N)<0) N=-N;
    float3 L=normalize(_WorldSpaceLightPos0.xyz);
    float day=_Day.x;
    float glossy=i.color.a;
    float3 c=i.color.rgb;
    if(glossy>.992)return float4(c*1.18,1);
    float rim=1-saturate(dot(V,N));
    float shadow=SHADOW_ATTENUATION(i);
    float3 ambient=lerp(float3(.18,.248,.347),float3(.458,.552,.68),day);
    ambient*=.94+.16*N.y;
    float3 snowBounce=float3(.194,.223,.255)*saturate(.47-N.y)*day;
    float incidence=dot(N,L);
    float3 sunColor=_LightColor0.rgb*shadow*(1-.82*saturate(_Tunnel.w));
    float3 lighting=ambient+snowBounce+sunColor*saturate((incidence+.13)/1.13);
    lighting=lerp(lighting,float3(.17,.305,.455),saturate(_Tunnel.w));
    [unroll]for(int k=0;k<8;k++){
     float3 delta=_Fires[k].xyz-i.wp;
     float d2=dot(delta,delta);
     float attenuation=saturate(1-d2/80);
     lighting+=float3(1,.51,.17)*attenuation*attenuation*(.18+saturate(dot(delta*rsqrt(.001+d2),N)))*_Fires[k].w/(.96+.23*d2);
    }
    float3 H=normalize(L+V+1e-6);
    float normalSpread=saturate(dot(ddx(N),ddx(N))+dot(ddy(N),ddy(N)));
    float spec=pow(saturate(dot(N,H)),lerp(7,174,glossy*glossy)/(1+8*normalSpread));
    spec*=smoothstep(-.04,.23,incidence)/(1+4*normalSpread);
    float fresnel=pow(rim,4.0);
    // Tiny fibres are fixed to mesh coordinates. Filter at the pixel
    // footprint so the pattern does not sparkle during distant turns.
    float footprint=max(length(ddx(i.local)),length(ddy(i.local)));
    float micro=1-smoothstep(.00025,.0013,footprint);
    float nap=brushed(i.local*float3(629,807,727))*micro;
    float2 thread=float2(dot(i.local,float3(2631,2135,1110)),
                         dot(i.local,float3(-2010,1416,1965)));
    float2 dr=abs(ddx(thread))+abs(ddy(thread));
    float weave=sin(thread.x)*sin(thread.y)*saturate(1-.33*max(dr.x,dr.y))*micro;
    float broad=brushed(i.local*float3(63,35,77))*(1-smoothstep(.012,.036,footprint));
    float3 w=c*lighting;
    if(abs(glossy-236.0/255)<.0017) {
     float3 R=reflect(-V,N);
     float3 reflection=reflectedView(R);
     float3 coat=lerp(float3(.82,.202,.04),float3(1,.664,.13),smoothstep(-.73,.24,R.y));
     coat=lerp(coat,float3(.145,.735,.825),smoothstep(.1,.62,R.y+.27*rim));
     float3 warmth=coat*(.14+.52*day)*(.54+.46*shadow);
     w=warmth*lerp(.54,1.,reflection.g)+reflection*(.31+.46*fresnel);
     w+=spec*sunColor;
    }else if(abs(glossy-52.0/255)<.0017) {
     float3 scatter=float3(.95,.42,.28)*saturate(.40-abs(incidence));
     w+=c*scatter*(.09+.19*day);
     w+=.074*spec*sunColor;
     w*=1+.044*nap+.015*broad;
    }else if(glossy>40./255 && glossy<44./255){
     // Matte goat leather on palms and joint protection.
     w*=1+.119*nap+.071*broad;
     w+=(.042+.025*nap)*spec*sunColor;
     w+=pow(rim,2.7)*ambient*.092;
    }else if(glossy<.19) {
     w*=1+.055*weave+.119*nap+.047*broad;
     float velvet=pow(rim,2.08)*(.53+.47*saturate(dot(V-L,N)));
     w+=velvet*(.095+.148*c)*ambient;
     w+=spec*(.026+.009*broad)*sunColor;
    }else{
     w*=1+.035*nap+.009*broad;
     w+=spec*glossy*glossy*sunColor;
     w+=fresnel*(.084+.25*glossy)*ambient;
     if(glossy>.55)w=lerp(w,reflectedView(reflect(-V,N)),glossy*(.105+.32*fresnel));
    }
    // Controlled highlight rolloff for white shell, orange panels and chrome.
    float peak=max(w.r,max(w.g,w.b));
    if(peak>.84)w*=(.84+.16*(1-exp((.84-peak)*6.25)))/peak;
    return float4(max(0,w),1);
   }
   ENDCG
  }
  UsePass "Legacy Shaders/VertexLit/SHADOWCASTER"
 }
 Fallback "Diffuse"
}
