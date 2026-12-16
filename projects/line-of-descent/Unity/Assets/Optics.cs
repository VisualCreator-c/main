using UnityEngine;
using static UnityEngine.Mathf;

// Built-in forward renderer. This runs before IMGUI so that atmosphere,
// indirect shadowing and the highlight roll-off never soften the HUD.
[RequireComponent(typeof(Camera))]
public sealed class Optics:MonoBehaviour{
 Material grade;
 Camera lens;
 bool high;
 public void Configure(bool detail){
  high=detail;
  lens=GetComponent<Camera>();
  if(!grade){
   var shader=Resources.Load<Shader>("Optics");
   if(!shader||!shader.isSupported){Debug.LogError("Unsupported image effect");enabled=false;return;}
   grade=new Material(shader);
  }
  lens.depthTextureMode=detail?DepthTextureMode.Depth:DepthTextureMode.None;
  lens.allowHDR=detail;
 }
 void OnDestroy(){if(grade)Destroy(grade);}
 void OnRenderImage(RenderTexture source,RenderTexture output){
  if(!grade||!high){Graphics.Blit(source,output);return;}
  int w=source.width,h=source.height;
  float t=Tan(lens.fieldOfView*.5f*Deg2Rad);
  grade.SetVector("_RayScale",new Vector4(t*lens.aspect*2,t*2,w,h));
  var ao=RenderTexture.GetTemporary(Max(1,w/2),Max(1,h/2),0,RenderTextureFormat.RGFloat);
  var blur=RenderTexture.GetTemporary(Max(1,w/4),Max(1,h/4),0,RenderTextureFormat.ARGBHalf);
  var halo=RenderTexture.GetTemporary(Max(1,w/8),Max(1,h/8),0,RenderTextureFormat.ARGBHalf);
  ao.filterMode=blur.filterMode=halo.filterMode=FilterMode.Bilinear;
  Graphics.Blit(source,ao,grade,0);
  Graphics.Blit(source,blur,grade,1);
  Graphics.Blit(blur,halo,grade,2);
  grade.SetTexture("_MainTex",source);
  grade.SetTexture("_Contact",ao);
  grade.SetTexture("_Halo",halo);
  Graphics.Blit(source,output,grade,3);
  RenderTexture.ReleaseTemporary(ao);
  RenderTexture.ReleaseTemporary(blur);
  RenderTexture.ReleaseTemporary(halo);
 }
}
