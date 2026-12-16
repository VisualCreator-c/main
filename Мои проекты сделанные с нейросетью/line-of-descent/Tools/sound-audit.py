"""Offline test of source PCM and nominal simultaneous gains. No device I/O."""
import numpy as np
import wave
from pathlib import Path
src=Path(__file__).parent.parent/'Unity'/'Assets'/'Resources'
rate=24000
clips={}
for path in src.glob('snd*.wav'):
    with wave.open(str(path)) as f:
        assert f.getsampwidth()==2
        a=np.frombuffer(f.readframes(f.getnframes()),dtype='<i2').astype(np.float32).reshape(-1,f.getnchannels())/32768
        assert .05 < np.std(a) < .24 and np.max(np.abs(a))<.96
        clips[path.stem[3:]]=(a,f.getframerate())
import re
script=(src.parent/'AlpineAudio.cs').read_text(encoding="utf-8-sig")
loaded=set(re.findall(r'Clip\("([A-Za-z0-9]+)"\)',script))
loaded.update(re.findall(r'Source\("([A-Za-z0-9]+)", true\)',script))
assert loaded==set(clips),loaded.symmetric_difference(set(clips))
print(len(clips),'clips OK')
def test(speed,gear,mat):
    mix=np.zeros((rate*17,2))
    t=np.arange(len(mix))/rate
    def add(name,gain,pitch=1,start=0,repeat=True):
        a,r=clips[name]
        it=np.int64((t-start)*r*pitch)
        good=(it>=0)
        if not repeat:
            good &= (it<len(a))
        mix[good]+=gain*a[it[good]%len(a)]
    v=min(1.,speed/34)
    p=(.74+v*.69)*(.82 if gear==2 else 1)
    crisp=1 if mat==3 else .065 if mat==1 else .28
    add('Summit',.31)
    add('Rush',.41*v,.69+.76*v)
    add('Wind',.23+.25*v,.9+v*.29)
    contact=.43 if gear==3 else 1
    add('Glide',contact*(.14 if mat==1 else .255),p)
    add('Powder',.29 if mat==1 else .069,p*.87)
    add('Edge',(.045+.17*crisp+.18+.066+.055)*contact,p*(.7+crisp*.65))
    add('Granular',.29 if mat==4 else .145 if gear==3 else .064,p*.86)
    if gear==3:
        add('Motor',.429,132/64)
        add('Track',.278,.51+.038*speed)
        add('Shift',.28,1.06,1.3,False)
    for i in range(5):
        add('Impact',.49,.97,i*3.35,False)
        add('Rattle',.37,1,i*3.35,False)
        if gear!=3:
            add(['GruntA','GruntB','GruntC','Hurt','YellA'][i],.4,1,i*3.35,False)
            add('Swish',.28,1,i*3.35+.93,False)
    peak=np.max(np.abs(mix))
    print('gear',gear,'speed',speed,'mat',mat,'RMS',round(np.std(mix),4),'peak',round(peak,4))
    assert peak<1
for gear in [1,2,3]:
    for mat in [1,3,4]:
        test(34,gear,mat)

