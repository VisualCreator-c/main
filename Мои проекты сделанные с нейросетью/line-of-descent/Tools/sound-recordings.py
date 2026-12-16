"""Run after downloading the two CC0 packs specified in sound-credits.md."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
import ctypes as ct
import wave
import numpy as np

HERE = Path(__file__).parent
DEST = HERE.parent / 'Unity' / 'Assets' / 'Resources'
RATE = 44100
class Info(ct.Structure):
    _fields_ = [('frames', ct.c_longlong)] + [(n, ct.c_int) for n in ('samplerate','channels','format','sections','seekable')]

def flac(path):
    dll = ct.CDLL(str(HERE / 'sound-temp' / 'pylibs' / '_soundfile_data' / 'libsndfile_x64.dll'))
    dll.sf_wchar_open.restype = ct.c_void_p
    info = Info()
    handle = ct.c_void_p(dll.sf_wchar_open(ct.c_wchar_p(str(path)), 0x10, ct.byref(info)))
    assert handle and info.samplerate == RATE
    vals = np.empty((info.frames, info.channels), np.float32)
    assert dll.sf_readf_float(handle, ct.c_void_p(vals.ctypes.data), ct.c_longlong(info.frames)) == info.frames
    dll.sf_close(handle)
    return vals.mean(axis=1)

def trim_and_normalise(name, data):
    # Crop at -37 dB from peak and retain the attack. Suppress DC and add end fades.
    data = data - np.mean(data)
    active = np.where(abs(data) > max(abs(data))*.014)[0]
    x = data[max(0, active[0]-400):active[-1]+2100]
    t = np.arange(len(x))/RATE
    x *= np.minimum(1, t/.006)*np.minimum(1, t[::-1]/.04)
    x /= max(abs(x))
    x = np.tanh(x*min(2., .21/np.std(x))) * .88
    with wave.open(str(DEST / ('snd'+name+'.wav')), 'wb') as f:
        f.setparams((1,2,RATE,len(x),'NONE','not compressed'))
        f.writeframes(np.int16(x*32767).tobytes())
    print(name,len(x)/RATE,max(abs(x)), np.std(x))

with ZipFile(HERE/'sound-hael.zip') as archive:
    for name,file in [('GruntA','3grunt3'),('GruntB','3grunt5'),('GruntC','3grunt6'),
                      ('YellA','3yell1'),('YellB','3yell9'),('Hurt','3yell8')]:
        with wave.open(BytesIO(archive.read('yelling sounds/'+file+'.wav'))) as w:
            assert w.getsampwidth()==2 and w.getframerate()==RATE
            vals = np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(float)
            trim_and_normalise(name, vals.reshape(-1,w.getnchannels()).mean(axis=1))

for i in range(1,5):
    path=HERE/'sound-temp'/'qubodup-snow_steps_dry'/f'snow_step_dry-0{i}.flac'
    trim_and_normalise('Step'+str(i), flac(path))

