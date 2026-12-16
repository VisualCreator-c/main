Shader "Hidden/DescentLine/Optics" {
 Properties {
  _MainTex ("Source", 2D) = "white" {}
  _Contact ("Obscurance", 2D) = "white" {}
  _Halo ("Highlights", 2D) = "black" {}
 }
 SubShader {
  Cull Off ZWrite Off ZTest Always
  CGINCLUDE
  #include "UnityCG.cginc"
  sampler2D _MainTex,_Contact,_Halo;
  float4 _MainTex_TexelSize,_RayScale;
  UNITY_DECLARE_DEPTH_TEXTURE(_CameraDepthTexture);
  float Z(float2 uv){return LinearEyeDepth(SAMPLE_DEPTH_TEXTURE(_CameraDepthTexture,uv));}
  float3 viewPos(float2 uv){
   float z=Z(uv);
   return float3((uv-.5)*_RayScale.xy,1)*z;
  }
  float2 ambient(v2f_img i):SV_Target {
   float2 stepUV=1/_RayScale.zw;
   // Half-resolution pixel centres straddle full-res depth texels.
   // Sample one specific texel and keep the reconstruction ray on its centre.
   float2 uv=(floor(i.uv*_RayScale.zw-.5)+.5)*stepUV;
   stepUV*=2;
   float3 p=viewPos(uv);
   if(p.z>116)return float2(1,128);
   float3 dx=viewPos(uv+float2(stepUV.x,0))-p;
   float3 ax=p-viewPos(uv-float2(stepUV.x,0));
   float3 dy=viewPos(uv+float2(0,stepUV.y))-p;
   float3 ay=p-viewPos(uv-float2(0,stepUV.y));
   float3 normal=normalize(cross(abs(dy.z)<abs(ay.z)?dy:ay,abs(dx.z)<abs(ax.z)?dx:ax));
   float jitter=frac(52.982*frac(dot(floor(i.pos.xy),float2(.06711056,.00583715))));
   float sn,cs;sincos(jitter*6.28318,sn,cs);
   float2 v=float2(sn,cs);
   float radius=clamp(.092*p.z,.14,.95);
   float2 span=radius/(_RayScale.xy*p.z);
   float sum=0;
   [unroll]for(int k=0;k<14;k++){
    float2 probe=uv+v*span*(.073+.064*k);
    probe=(floor(probe*_RayScale.zw)+.5)/_RayScale.zw;
    float3 delta=viewPos(probe)-p;
    float sq=dot(delta,delta);
    float hit=saturate(dot(normal,delta)*rsqrt(sq+.000003)-.101);
    sum+=hit*saturate(1-sq/(1.44*radius*radius));
    v=float2(v.x*-.737369-v.y*.67549,v.x*.67549+v.y*-.737369);
   }
   float shadow=min(.54,sum*.126)*(1-smoothstep(42,112,p.z));
   return float2(1-shadow,p.z);
  }
  float4 highpass(v2f_img i):SV_Target{
   float2 dd=abs(_MainTex_TexelSize.xy);
   float3 a=tex2D(_MainTex,i.uv+dd).xyz+tex2D(_MainTex,i.uv-dd).xyz;
   dd.y=-dd.y;
   a+=tex2D(_MainTex,i.uv+dd).xyz+tex2D(_MainTex,i.uv-dd).xyz;
   float3 c=min(3,a*.25);
   return float4(max(0,c-.824)*smoothstep(.76,1.21,max(c.x,max(c.y,c.z))),1);
  }
  float4 blur(v2f_img i):SV_Target{
   float2 d=abs(_MainTex_TexelSize.xy)*1.62;
   float3 glow=0;
   [unroll]for(int j=-1;j<=1;j++)[unroll]for(int k=-1;k<=1;k++){
    glow+=tex2D(_MainTex,i.uv+float2(j,k)*d).rgb*((j==0?2:1)*(k==0?2:1));
   }
   return float4(glow*.0625,1);
  }
  float4 finish(v2f_img i):SV_Target{
   float2 st=i.uv;
   #if UNITY_UV_STARTS_AT_TOP
    if(_MainTex_TexelSize.y<0)st.y=1-st.y;
   #endif
   float z=Z(st);
   float2 stepAO=1.96/_RayScale.zw;
   float shadow=0,weight=0;
   if(z<116){
    [unroll]for(int j=-1;j<=1;j++)[unroll]for(int k=-1;k<=1;k++){
     float2 az=tex2D(_Contact,st+float2(j,k)*stepAO).rg;
     float w=rcp(1+abs(az.y-z)*69/max(z,.1))*(j==0?1.6:1)*(k==0?1.6:1);
     shadow+=az.x*w;weight+=w;
    }
   }
   float occlusion=(shadow+.014)/(weight+.014);
   float3 rgb=tex2D(_MainTex,i.uv).rgb;
   float2 offset=abs(_MainTex_TexelSize.xy)*1.18;
   float3 crossSum=tex2D(_MainTex,i.uv+float2(offset.x,0)).rgb+tex2D(_MainTex,i.uv-float2(offset.x,0)).rgb+
    tex2D(_MainTex,i.uv+float2(0,offset.y)).rgb+tex2D(_MainTex,i.uv-float2(0,offset.y)).rgb;
   // Filter high contrast edges along their local tangent, keep cloth and snow detail.
   float2 texel=abs(_MainTex_TexelSize.xy);
   float3 Y=float3(.2126,.7152,.0722);
   float nw=dot(tex2D(_MainTex,i.uv-texel).rgb,Y),se=dot(tex2D(_MainTex,i.uv+texel).rgb,Y);
   float ne=dot(tex2D(_MainTex,i.uv+texel*float2(1,-1)).rgb,Y),sw=dot(tex2D(_MainTex,i.uv+texel*float2(-1,1)).rgb,Y);
   float minY=min(min(nw,ne),min(sw,se)),maxY=max(max(nw,ne),max(sw,se));
   float2 dir=float2(sw+se-nw-ne,nw+sw-ne-se);
   dir=clamp(dir/(min(abs(dir.x),abs(dir.y))+.035),-6,6)*texel;
   float3 inner=.5*(tex2D(_MainTex,i.uv+dir*.167).rgb+tex2D(_MainTex,i.uv-dir*.167).rgb);
   float3 outer=.5*inner+.25*(tex2D(_MainTex,i.uv+dir*.5).rgb+tex2D(_MainTex,i.uv-dir*.5).rgb);
   float y=dot(outer,Y);
   float3 smoothEdge=y<minY||y>maxY?inner:outer;
   rgb=lerp(rgb+clamp((rgb-crossSum*.25)*.082,-.019,.019),smoothEdge,.79*smoothstep(.046,.18,maxY-minY));
   rgb*=lerp(float3(1,1,1),float3(occlusion,occlusion,occlusion),float3(.88,.81,.71));
   float2 h=9/_RayScale.zw;
   float3 glow=(tex2D(_Halo,i.uv+h).rgb+tex2D(_Halo,i.uv-h).rgb+tex2D(_Halo,i.uv+float2(h.x,-h.y)).rgb+tex2D(_Halo,i.uv+float2(-h.x,h.y)).rgb)*.25;
   float luma=dot(rgb,float3(.2126,.7152,.0722));
   rgb=lerp(luma.xxx,rgb,.965)*1.045-.014;
   rgb*=1-.14*dot(i.uv-.5,i.uv-.5);
   rgb+=.29*glow;
   rgb=min(rgb,.813)+.208*(1-exp(-max(rgb-.813,0)*5.0));
   rgb+=float3(.008,.010,.014)*(1-smoothstep(.04,.44,luma));
   return float4(saturate(rgb),1);
  }
  ENDCG
  Pass {
   CGPROGRAM
   #pragma target 3.5
   #pragma vertex vert_img
   #pragma fragment ambient
   ENDCG
  }
  Pass {
   CGPROGRAM
   #pragma target 3.5
   #pragma vertex vert_img
   #pragma fragment highpass
   ENDCG
  }
  Pass {
   CGPROGRAM
   #pragma target 3.5
   #pragma vertex vert_img
   #pragma fragment blur
   ENDCG
  }
  Pass {
   CGPROGRAM
   #pragma target 3.5
   #pragma vertex vert_img
   #pragma fragment finish
   ENDCG
  }
 }
}
