"""V2.2 Foley. Run after sound-recordings.py and sound-design.py.
The continuous sounds wrap at a zero-crossing of the phase, including their
noise beds and irregular cylinder modulation. All samples are exported PCM.
"""
import runpy
from pathlib import Path
import wave
import numpy as np

src=runpy.run_path(str(Path(__file__).with_name('sound-design.py')))
globals().update({k:src[k] for k in ('RATE','DEST','band','grains','pi','tau','time','export','random')})

def wav(n):
    with wave.open(str(DEST/('snd'+n+'.wav'))) as w:
        x=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(float)
        return x/32768,w.getframerate()

steps=[wav('Step'+str(k)) for k in range(1,5)]
def snow(t,rate):
    # Alternate short windows from the CC0 dry snow recordings to create
    # a continuous granular slide. No repetitive heel or toe articulation.
    y=np.zeros(len(t))
    for i in range(round(t[-1]*rate)):
        x,sr=steps[i%4]
        n=random.integers(830,2770)
        idx=random.integers(500,len(x)//2)+np.arange(n)*sr/RATE*random.uniform(.64,1.42)
        sig=np.interp(idx,np.arange(len(x)),x)
        w=np.hanning(n)
        start=random.integers(0,len(t))
        y[(start+np.arange(n))%len(t)]+=w*(sig-np.mean(sig))*random.uniform(.54,1.22)
    return y/np.std(y)

def envelope(t,at=.01,release=.06,rise=.002):
    u=np.maximum(0,t-at)
    return np.exp(-u/release)*(1-np.exp(-u/rise))

def combustion(t,phase,power):
    # Twin exhaust impulses through tuned chambers and mechanical sidebands.
    jitter=band(t,2.4,1.8)*.04+band(t,22,10)*.012
    angle=phase+jitter
    pulse=lambda a: (.5+.5*np.cos(a))**15
    pulses=pulse(angle)+(.74+.085*band(t,4,3))*pulse(angle+3.06)
    delta=pulses-np.roll(pulses,round(.0028*RATE))
    snap=(.33*band(t,355,142)+.17*band(t,1170,680)+.08*band(t,3110,1180))
    lo=.19*np.sin(angle)+.25*np.sin(angle*2-.32)+.08*np.sin(angle*3+.4)
    y=.79*delta+lo+snap*(.31+pulses)*power
    y+=.074*band(t,137,69)+.07*band(t,693,236)*pulses
    return np.tanh(y*1.35)

def clank(t,at,level):
    body=band(t,126,56)+.6*band(t,528,314)
    edge=.65*band(t,2030,1500)+.34*np.sin(tau*883*t)+.18*np.sin(tau*1622*t)
    return level*(body*envelope(t,at,.036)+edge*envelope(t,at+.008,.017))

# RPM pitch in Unity is matched across these two layers at a 64 Hz crank.
t=time(5)
phi=tau*64*t+.48*np.sin(tau*3*t)+.11*np.sin(tau*14*t)
export('Motor',combustion(t,phi,1.24),.146,True)
t=time(6)
phi=tau*28*t+.74*np.sin(tau*2.5*t)+.34*np.sin(tau*(31/6)*t)
export('Idle',combustion(t,phi,.64),.13,True)
t=time(1.13)
freq=np.interp(t,[0,.09,.16,.26,.4,.46,.58,.67,.91,1.13],[0,6,9,7,10,9,24,44,31,28])
phi=np.cumsum(freq*tau/RATE)
turn=clank(t,.006,.42)+clank(t,.42,.18)
turn+=(.14*np.sin(29*phi)+.045*np.sin(58*phi)+.083*band(t,580,280))*envelope(t,.055,.72,.023)*np.clip((.57-t)*20,0,1)
turn+=combustion(t,phi,.89)*np.clip(1.15*(t-.073),0,.41)*np.clip((1.13-t)*2.8,0,1)
turn+=.29*band(t,67,31)*envelope(t,.535,.12)
export('Ignition',turn,.148)
t=time(.73)
phi=np.cumsum((32-32*np.clip(t*1.66,0,1))*tau/RATE)
export('EngineOff',combustion(t,phi,.53)*np.exp(-5*t)+clank(t,.27,.25)+clank(t,.43,.14),.101)
t=time(.42)
export('Shift',clank(t,.001,.5)+clank(t,.092,.35)+band(t,354,155)*envelope(t,.03,.067)*.23,.106)
t=time(7)
phase=51*tau*t+.11*band(t,8,2)
tracks=(.69+.38*np.sin(phase)+.27*np.cos(phase*2))*(band(t,118,71)+.31*band(t,1080,643))
export('Track',tracks+snow(t,46)*.54,.135,True)
t=time(.85)
export('Rattle',sum(clank(t,d,.86-d) for d in [.014,.048,.125,.203,.287,.456,.672]),.094)

t=time(8)
texture=snow(t,61)+.45*band(t,481,246)+.14*band(t,1640,832)
export('Glide',np.column_stack([texture+.44*snow(t,35) for _ in range(2)]),.137,True)
texture=snow(t,85)*.45+band(t,142,58)*.76+.25*band(t,3680,2010)
export('Powder',np.column_stack([texture+.31*snow(t,26) for _ in range(2)]),.137,True)
t=time(6)
v=.42+grains(t,48,.0006,.013)+.16*np.sin(tau*93*t)
export('Edge',v*(band(t,545,137)+.74*band(t,1735,1000)+.5*band(t,3210,810))+.52*snow(t,33),.13,True)
t=time(.84)
debris=snow(t,68)*envelope(t,.049,.12,.028)
impact=band(t,68,31)*envelope(t,0,.098)*1.13+band(t,394,214)*envelope(t,.004,.052)*.59
export('Impact',impact+debris+.16*clank(t,.108,1),.115)
t=time(.58)
spray=snow(t,62)*envelope(t,0,.118,.008)
export('Touchdown',spray+band(t,107,49)*envelope(t,0,.096)*.92,.133)
t=time(.48)
plant=1.37*snow(t,90)*envelope(t,.005,.077)
plant+=band(t,607,354)*envelope(t,.002,.025)+.42*np.sin(tau*t*781)*envelope(t,0,.04)
export('Pole',plant+.43*np.roll(plant,1060),.097)
t=time(.86)
export('Swish',(.65*band(t,415,291)+.28*band(t,2192,1200)+snow(t,32)*.65)*envelope(t,.0,.165,.047),.111)
