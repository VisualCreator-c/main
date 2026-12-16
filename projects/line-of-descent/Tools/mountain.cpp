// DescentLine: Unity native heightfield + rock and ice overhangs.
// The DEM is a numeric grid sampled by import-dem.cpp. See world.md.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>
#include "dem_data.h"
#define API extern "C" __declspec(dllexport)

struct NativeProp { int kind; float x,y,z,yaw,scale,radius; int seed; };
struct Sample { float y; int surface,hole; };
struct Vertex { float x,y,z; int rgb; };
static_assert(sizeof(NativeProp)==32 && sizeof(Sample)==12 && sizeof(Vertex)==16);

namespace {
enum Surface { PACKED, POWDER, CRUST, ICE, ROCK, PATH };
constexpr float pi = 3.14159265359f;
struct Mountain {
    float summit, length, drop, extent, detail, trees;
};
constexpr Mountain areas[] = {
    {1603,1500,390,540,.52f,1452},
    {2061,2300,680,715,.72f,1690},
    {3776,4300,1510,960,.48f,2550},
    {6190,6500,2280,1280,1.3f,-500},
    {8848.86f,8500,3470,1650,1.7f,-500},
    {2800,3000,763,1600,.3f,-500}
};
int level=0;
Mountain m=areas[0];

float sq(float x){return x*x;}
float mix(float a,float b,float t){return a+(b-a)*t;}
float smooth(float a,float b,float x){
    float u=std::clamp((x-a)/(b-a),0.f,1.f);
    return u*u*(3-2*u);
}
uint32_t scramble(uint32_t n){
    n^=n>>16; n*=0x7feb352du; n^=n>>15; n*=0x846ca68bu; n^=n>>16;
    return n;
}
uint32_t hash(int i,int j,int seed){
    return scramble((unsigned)i*0xb5297a4du+(unsigned)j*0x68e31da4u+0x1b56c4e9u*(unsigned)(seed+level*771));
}
float fraction(uint32_t n){return (n>>8)*(1.f/16777216.f);}
float random(int i,int j,int seed){return fraction(hash(i,j,seed));}
float noise(float x,float z,int seed){
    int i=(int)floorf(x),j=(int)floorf(z);
    float u=x-i,v=z-j;
    u*=u*(3-2*u);v*=v*(3-2*v);
    return mix(mix(random(i,j,seed),random(i+1,j,seed),u),
               mix(random(i,j+1,seed),random(i+1,j+1,seed),u),v)*2-1;
}
float measured(float x,float z){
    float u=std::clamp(x*(1.f/48)+256,0.f,511.999f);
    float v=std::clamp(z*(1.f/48)+256,0.f,511.999f+ceilf(m.length/48.f));
    int i=(int)u,j=(int)v;
    auto decode=[](const char* q){return ((int(q[2])-48)*4096+(int(q[1])-48)*64+int(q[0])-48)*.125f-512;};
    auto row=[&](int k){
        const char* p=dem::grid[level][k]+3*i;
        return mix(decode(p),decode(p+3),u-i);
    };
    return mix(row(j),row(j+1),v-j);
}

// Continuous longitudinal profile, with DEM samples every ~84m.  Local
// corrections limit the steepest slopes around the upper starting area.
int segments=1;
float correction[128]{},sampleScale=1;
float nominal(float z){
    float t=z/m.length;
    return m.summit-m.drop*t*(1+(level==2?.29f:.13f)*(1-t));
}
void profile(){
    segments=(int)ceilf(m.length/84.f);
    sampleScale=segments/m.length;
    float step=m.length/segments,limit=m.drop/segments*.25f;
    float first=measured(0,0)-m.summit,last=measured(0,m.length)-(m.summit-m.drop);
    correction[0]=correction[segments]=0;
    for(int j=1;j<segments;j++){
        float z=j*step;
        float err=measured(0,z)-nominal(z)-mix(first,last,z/m.length);
        correction[j]=std::clamp(err,correction[j-1]-limit,correction[j-1]+limit);
    }
    for(int j=segments-1;j>0;j--)
        correction[j]=std::clamp(correction[j],correction[j+1]-limit,correction[j+1]+limit);
}
float grade(float z){
    float v=std::clamp(z*sampleScale,0.f,float(segments));
    int j=std::min(segments-1,int(v));
    return nominal(z)+mix(correction[j],correction[j+1],smooth(0,1,v-j));
}

// Deeply incised gorges with a narrow snow-filled bottom.  The sidewall
// roughness varies along their length. Both ends taper into open terrain.
float gorge(float x,float z,float start,float end,float axis,float width,float depth,int id){
    if(z<start || z>end)return 0;
    float u=z-start;
    float t=u/(end-start);
    float phase=id*1.65f+level*.56f;
    float center=axis+17*sinf(phase+u*.013f)+7*sinf(phase*.31f+u*.035f)+4*noise(u*.05f,phase,21);
    float d=fabsf(x-center);
    if(d>width*3)return 0;
    float w=width*(1+.3f*noise(z*.019f,phase,25));
    float lip=(d-w*.87f)/w;
    float crag=noise(x*.19f,z*.154f,110)+noise(x*.37f,z*.368f,66)*.37f;
    float sides=1-smooth(w*.28f,w*1.35f,d+crag*.8f);
    float wall=smooth(-.62f,-.2f,lip)*smooth(1.59f,.27f,lip);
    float h=-sides*(1+.16f*noise(u*.023f,phase,151))+wall*(.22f+.055f*crag);
    float blend=smooth(0,.15f,t)*smooth(1,.79f,t);
    return h*depth*blend;
}
// A wind-packed cornice has a long approach and a short lee face.
float lip(float x,float z,float dx,float dz,float width,float rise){
    float u=z-dz;
    float t=fabsf(x-dx);
    if(u< -16 || u>11 || t>width)return 0;
    float fall=smooth(11,0,u);
    return rise*sq(std::clamp(1+u/16,0.f,1.f))*fall*smooth(width,width*.24f,t);
}
float ridges(float x,float z){
    float a=noise((x-.3f*z)/204,(z+.6f*x)/303,20);
    float b=noise((x+.41f*z)/94,(z-.6f*x)/120,21);
    float c=noise((x-.73f*z)/37,(z+.73f*x)/61,22);
    float d=noise((x+.1f*z)/13,(z-.1f*x)/23,23);
    return 42*(.45f-fabsf(a+b*.44f+c*.2f)) + 11*b + 4*c + 1.8f*d;
}
float region(float x,float z){
    float ax=fabsf(x), distance=std::max(ax,std::max(-z,z-m.length));
    float h=measured(x,z);
    if(distance>=m.extent){
        if(distance>3600)return h;
        return h+ridges(x,z)*m.detail*smooth(3600,1640,distance);
    }
    float radius=sqrtf(x*x+z*z);
    float t=smooth(0,185,fabsf(z));
    float radial=level==2?sqrtf(sq(z+73)+x*x)-73 : mix(radius,fabsf(z),.84f*t);
    float y=grade(std::max(0.f,radial));
    if(level==2){
        // A broad caldera and eroded radial ribs on the upper cone.
        float r=radial+73;
        y-=73*smooth(73,5,r);
        float angle=atan2f(x,z+73);
        float gully=noise(angle*21+z*.0005f,r*.0035f,125);
        y-=fabsf(gully)*14*smooth(0,95,radius)*smooth(3100,380,r);
    }
    float peak=smooth(6,68,radius);
    float alpine=peak*smooth(m.length+15,m.length-90,z);
    float rough=smooth(13,180,ax);
    float exposed=m.detail*(.26f+.74f*rough);
    float drifts=noise(x*.034f+1.6f,z*.017f+.4f,30)*1.32f+
                 noise(x*.125f,z*.094f,31)*.17f+noise(x*.39f,z*.25f,34)*.036f;
    float swells=2.35f*noise((x+.28f*z)/92,z*.011f,33)+
                 1.32f*noise(x*.017f,z*.021f,39);
    float feature=std::min(1.f,.68f+m.detail*.2f);
    y+=alpine*(drifts*feature+swells+1.9f*noise(z*.009f,x*.01f,136));
    float folds=(rough>0 || distance>85)?ridges(x,z):0;
    y+=alpine*rough*folds*exposed;
    if(level>=3){
        // Transverse icefall shelves, preserving some gentle snowy basins.
        float shelves=noise(x*.009f,z*.004f,72);
        y+=rough*peak*(19*shelves+6*smooth(-.12f,.18f,noise(x*.023f,z*.042f,49)));
    }
    if(ax<285){
        float depth=level<2?14.f:level==2?10.f:29.f;
        y+=gorge(x,z,54,m.length*.63f,66.f,19.f,depth,1);
        y+=gorge(x,z,m.length*.27f,m.length-115,-76.f,24.f,depth*1.6f,2);
        y+=gorge(x,z,m.length*.51f,m.length-160,135.f,31.f,depth*1.85f,3);
        if(level>1)y+=gorge(x,z,m.length*.09f,m.length*.51f,-180.f,34.f,depth*2.35f,4);
        y+=lip(x,z,-5,184+level*17.f,9,3.8f)+lip(x,z,25,343+level*8.f,10,5.1f)
          +lip(x,z,-17,m.length*.47f,8,2.54f)+lip(x,z,6,m.length-233,12,4.2f);
    }
    if(level<=1){
        // Small frozen cirque lakes at the foot of the Carpathian bowls.
        float dx=(x+154)/37,dz=(z-m.length+74)/54;
        float d=dx*dx+dz*dz;
        if(d<3.6f)y=mix(y,m.summit-m.drop-1.6f,smooth(3.6f,.87f,d));
    }
    float merge=smooth(85,m.extent,distance);
    return mix(y,h+folds*m.detail,merge);
}

// The glacier is carved into the same mountainside as the surface field.
// Local u runs across the portal, v points into the slope (-Z).
constexpr float cx=40, endV=56;
float cz=1404,bed=0;
float driftX(float v){
    float turn=level%2==0?1.f:-1.f;
    return turn*smooth(0,11,v)*(3.1f*sinf(v*.21f)-2.4f*sinf(v*.12f)+.115f*v);
}
float halfWidth(float v){
    float chamber=5.1f*smooth(12,21,v)*smooth(31,23,v)
                 +6.7f*smooth(34,44,v)*smooth(57,49,v);
    float narrow=1.26f*smooth(1,9,v);
    return 4-narrow+chamber+.48f*smooth(0,5,v)*noise(v*.31f,2.17f,51);
}
float floorLocal(float u,float v){
    float dip=smooth(5,42,v);
    return bed-.048f*v-2.6f*dip+
           smooth(0,5,v)*(.147f*noise(u*.29f,v*.31f,50)+.33f*noise(u*.116f,v*.152f,52));
}
float arch(float n,float v){
    float depth=std::max(0.f,1-n*n);
    float dome=5.5f+.54f*(halfWidth(v)-4);
    float cracks=noise(n*6.8f,v*.44f,80)*.52f+noise(n*12.7f,v*.71f,15)*.27f;
    return powf(depth,.31f)*(dome+cracks);
}
// Groomed snowpark. The middle lanes have progressively larger take-offs.
// Both flanks stay smooth all the way to the flat runout.
float snowpark(float x,float z){
    float y=m.summit-.266f*(std::min(z,2810.f)+std::min(120.f,std::max(0.f,z-2810.f))*(1-.5f*std::clamp((z-2810.f)/120.f,0.f,1.f)));
    if(z>60&&z<2730&&fabsf(x)<111){
        int lane=(int)roundf(x/40);
        float width=smooth(16,8,fabsf(x-lane*40));
        float r=fmodf(z-60,205.f)-67.f;
        float gain=lane==0?5.8f:lane<0?3.9f:7.6f;
        float rise=std::clamp(1+r/17.f,0.f,1.f);
        // Increasing approach slope, convex lip, sloping landing and runout.
        y+=width*gain*(rise*rise*(1-smooth(-1.1f,1.1f,r))+
                      (1.f+.048f*std::min(r,0.f))*smooth(-1.1f,1.1f,r)*smooth(30,1,r));
    }
    float d=std::max(fabsf(x)-480.f,std::max(z-3290,-z-300));
    if(d>0)y+=smooth(0,1600,d)*(940+460*noise(x*.0014f,z*.0017f,25)+215*noise(x*.005f,z*.005f,31)+57*noise(x*.017f,z*.017f,7));
    return y;
}
float outer(float x,float z){
    if(level==5)return snowpark(x,z);
    float camp=std::max(fabsf(x)-30,fabsf(z-m.length)-25);
    float e=m.summit-m.drop;
    if(camp<=0)return e;
    float y=region(x,z);
    if(camp<36)y=mix(e,y,smooth(0,36,camp));
    float u=x-cx,v=cz-z;
    float cross=fabsf(u);
    if(cross>41||v< -33||v>99)return y;
    float t=smooth(41,18,cross)*smooth(-33,-9,v)*smooth(99,64,v);
    float bank=smooth(4,8,cross)*smooth(-14,0,v);
    float crust=9.6f+.24f*v+.68f*noise(x*.14f,z*.13f,51);
    float channel=std::min(0.f,v)*.21f+smooth(0,8,v)*crust;
    float hill=mix(channel,crust,bank);
    return mix(y,bed+hill,t);
}
float cap(float u,float v){
    float width=smooth(8,5.8f,fabsf(u));
    float h=outer(cx+u,cz-v);
    float y=bed+9.6f+.24f*v+.68f*noise((cx+u)*.14f,(cz-v)*.13f,51);
    return mix(h,y,width);
}
float top(float x,float z){
    float u=x-cx,v=cz-z;
    if(v>0&&v<8&&fabsf(u)<8)return cap(u,v);
    return outer(x,z);
}
Surface surface(float x,float z){
    if(level==5)return PACKED;
    if(fabsf(x)<29&&fabsf(z-m.length)<24)return PATH;
    if(level<=1&&sq((x+154)/37)+sq((z-m.length+74)/54)<.92f)return ICE;
    float n=noise(x*.032f,z*.021f,17);
    float patch=noise(x*.084f,z*.106f,67)*.147f;
    float sheet=n+patch+.24f*noise(x*.011f,z*.015f,68);
    if(sheet>(level<2?.83f:level==2?.78f:.64f))return ICE;
    if(sheet<-(level==2?.62f:level<2?1.05f:.85f))return ROCK;
    if(n<-.51f||patch>.118f)return CRUST;
    if(sheet>-.43f&&sheet<-.07f)return POWDER;
    return PACKED;
}
}

API void SetMountain(int id){
    level=std::clamp(id,0,5);
    m=areas[level];
    if(level==5){cz=-60000; bed=0; return;}
    profile();
    cz=m.length-96;
    bed=grade(cz)-2.8f;
}
API float Height(float x,float z){return top(x,z);}
API int SurfaceAt(float x,float z){return surface(x,z);}
API void Entrance(float* outXYZ){
    outXYZ[0]=cx;
    outXYZ[1]=bed;
    outXYZ[2]=cz;
}
API float Roof(float x,float z){
    float u=x-cx,v=cz-z;
    if(v<0||v>endV||fabsf(u)>27)return 1e6f;
    float n=(u-driftX(v))/halfWidth(v);
    if(fabsf(n)>1)return 1e6f;
    return floorLocal(u,v)+arch(n,v);
}
API float Cave(float x,float y,float z){
    float u=x-cx,v=cz-z;
    if(v<=0||v>endV||fabsf(u)>27||y>bed+8.8f)return 0;
    if(fabsf(u-driftX(v))>=halfWidth(v))return 0;
    return smooth(-1,5,v);
}
API float Floor(float x,float y,float z){
    float u=x-cx,v=cz-z;
    if(v>=0&&v<=endV&&fabsf(u)<27&&y<bed+8.8f&&fabsf(u-driftX(v))<halfWidth(v)+.08f)
        return floorLocal(u,v);
    return top(x,z);
}
API int Blocked(float x,float y,float z){
    float u=x-cx,v=cz-z;
    if(v<0||v>endV+2||fabsf(u)>23||y>=bed+8.8f)return 0;
    float dist=fabsf(u-driftX(v)),w=halfWidth(v);
    if(dist>w+1.9f&&v<endV)return 0;
    if(v>endV-.38f)return dist<w+1.9f?1:0;
    if(dist>w-.37f)return 1;
    return y+.9f>floorLocal(u,v)+arch(dist/w,v)?1:0;
}
namespace {
// A ring moves by a fraction of its width. Its interior samples are shared
// exactly with the previous frame, before the edge stitching in Landscape.cs.
// The Unity render thread owns this cache and calls SetMountain and Grid serially.
struct CachedRing {
    float x0=0,z0=0;
    int size=0,id=-1;
    Sample samples[161*161];
};
CachedRing rings[10]{};
CachedRing* findRing(float step,int size){
    if(size>161)return nullptr;
    for(int j=0;j<10;j++)if(step==.5f*(1<<j))return &rings[j];
    return nullptr;
}
}
API void Grid(float x0,float z0,float step,int size,Sample* dst){
    if(!dst||size<1||size>8192||step<=0)return;
    auto* cache=findRing(step,size);
    int dx=size,dz=size;
    if(cache&&cache->size==size&&cache->id==level){
        float sx=(x0-cache->x0)/step,sz=(z0-cache->z0)/step;
        if(fabsf(sx)<size&&fabsf(sz)<size&&sx==floorf(sx)&&sz==floorf(sz)){
            dx=int(sx);
            dz=int(sz);
        }
    }
    for(int row=0;row<size;++row){
        float z=z0+step*row;
        int first=std::max(0,-dx),last=std::min(size,size-dx);
        if(row+dz<0||row+dz>=size)first=last=0;
        Sample* line=dst+row*size;
        if(last>first){
            const auto* old=cache->samples+(row+dz)*size+first+dx;
            std::memcpy(line+first,old,sizeof(Sample)*(last-first));
        }
        for(int col=0;col<size;){
            if(col==first&&first<last){col=last;continue;}
            float x=x0+step*col;
            bool hole=step<=4&&x>=cx-8&&x<cx+8&&z>=cz-8&&z<cz;
            float y=outer(x,z);
            int type=surface(x,z);
            line[col++]={y,type,hole?1:0};
        }
    }
    if(cache){
        cache->x0=x0;cache->z0=z0;cache->id=level;cache->size=size;
        std::memcpy(cache->samples,dst,sizeof(Sample)*size*size);
    }
}

namespace {
bool keepClear(float px,float pz,float r){
    if(fabsf(px)<32+r&&fabsf(pz-m.length)<28+r)return true;
    if(fabsf(px)<16+r&&fabsf(pz)<17+r)return true;
    // A landing zone at the crest, including the first field of jumps.
    if(fabsf(px)<8+r&&pz>-21&&pz<102)return true;
    if(sq(px+6)+sq(pz-42)<sq(6+r))return true;
    if(sq(px)+sq(pz-212)<sq(5+r))return true;
    if(fabsf(px-cx)<12+r&&fabsf(pz-cz)<18+r)return true;
    if(fabsf(px+5)<9+r&&fabsf(pz-184-level*17.f)<32+r)return true;
    if(level<=1&&sq((px+154)/37)+sq((pz-m.length+74)/54)<1.07f)return true;
    return false;
}

// Each ridgelet is generated in its own coordinate system. Small spurs
// follow the main seam at its edge, with broad passages between clusters.
struct Outcrops {
    float x,z,radius;
    NativeProp* dst;
    int capacity,count=0;
    void seam(float ax,float az,float angle,float scale,int seed,int kind){
        if(count==capacity||sq(ax-x)+sq(az-z)>sq(radius+32))return;
        bool grove=kind==0;
        int size=(grove?7:4)+int(random(seed,0,56)*5);
        float sx=sinf(angle),sz=cosf(angle);
        for(int k=0;k<size&&count<capacity;k++){
            float t=k-(size-1)*.5f;
            float along=t*(grove?2.54f:scale*1.13f);
            float shift=(random(seed,k,71)-.5f)*(grove?11.f:1.75f*scale);
            float px=ax+sx*along+sz*shift;
            float pz=az+sz*along-sx*shift;
            if(sq(px-x)+sq(pz-z)>sq(radius))continue;
            float end=1-.59f*smooth(0,size*.48f,fabsf(t));
            float height=grove?scale*(.47f+.58f*random(seed,k,68)):
                             scale*end*(.72f+.47f*random(seed,k,68));
            height=std::min(height,5.5f);
            float r=height*(grove?.265f:1.f);
            if(keepClear(px,pz,r))continue;
            float y=top(px,pz);
            if(grove){
                if(y>m.trees+(level==0?105.f:221.f))continue;
                if(fabsf(top(px+1,pz)-y)>.57f)continue;
            }
            float yaw=angle+(random(seed,k,98)-.5f)*(grove?2*pi:1.3f);
            dst[count++]={kind,px,y,pz,yaw,height,r,int(hash(seed,k,77)&0x7fffffffu)};
        }
    }
    void generate(){
        // The first skyline frames the view from the summit without cutting
        // across the landing area. Dimensions follow each region's geology.
        float rock=level==0?2.8f:level==1?3.3f:level==2?3.7f:4.7f;
        float swing=.24f*level;
        seam(-16.f-level,29.f+3*level,-.54f,rock*.85f,31,2);
        seam(18.f+level,44.f-2*level,.34f,rock,32,level>=3?3:2);
        seam(-22.f+level,64.f+level*3,-.25f+swing,rock*1.13f,33,2);
        seam(31.f-level*3,87.f,.81f-swing,rock*.91f,34,2);
        seam(-62.f,97.f,-.62f+swing,rock*1.19f,35,level>=3?3:2);
        if(level<=1){
            // Stunted, sheltered clumps give way to larger trees downslope.
            seam(-41,218+62.f*level,.63f,.50f,801,0);
            seam(51,254+66.f*level,-.8f,.55f,802,0);
        }
        float cell=level==2?66.f:level>2?52.f:58.f;
        int ix=int(floorf((x-radius-32)/cell)),jx=int(floorf((x+radius+32)/cell));
        int iz=int(floorf((z-radius-32)/cell)),jz=int(floorf((z+radius+32)/cell));
        for(int j=iz;j<=jz&&count<capacity;j++)for(int i=ix;i<=jx&&count<capacity;i++){
            int seed=int(hash(i,j,113)&0x7fffffffu);
            float px=(i+.13f+.74f*random(i,j,62))*cell;
            float pz=(j+.13f+.74f*random(i,j,63))*cell;
            if(sq(px-x)+sq(pz-z)>sq(radius+32))continue;
            if(fabsf(px)<48&&pz>-25&&pz<115)continue;
            float band=noise(.009f*px,.005f*pz,211);
            float choice=random(i,j,66);
            float elevation=top(px,pz);
            float alpine=smooth(m.trees-130,m.trees+65,elevation);
            if(choice<(.083f+.47f*alpine+.26f*band)){
                bool serac=level>=3&&noise(px*.0068f,pz*.004f,72)>.035f;
                float yaw=serac?1.13f+band*.6f:band*.93f+.13f*level;
                float height=rock*(.41f+.74f*random(i,j,70));
                seam(px,pz,yaw,height,seed,serac?3:2);
            }else if(level<2&&elevation>m.trees-61&&choice>.77f){
                seam(px,pz,band*2.7f,.63f,seed,0);
            }
        }
    }
};
}

API int GetProps(float x,float z,float radius,NativeProp* dst,int max){
    if(level==5)return 0;
    if(!dst||max<1||radius<=0||radius>32768)return 0;
    float rr=radius*radius;
    float cell=level<=1?5.8f:level==2?8.f:8.7f;
    int i0=int(floorf((x-radius)/cell)),i1=int(floorf((x+radius)/cell));
    int j0=int(floorf((z-radius)/cell)),j1=int(floorf((z+radius)/cell));
    Outcrops additions{x,z,radius,dst,max};
    additions.generate();
    int count=additions.count;
    if(count==max)return count;
    for(int j=j0;j<=j1;++j)for(int i=i0;i<=i1;++i){
        unsigned id=hash(i,j,96);
        float px=(i+.095f+.81f*fraction(id))*cell;
        float pz=(j+.095f+.81f*fraction(scramble(id)))*cell;
        if(sq(px-x)+sq(pz-z)>rr)continue;
        if(keepClear(px,pz,0))continue;
        float r=random(i,j,3);
        float rock=level<=1?.073f:level==2?.19f:.256f;
        if(level>2&&r>rock)continue;
        float py=top(px,pz);
        float grove=noise(px*.024f,pz*.019f,42);
        float timber=smooth(m.trees+42,m.trees-88,py-grove*52);
        float cover=(level==0?.79f:.65f)+grove*.54f;
        float chance=timber*cover;
        bool tree=r<chance;
        if(!tree&&r>chance+rock)continue;
        float scale=tree?.41f+1.15f*random(i,j,5):.37f+(level<2?1.61f:3.37f)*random(i,j,5);
        if(!tree&&keepClear(px,pz,scale))continue;
        if(tree&&fabsf(top(px+1,pz)-py)>.84f)continue;
        float yaw=2*pi*random(i,j,4);
        dst[count++]={tree?0:1,px,py,pz,yaw,scale,tree?.265f*scale:scale,int(id&0x7fffffffu)};
        if(count==max)return count;
    }
    return count;
}

namespace {
struct Point {
    float x,y,z;
};
struct Builder {
    Vertex* vertices;
    int capacity;
    int written=0;
    void tri(Point a,Point b,Point c,int rgb){
        if(written+3>capacity)return;
        vertices[written++]={a.x,a.y,a.z,rgb};
        vertices[written++]={b.x,b.y,b.z,rgb};
        vertices[written++]={c.x,c.y,c.z,rgb};
    }
    void quad(Point a,Point b,Point c,Point d,int rgb,int rgb2){
        tri(a,b,c,rgb);
        tri(a,c,d,rgb2);
    }
};
Point inside(float n,float v,bool roof){
    float u=driftX(v)+n*halfWidth(v);
    return {cx+u,floorLocal(u,v)+(roof?arch(n,v):0),cz-v};
}
Point exterior(float u,float v){
    return {cx+u,cap(u,v),cz-v};
}
int color(int c1,int c2,float t){
    int rgb=0;
    for(int k=0;k<24;k+=8)rgb|=int(mix(float(c1>>k&255),float(c2>>k&255),t))<<k;
    return rgb;
}
int iceColor(float n,float v){
    float seam=noise(n*3.1f,v*.15f,403)+.36f*noise(n*9.7f,v*.68f,411);
    float vein=sinf(v*.73f+seam*3.f+n*8.f);
    float exposure=.5f+.31f*seam+.22f*vein;
    int water=color(0x23587a,0x93d4e4,std::clamp(exposure,0.f,1.f));
    if(vein>.92f)return color(water,0xc0e6f4,(vein-.92f)*6.f);
    return color(water,0x474f60,smooth(.7f,1.3f,fabsf(n)+seam*.38f));
}
void hangingIce(Builder& mesh,int i,float n,float v){
    Point start=inside(n,v,true);
    float size=.045f+random(i,4,125)*.19f;
    float length=.23f+random(i,5,129)*1.59f;
    if(v>1)length=std::min(length,start.y-floorLocal(start.x-cx,v)-2.46f);
    if(length<.1f)return;
    Point tip{start.x+size*.36f,start.y-length,start.z-size*.19f};
    auto corner=[&](int side){
        float a=side*2*pi/5;
        return Point{start.x+size*cosf(a),start.y+size*2,start.z+size*sinf(a)};
    };
    for(int k=0;k<5;k++)mesh.tri(corner(k),corner(k+1),tip,k%2?0xa9dcea:0x69adc9);
}
}

API int CaveMesh(Vertex* dst,int max){
    if(level==5)return 0;
    if(!dst||max<1)return 0;
    Builder mesh{dst,max};
    constexpr int steps=112,arcs=20,sections=6;
    for(int j=0;j<steps;++j){
        float v=endV*j/steps,next=endV*(j+1)/steps;
        for(int i=0;i<arcs;++i){
            float a=2.f*i/arcs-1,b=2.f*(i+1)/arcs-1;
            mesh.quad(inside(a,v,true),inside(a,next,true),inside(b,next,true),inside(b,v,true),
                iceColor(a,v),iceColor(b,next));
        }
        for(int i=0;i<sections;++i){
            float a=2.f*i/sections-1,b=2.f*(i+1)/sections-1;
            bool sheet=(v>14&&v<29)||(v>37&&v<50);
            int first=sheet?0x8ac9db:0xd9edf5,second=sheet?0x61adc6:0xaecddd;
            float t=std::clamp(.24f+.42f*noise(a*2.7f,v*.19f,292)+.44f*fabsf(a),0.f,1.f);
            mesh.quad(inside(a,v,false),inside(b,v,false),inside(b,next,false),inside(a,next,false),
                      color(first,second,t),color(first,second,t*.86f));
        }
    }
    for(int i=0;i<arcs;++i){
        float a=2.f*i/arcs-1,b=2.f*(i+1)/arcs-1;
        mesh.quad(inside(a,endV,false),inside(b,endV,false),inside(b,endV,true),inside(a,endV,true),
                  iceColor(a,endV),iceColor(b,endV));
    }
    // Close the rectangular opening cut out by Grid. The upper, exposed
    // surface is also returned by Height(), so a player can stand on it.
    for(int j=0;j<16;++j){
        float v=.5f*j;
        for(int i=0;i<32;++i){
            float u=.5f*i-8;
            mesh.quad(exterior(u,v),exterior(u+.5f,v),exterior(u+.5f,v+.5f),exterior(u,v+.5f),
                      0xe7f0f7,0xdbeaf4);
        }
    }
    auto face=[&](int i,int j){
        float u=i<8?i*.5f-8:i<=28?(i-8)*.4f-4:4+(i-28)*.5f;
        float base=(i<8||i>28)?outer(cx+u,cz):bed+arch(u*.25f,0);
        float topY=cap(u,0);
        float t=j*.25f;
        float bulge=t*(1-t)*(.56f+1.3f*noise(u*.38f,t*2.f,165));
        return Point{cx+u,mix(base,topY,t),cz+bulge};
    };
    for(int i=0;i<36;i++)for(int j=0;j<4;j++){
        float r=.5f+.5f*noise(i*.19f,j*.47f,69);
        int rock=color(0x3f4b60,0x7488a0,r);
        int ice=color(0x4c9db8,0x94d3dd,r);
        int c=j==3?0xbad3e6:(i>6&&i<30&&j<=1?ice:rock);
        mesh.quad(face(i,j),face(i+1,j),face(i+1,j+1),face(i,j+1),c,color(c,0xb8dbf0,.09f));
    }
    for(int i=0;i<184;++i){
        float n=(random(i,2,63)*2-1)*.84f;
        float v=i<42?random(i,3,155)*1.3f+.08f:random(i,4,82)*54+1;
        hangingIce(mesh,i,n,v);
    }
    return mesh.written;
}
