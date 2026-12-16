#include "mountain.cpp"
#include <chrono>
#include <cstdio>
#include <cassert>
int main(){
    using namespace std::chrono;
    std::vector<NativeProp> props(7000);
    std::vector<Sample> samples(513*513);
    std::vector<Vertex> cave(45000);
    for(int id=0;id<5;id++){
        SetMountain(id);
        float entrance[3];
        Entrance(entrance);
        assert(fabsf(Height(0,0)-m.summit)<.01f);
        assert(fabsf(Height(0,m.length)-m.summit+m.drop)<.01f);
        for(int x=-30;x<=30;++x)for(int z=-25;z<=25;++z)
            assert(Height(float(x),m.length+z)==m.summit-m.drop);
        int n=CaveMesh(cave.data(),(int)cave.size());
        assert(n<28000&&n>17000&&n%3==0);
        for(int i=0;i<n;++i){
            auto& p=cave[i];
            assert(std::isfinite(p.x+p.y+p.z));
        }
        Grid(24,cz-12,.5f,65,samples.data());
        int skipped=0;for(int i=0;i<65*65;i++)skipped+=samples[i].hole;
        assert(skipped==16*32);
        for(float step:{.5f,1.f,2.f,8.f,16.f,64.f}){
            float x0=0,z0=0;
            for(int offset:{0,16,-7,7,-24,-26,20,0}){
                x0=step*offset;
                z0=cz+step*(offset/2);
                Grid(x0,z0,step,97,samples.data());
                for(int j=0;j<97;++j)for(int i=0;i<97;++i){
                    const auto& sample=samples[j*97+i];
                    float x=x0+i*step,z=z0+j*step;
                    assert(sample.y==outer(x,z));
                    assert(sample.surface==surface(x,z));
                    assert(sample.hole==(step<=4&&x>=32&&x<48&&z>=cz-8&&z<cz));
                }
            }
        }
        float safe=999;
        for(float v=0;v<=55;v+=.25f){
            float x=cx+driftX(v),z=cz-v;
            float y=Floor(x,bed,z);
            assert(std::abs(y-floorLocal(driftX(v),v))<.004f);
            assert(!Blocked(x,y,z));
            assert(Blocked(x+halfWidth(v),y,z));
            if(v>5)assert(Cave(x,y,z)>.99f);
            if(v>.25f)assert(Height(x,z)>Roof(x,z)+1);
            safe=std::min(safe,Roof(x,z)-y);
        }
        assert(safe>3);
        float old=Height(0,0),ascent=0,gradeMax=0;
        for(float z=.25f;z<=m.length;z+=.25f){
            float h=Height(0,z);
            if(h>old)ascent+=h-old;
            gradeMax=std::max(gradeMax,4*(old-h));
            old=h;
        }
        int count=GetProps(0,m.length-187,180,props.data(),(int)props.size()),trees=0;
        for(int i=0;i<count;i++){
            const auto& p=props[i];
            assert(p.kind<=3&&p.y==Height(p.x,p.z));
            trees+=(p.kind==0);
        }
        std::vector<NativeProp> summit(7000),close(300);
        auto began=steady_clock::now();
        int upper=GetProps(0,0,345,summit.data(),int(summit.size()));
        auto elapsed=duration<double,std::milli>(steady_clock::now()-began).count();
        int kinds[4]={},front=0;
        assert(upper<7000);
        for(int i=0;i<upper;++i){
            const auto& p=summit[i];
            assert(p.kind>=0&&p.kind<=3&&p.y==Height(p.x,p.z));
            assert(p.radius>0&&p.radius<=5.5f);
            assert(p.z<0||p.z>98||fabsf(p.x)>p.radius+7.f);
            ++kinds[p.kind];
            if(p.kind>1&&p.z>=20&&p.z<90&&fabsf(p.x)<p.z*.7f)++front;
        }
        assert(front>6&&kinds[2]>10);
        if(id>=3)assert(kinds[3]>15);
        for(int i=0;i<upper;i+=16){
            auto& o=summit[i];
            int nearby=GetProps(o.x,o.z,15,close.data(),int(close.size()));
            bool found=false;
            for(int j=0;j<nearby;j++)found|=!std::memcmp(&o,&close[j],sizeof o);
            assert(found);
        }
        printf("Summit 345m: trees %d stones %d spires %d seracs %d, in front %d, %.3f ms\n",kinds[0],kinds[1],kinds[2],kinds[3],front,elapsed);
        auto t=steady_clock::now();
        Grid(-128,m.length-315,.5f,513,samples.data());
        auto total=duration<double,std::milli>(steady_clock::now()-t).count();
        Grid(-32,m.length-315,.5f,129,samples.data());
        t=steady_clock::now();
        for(int shift=1;shift<=50;shift++)Grid(-32,m.length-315+8.f*shift,.5f,129,samples.data());
        auto moving=duration<double,std::milli>(steady_clock::now()-t).count()/50;
        printf("Near ring 129x129 shift 8 m: %.3f ms\n",moving);
        printf("%d: peak %.2f camp %.2f ascent %.2f max slope %.2f; cave center %.1f %.2f %.1f clearance %.2f vertices %d; forest %d/%d; %.2f ms/100k\n",id,m.summit,old,ascent,gradeMax,entrance[0],entrance[1],entrance[2],safe,n,trees,count,total*1e5/(513*513));
        fflush(stdout);
    }
}
