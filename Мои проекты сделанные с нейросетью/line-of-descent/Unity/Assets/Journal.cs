using System;
using System.IO;
using UnityEngine;
[Serializable]
public class Visit {
 public Vector3 pos;
 public float heading,hp=100,warmth=100,hour=11;
 public int gear,carry=1;
 public float[] damage;
 public bool unloaded;
 public int looseType;
 public Vector3 looseCenter;
 public Quaternion looseRotation;
 public bool discovered,light,legacy,valid;
}
[Serializable]
public class Journal {
 public int version=2;
 public int last=-1;
 public bool trained,immortal,detail=true,firstPerson,fullscreen,dynamicFov=true;
 public int master=7,nature=8,music=4,snow=1,sensitivity=5;
 public Visit[] visits=new Visit[Land.Names.Length];
 static string file;
 public static Journal Read(string folder,bool testing){
  Directory.CreateDirectory(folder);
  file=Path.Combine(folder,"freeride.json");
  foreach(string path in new[]{file,file+".bak"}){
   if(!File.Exists(path))continue;
   try{
    Journal result=JsonUtility.FromJson<Journal>(File.ReadAllText(path));
    if(result!=null&&result.version==2&&result.visits!=null&&result.visits.Length>=5&&result.visits.Length<=Land.Names.Length&&result.last>=-1&&result.last<result.visits.Length){
     Array.Resize(ref result.visits,Land.Names.Length);
     for(int i=0;i<result.visits.Length;i++)if(result.visits[i]?.valid!=true)result.visits[i]=null;
     if(result.last>=0&&result.visits[result.last]==null)result.last=-1;
     return result;
    }
   }catch(Exception ex){Debug.LogWarning(ex.Message);}
  }
  var fresh=new Journal();
  if(!testing)fresh.ImportOld();
  return fresh;
 }
 void ImportOld(){
  var path=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"DescentLine","expedition.dat");
  if(!File.Exists(path))return;
  try{
   var b=File.ReadAllBytes(path);
   if(b.Length!=848||BitConverter.ToUInt32(b,0)!=0x5D1C0007)return;
   uint checksum=2166136261;
   for(int i=0;i<840;i++)checksum=unchecked((checksum^b[i])*16777619);
   if(checksum!=BitConverter.ToUInt32(b,840))return;
   ulong latest=0;
   for(int i=0;i<5;i++){
    int k=32+160*i;
    ulong serial=BitConverter.ToUInt64(b,k+144);
    if(serial==0)continue;
    var visit=new Visit { valid=true,
     pos=new Vector3(BitConverter.ToSingle(b,k),BitConverter.ToSingle(b,k+4),BitConverter.ToSingle(b,k+8)),
     heading=BitConverter.ToSingle(b,k+36)*Mathf.Rad2Deg,
     hp=BitConverter.ToSingle(b,k+40),gear=BitConverter.ToInt32(b,k+44),carry=BitConverter.ToInt32(b,k+48),
     hour=BitConverter.ToSingle(b,k+124),light=BitConverter.ToInt32(b,k+128)!=0,
     discovered=(BitConverter.ToInt32(b,k+132)&1)!=0,legacy=true
    };
    visits[i]=visit;
    if(serial>latest){last=i;latest=serial;}
   }
  }catch(Exception ex){Debug.LogWarning(ex.Message);}
 }
 public bool Save(){
  try{
   string tmp=file+".tmp";
   File.WriteAllText(tmp,JsonUtility.ToJson(this,true));
   if(File.Exists(file))File.Replace(tmp,file,file+".bak");
   else File.Move(tmp,file);
   return true;
  }catch(Exception e){Debug.LogWarning(e.Message);return false;}
 }
}
