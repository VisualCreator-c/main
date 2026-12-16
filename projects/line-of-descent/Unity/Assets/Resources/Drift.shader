Shader "DescentLine/Drift"
{
 SubShader
 {
  Tags { "Queue"="Transparent" "RenderType"="Transparent" "IgnoreProjector"="True" }
  Pass
  {
   Cull Off
   ZWrite Off
   Blend SrcAlpha OneMinusSrcAlpha
   Offset -1, -1
   CGPROGRAM
   #pragma target 3.0
   #pragma vertex vert
   #pragma fragment frag
   #include "UnityCG.cginc"
   struct Input { float4 vertex : POSITION; float2 uv : TEXCOORD0; float4 color : COLOR; };
   struct Vary { float4 vertex : SV_POSITION; float3 style : TEXCOORD0; float4 color : COLOR; };
   Vary vert(Input v){
    Vary o;
    o.vertex=UnityObjectToClipPos(v.vertex);
    float shape=floor((v.uv.x+2)*.25);
    o.style=float3(v.uv.x-4*shape,v.uv.y,shape);
    o.color=v.color;
    return o;
   }
   float4 frag(Vary i):SV_Target{
    float2 uv=i.style.xy;
    float x=abs(uv.x);
    float style=i.style.z;
    float4 col=i.color;
    float mask=1;
    if(style<2.5){
     float d=dot(uv,uv);
     mask=1-smoothstep(.03,1,d);
     if(style>.5 && style<1.5)mask*=mask;
     if(style>1.5)mask=1-smoothstep(.53,1,d);
    }
    else if(style<5.5){
     // A cut ski edge, a broad board edge or the patterned belt of the sled.
     float outer=1-smoothstep(.67,1,x);
     float edge=smoothstep(.2,.62,x);
     mask=outer*(.68+.32*edge);
     col.rgb=lerp(col.rgb,col.rgb+float3(.48,.50,.53),smoothstep(.59,.87,uv.x));
     if(style>3.5 && style<4.5)mask*=.92-.46*(1-edge);
     if(style>4.5){
      float tread=smoothstep(.34,.75,cos((uv.y+.21*x)*9.4248));
      mask*=.25+.75*tread;
     }
    }
    else if(style>6.5){
     float y=uv.y*.5+.5;
     float flicker=sin(y*11-_Time.y*12)*.175+sin(y*19+_Time.y*7)*.064;
     float dist=abs(uv.x+flicker*y);
     float taper=.055+.96*pow(saturate(1-y),.74);
     mask=smoothstep(.03,.31,y)*(1-smoothstep(taper*.26,taper,dist))*(1-smoothstep(.73,1,y));
     col.rgb*=float3(1.69,1.34,.9)*(1.09-y*.37);
    }
    else{
     // Heel block, a narrow arch, and a rounded boot toe.
     float y=uv.y;
     float width=.61+.18*smoothstep(-.21,.13,y);
     float shoe=length(float2(x/width, max(0,abs(y)-.56)*2.65));
     mask=1-smoothstep(.78,1,shoe);
     float tread=smoothstep(-.62,.08,cos(y*24+1.6*x));
     mask*=.47+.53*tread;
     mask*=.38+.62*smoothstep(.055,.122,abs(y+.28));
    }
    col.a*=mask;
    return col;
   }
   ENDCG
  }
 }
}
