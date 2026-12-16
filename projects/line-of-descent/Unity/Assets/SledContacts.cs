using UnityEngine;
using static UnityEngine.Mathf;
public partial class Movement {
 // The occupied sled is 1.83m long, not a point at the driver's feet.
 // Sweep the leading and trailing ends on each <=14.5 cm movement substep.
 void HullContacts(ref Vector3 next,Vector3 delta){
  if(delta.sqrMagnitude<1e-9f)return;
  Vector3 longitudinal=Rotation*Vector3.forward;
  Vector3 from=pos;
  for(int end=-1;end<=1&&fallen==0;end+=2){
   Vector3 offset=longitudinal*(.71f*end);
   Vector3 q=next+offset,old=from+offset;
   if((Scenery.Hits(q)||Land.Blocked(q.x,q.y,q.z)!=0)&&!Scenery.Hits(old)&&Land.Blocked(old.x,old.y,old.z)==0){
    var x=new Vector3(q.x,q.y,old.z);
    Vector3 plane=Scenery.Hits(x)||Land.Blocked(x.x,x.y,x.z)!=0?Vector3.left*Sign(delta.x):Vector3.back*Sign(delta.z);
    float inward=Vector3.Dot(next-pos,plane);
    if(inward<0){next-=plane*inward;Resolve(plane);}
    if(fallen>0)return;
   }
   if(Land.Inside(q)>0)continue;
   for(int j=0;j<count&&fallen==0;j++){
    var pr=nearby[j];
    Vector3 d=q-pr.pos;
    if(d.y>(pr.kind==0?pr.scale*8:pr.scale*2.7f)||d.y< -1.65f*pr.scale-1.14f)continue;
    d.y=0;
    float r=(pr.kind==0?pr.radius:pr.scale*1.64f)+.36f;
    if(d.sqrMagnitude>=r*r)continue;
    Vector3 plane=d.sqrMagnitude<1e-7f?-Direction:d.normalized;
    float inward=Vector3.Dot(next-pos,plane);
    if(inward>=0)continue;
    if(pr.kind!=0){
     Vector3 sample=q-plane*.32f;
     if(Max(Stonefield.HeightAt(pr,q),Stonefield.HeightAt(pr,sample))<=q.y+.245f)continue;
    }
    next-=plane*inward;Resolve(plane);q=next+offset;
   }
  }
 }
}

