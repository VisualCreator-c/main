"""Original procedural score and Foley for Линия спуска. Python 3.11, Numpy 1.26."""
from pathlib import Path
import numpy as np
import wave
import sys
import math
RATE = 24000
DEST = Path(__file__).parent.parent / 'Unity' / 'Assets' / 'Resources'
random = np.random.default_rng(20261213)
pi = np.pi
tau = 2*pi

def time(sec):
    return np.arange(round(sec*RATE))/RATE

def export(name, data, rms=.13, loop=False):
    a = np.array(data)
    if a.ndim == 1: a=a[:,None]
    a -= a.mean(axis=0)
    if not loop:
        a[:48]*=np.linspace(0,1,48)[:,None]
        a[-490:]*=np.linspace(1,0,490)[:,None]
    a*=rms/max(1e-8,np.std(a))
    a=.92*np.tanh(a/.92)
    assert np.isfinite(a).all() and np.max(np.abs(a))<.921
    print(name, 'sec', round(len(a)/RATE,2), 'peak', round(np.max(abs(a)),3), 'RMS', round(np.std(a),3), flush=True)
    with wave.open(str(DEST / ('snd'+name+'.wav')),'wb') as out:
        out.setparams((a.shape[1],2,RATE,len(a),'NONE','not compressed'))
        out.writeframes(np.int16(32767*a).tobytes())

def band(t,hz,bandwidth,order=2):
    # Circular, band-limited noise for smooth loop boundaries.
    freq=np.fft.rfftfreq(len(t),1/RATE)
    response = 1/(1+abs((freq-hz)/bandwidth)**order)
    response[0]=0
    sig=np.fft.irfft(np.fft.rfft(random.standard_normal(len(t)))*response,n=len(t))
    return sig / sig.std()

def wave_train(t,cycles):
    return np.sin(t*cycles*tau*RATE/len(t))

def grains(t,rate,rise,release):
    pulse=random.random(len(t)) < rate/RATE
    env=(1-np.exp(-t/rise))*np.exp(-t/release)
    return np.fft.irfft(np.fft.rfft(pulse*random.uniform(.2,1,len(t)))*np.fft.rfft(env), n=len(t))

def effects():
    # A distant gust bed, two resonant wind bands, and racing air past the helmet.
    t=time(16)
    gust=.76+.21*wave_train(t,3)+.12*wave_train(t,5)+.07*wave_train(t,11)
    distant=band(t,120,125)*.46+band(t,630,360)*.23
    howl=band(t,334,14)*.23+band(t,489,23)*.19
    def air():
        turbulence=band(t,72,49)*.37+band(t,230,210)*.19+band(t,1520,990)*.13
        return (distant+turbulence+howl*gust**4)*gust
    export("Wind",np.column_stack((air(),air())),.15,True)
    t=time(9)
    blast=(.87+.09*wave_train(t,11)+.04*wave_train(t,22))*band(t,77,52)
    def fast():
        return blast + band(t,185,101)*.64+band(t,540,53)*.21+band(t,2580,1470)*.20
    export("Rush",np.column_stack((fast(),fast())),.16,True)
    t=time(6)
    spray=.68+grains(t,75,.002,.013)*.38
    grit=.57*band(t,1010,690)+.44*band(t,3900,1080)+.41*band(t,248,112)
    export("Glide",grit*spray,.14,True)
    edge=.65*band(t,2150,1540)+.40*band(t,517,87)+.19*band(t,2800,34)
    chatter=.66+grains(t,33,.0008,.019)*1.25+.15*wave_train(t,488)
    export("Edge",edge*chatter,.13,True)
    t=time(7)
    crunch=(.35+grains(t,90,.0005,.008))*(.5*band(t,80,54)+band(t,785,655)+band(t,2000,1100))
    export("Granular",crunch,.15,True)
    # The snowmobile is modelled as a two-pulse, lightly detuned engine.
    t=time(4)
    ph=tau*58*t+.21*wave_train(t,11)+.71*wave_train(t,5)+.097*wave_train(t,57)
    tone=sum(np.sin(ph*k+.27*k*k)*amp for k,amp in enumerate([0,.7,1,.46,.39,.2,.26,.23,.112,.115,.091,.063,.062,.047]))
    firing=(.52+.48*np.cos(2*ph))**3
    engine = tone*(.83+.09*wave_train(t,25)) + firing*band(t,510,420)*.69
    engine += .23*band(t,165,84) + .053*band(t,2200,1090)
    export("Motor",engine,.16,True)
    t=time(13)
    hearth=(.4*band(t,134,100)+.11*band(t,1850,1480))*(.89+.19*wave_train(t,7))
    wood=grains(t,20,.00032,.008)*band(t,1100,790)
    pop=grains(t,4,.0002,.028)*band(t,2453,1680)
    export("Stove",hearth+wood*.97+pop*.61,.14,True)
    t=time(.72)
    impact=band(t,69,39)*np.exp(-12*t)*1.7 + np.sin(tau*(93*t-106*t*t))*np.exp(-21*t)*1.24
    impact+=band(t,1490,1100)*np.exp(-23*t)*.72+band(t,470,235)*np.exp(-10*t)*.74
    export("Impact",impact)
    t=time(.52)
    whoosh=band(t,666,604)*np.exp(-65*(t-.135)**2)+band(t,120,79)*np.exp(-60*(t-.19)**2)
    export("Turn",whoosh)
    t=time(.36)
    click=band(t,1990,1210)*(np.exp(-138*t)+.64*np.exp(-124*abs(t-.078)))
    pole=band(t,516,286)*np.exp(-45*t)+.37*np.sin(tau*615*t)*np.exp(-45*t)+band(t,1950,1420)*np.exp(-60*t)
    export("Pole",pole,.12)
    export("Clip",click+.3*np.sin(tau*1243*t)*np.exp(-52*t),.088)
    export("Click",np.sin(tau*815*t)*np.exp(-21*t)+.35*np.sin(tau*1222*t)*np.exp(-16*t),.103)
    t=time(1.59)
    cup=.43*np.sin(tau*1601*t)*np.exp(-13*t)+.25*np.sin(tau*2535*t)*np.exp(-17*t)
    water=.115*band(t,880,380)*np.exp(-8*(t-.56)**2)
    for i in range(56):
        u=np.maximum(0,t-random.uniform(.1,.94))
        f=random.uniform(290,940)
        water+=.20*np.sin(tau*f*(u+6*u*u))*np.exp(-74*u)
    export("Tea",cup+water,.135)
    t=time(.61)
    latch=np.sin(tau*381*t)*np.exp(-15*t) + .87*band(t,218,175)*np.exp(-32*t)
    export("Latch",latch+band(t,960,460)*np.exp(-95*(t-.21)**2)*.37,.115)

def score():
    # Original 48-bar, 4/4 instrumental. Bass and felt piano lead into a
    # contrapuntal guitar/celesta line, with two distinct rhythmic sections.
    beat=2/3
    measures=48
    count=round(RATE*beat*4*measures)
    out=np.zeros((count,2),dtype=np.float32)
    def place(x,start,gain,pan):
        i=round(start*RATE*beat)%count
        lvl=np.array([np.sqrt(.5-.5*pan),np.sqrt(.5+.5*pan)])*gain
        end=min(len(x),count-i)
        out[i:i+end]+=x[:end,None]*lvl
        if end<len(x):
            out[:len(x)-end]+=x[end:,None]*lvl
    def note(midi,at,level,voice,pan):
        hz=440*2**((midi-69)/12)
        length={'pad':5.3,'piano':3.5,'bass':2.8,'pluck':1.76,'bell':2.86}[voice]
        t=time(length)
        ph=tau*t*hz
        if voice=='pad':
            attack=1-np.exp(-t*1.72)
            env=attack*np.exp(-.32*t)*np.minimum(1,np.maximum(0,(length-t)/2))**2
            s=(np.sin(ph*1.001)+np.sin(ph*.998)+.3*np.sin(ph*2.001)+.095*np.sin(ph*3.003))/2
        if voice=='piano':
            env=(1-np.exp(-t*130))*np.exp(-1.37*t)
            s=np.sin(ph)+.39*np.sin(ph*2.00064)*np.exp(-1.11*t)+.25*np.sin(ph*3.0018)*np.exp(-2.31*t)
            s+=.088*np.sin(ph*5.004)*np.exp(-3.13*t)+.48*np.sin(ph*1.003)
            s+=.056*random.normal(size=len(t))*np.exp(-135*t)
        if voice=='bass':
            env=(1-np.exp(-t*22))*np.exp(-.69*t)
            s=np.sin(ph)+.24*np.sin(2*ph)+.064*np.sin(3*ph)
        if voice=='pluck':
            env=(1-np.exp(-t*257))*np.exp(-3.26*t)
            s=np.sin(ph+.41*np.sin(ph*2.016)*np.exp(-8*t))+.29*np.sin(ph*2.001)
        if voice=='bell':
            env=(1-np.exp(-t*104))*np.exp(-1.88*t)
            s=np.sin(ph)+.56*np.sin(ph*2.004)*np.exp(-1.6*t)+.095*np.sin(ph*4.137)*np.exp(-1.29*t)
        x=s*env*np.clip((length-t)*5,0,1)
        place(x,at,level,pan)
    # Bass, close piano voicing and high colour tone.
    chords=[(38,54,57,61,64),(35,50,54,57,61),(31,47,50,57,62),(33,49,52,59,61),
            (40,52,55,59,62),(42,52,57,61,66),(31,50,54,59,62),(33,52,57,62,64)]
    form=[
        [0,1,2,7,0,5,6,3],
        [1,5,2,0,4,1,6,7],
        [2,0,1,3,2,4,6,7],
        [0,1,2,7,0,5,6,3],
        [1,2,5,3,4,0,6,7],
        [6,7,0,5,2,4,6,7]]
    motifs=[
        [(0,69),(1.5,73),(2,76),(3.5,74),(4.5,73),(6,69),(7,66),(8.5,71),(10,74),(11.5,73),(13,69)],
        [(0,66),(1,69),(2.5,71),(3,73),(4.5,76),(6,73),(8,71),(9,69),(10,66),(11.5,64),(13.5,69)],
        [(0,74),(.5,76),(2,78),(3.5,76),(5,74),(6,71),(7.5,73),(8,69),(10.5,66),(12,64),(14,61)],
        [(0,71),(1.5,74),(2.5,69),(3,66),(4,73),(6,76),(7.5,78),(8.5,76),(9.5,74),(11,69),(13,73),(14,71)]]
    for bar in range(measures):
        section=bar//8
        chord=chords[form[section][bar%8]]
        start=bar*4
        note(chord[0],start,.47,'bass',0)
        if bar%2==1 and section in (1,2,3,4):
            note(chord[0]+7,start+3,.17,'bass',.05)
        for j,key in enumerate(chord[1:]):
            note(key,start+.034*j,.22-.028*j,'piano',-.35+.21*j)
            note(key,start,.124,'pad',(-1 if j%2 else 1)*.52)
        if section in (1,2,3,4):
            pattern=[1,3,4,3,2,3,4,2] if bar%2==0 else [2,3,4,1,3,4,3,2]
            for j,idx in enumerate(pattern):
                if section==3 and j%2:continue
                note(chord[idx]+12,start+j*.5+.013,.10*(1 if j%2==0 else .7),'pluck',.41 if j%2 else -.4)
        if bar%4==0 and 4<=bar<44:
            for offset,key in motifs[(bar//4)%4]:
                note(key,start+offset,.249,'piano',-.1)
                if section in (2,4): note(key+12,start+offset+.014,.049,'bell',.26)
        if section in (2,3,4):
            for hit in [0,2.5]:
                t=time(.39)
                x=np.sin(tau*(55*t+1.83*(1-np.exp(-38*t))))*np.exp(-12*t)
                place(x,start+hit,.40,0)
            for hit in [1,3]:
                t=time(.29)
                x=(.32*np.sin(tau*198*t)+band(t,740,622)*.65+band(t,5600,2450)*.29)*np.exp(-24*t)
                place(x,start+hit,.127,.21)
            for hit in [.5,1.5,2.5,3.5]:
                t=time(.22)
                place(band(t,6870,1320)*np.exp(-41*t),start+hit,.036,-.32)
    dry=out.copy()
    for seconds,gain in [(.031,.102),(.071,.088),(.126,.082),(.201,.071),(.5,.131),(.75,.11),(1.0,.085),(1.5,.047)]:
        out+=np.roll(dry[:,::-1],round(seconds*RATE),axis=0)*gain
    export("Summit",out,.15,True)
if __name__=='__main__':
    effects()
    if '--effects-only' not in sys.argv: score()

