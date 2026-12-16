package main

import (
	"runtime"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"
)

var cleaningSound sweepPlayer

var (
	winmm         = syscall.NewLazyDLL("winmm.dll")
	openWave      = winmm.NewProc("waveOutOpen")
	prepareWave   = winmm.NewProc("waveOutPrepareHeader")
	writeWave     = winmm.NewProc("waveOutWrite")
	resetWave     = winmm.NewProc("waveOutReset")
	unprepareWave = winmm.NewProc("waveOutUnprepareHeader")
	closeWave     = winmm.NewProc("waveOutClose")
)

const sweepChunkFrames = sweepRate / 50
const waveDone = 1

type waveFormat struct {
	format, channels     uint16
	rate, bytesPerSecond uint32
	align, bits, extra   uint16
}

type waveHeader struct {
	data            uintptr
	bytes, recorded uint32
	user            uintptr
	flags, loops    uint32
	next, reserved  uintptr
}

type waveChunk struct {
	header           waveHeader
	samples          [sweepChunkFrames]int16
	prepared, queued bool
}

type waveDevice struct {
	handle uintptr
	chunks [3]*waveChunk
	pinned runtime.Pinner
	// Keep live buffers if a failing driver refuses to release them.
	orphaned bool
}

var unreleasedWave atomic.Pointer[waveDevice]

func newWaveDevice() *waveDevice {
	if unreleasedWave.Load() != nil {
		return nil
	}
	format := waveFormat{format: 1, channels: 1, rate: sweepRate, bytesPerSecond: 2 * sweepRate, align: 2, bits: 16}
	d := new(waveDevice)
	ok, _, _ := openWave.Call(uintptr(unsafe.Pointer(&d.handle)), uintptr(^uint32(0)), uintptr(unsafe.Pointer(&format)), 0, 0, 0)
	if ok != 0 {
		return nil
	}
	for i := range d.chunks {
		c := new(waveChunk)
		d.chunks[i] = c
		d.pinned.Pin(c)
		c.header.data = uintptr(unsafe.Pointer(&c.samples[0]))
		c.header.bytes = uint32(2 * len(c.samples))
		ok, _, _ = prepareWave.Call(d.handle, uintptr(unsafe.Pointer(&c.header)), unsafe.Sizeof(c.header))
		if ok != 0 {
			d.close()
			return nil
		}
		c.prepared = true
	}
	return d
}

func (d *waveDevice) close() {
	if d == nil {
		return
	}
	resetWave.Call(d.handle)
	for _, c := range d.chunks {
		if c == nil || !c.prepared {
			continue
		}
		result, _, _ := unprepareWave.Call(d.handle, uintptr(unsafe.Pointer(&c.header)), unsafe.Sizeof(c.header))
		if result != 0 {
			d.orphaned = true
		}
	}
	result, _, _ := closeWave.Call(d.handle)
	if result != 0 {
		d.orphaned = true
	}
	if d.orphaned {
		unreleasedWave.Store(d)
		return
	}
	d.pinned.Unpin()
}

type sweepPlayer struct {
	target                    atomic.Uint32
	heartbeat                 atomic.Int64
	quit, done                chan struct{}
	previewUntil, lastContact time.Time
	amount                    float64
	effectTarget              atomic.Uint32
	effects                   chan sceneSound
	lastEffect                [soundCount]time.Time
}

func (p *sweepPlayer) preview(now time.Time) {
	p.previewUntil = now.Add(1250 * time.Millisecond)
	p.update(0, false, now)
}

func (p *sweepPlayer) update(removed float64, moving bool, now time.Time) {
	if removed > 0 && moving {
		p.lastContact = now
		p.amount = removed
	}
	preview := now.Before(p.previewUntil)
	gain := sweepGain(cfg.SweepVolume, cfg.SweepAudio, preview, moving, now.Sub(p.lastContact).Seconds(), p.amount)
	p.target.Store(uint32(gain*65535) | uint32(cfg.SweepTone)<<16)
	p.heartbeat.Store(now.UnixNano())
	volume := 0
	if cfg.SceneAudio {
		volume = cfg.SceneVolume
	}
	p.effectTarget.Store(uint32(volume))
	if gain > 0 {
		p.start()
	}
}

func (p *sweepPlayer) stop() {
	p.target.Store(0)
	if p.quit == nil {
		return
	}
	close(p.quit)
	select {
	case <-p.done:
	case <-time.After(250 * time.Millisecond):
	}
	p.quit, p.done = nil, nil
}

func (p *sweepPlayer) start() {
	if p.quit != nil {
		return
	}
	p.quit, p.done = make(chan struct{}), make(chan struct{})
	p.effects = make(chan sceneSound, 32)
	go p.run(p.quit, p.done, p.effects)
}

func (p *sweepPlayer) effect(kind sceneSound, now time.Time) {
	if !cfg.SceneAudio || cfg.SceneVolume == 0 || kind >= soundCount {
		return
	}
	if (kind == soundStar || kind == soundWind) && !cfg.AmbientAudio {
		return
	}
	delay := 78 * time.Millisecond
	if kind == soundStar || kind == soundWind {
		delay = 900 * time.Millisecond
	}
	if now.Sub(p.lastEffect[kind]) < delay {
		return
	}
	p.start()
	p.effectTarget.Store(uint32(cfg.SceneVolume))
	select {
	case p.effects <- kind:
		p.lastEffect[kind] = now
	default:
	}
}

type shortVoice struct {
	samples  []int16
	position int
}

func (p *sweepPlayer) run(quit <-chan struct{}, done chan<- struct{}, events <-chan sceneSound) {
	defer close(done)
	var d *waveDevice
	defer func() { d.close() }()
	ticker := time.NewTicker(7 * time.Millisecond)
	defer ticker.Stop()
	var voice sweepVoice
	var short []shortVoice
	var clips [soundCount][3][]int16
	var sequence int
	effectLevel := 0.0
	var retry, lastActive time.Time
	for {
		select {
		case <-quit:
			return
		case kind := <-events:
			i := sequence % 3
			sequence++
			if clips[kind][i] == nil {
				clips[kind][i] = synthSceneSound(kind, i)
			}
			if len(short) < 10 {
				short = append(short, shortVoice{samples: clips[kind][i]})
			}
		case now := <-ticker.C:
			cmd := p.target.Load()
			gain, tone := float64(cmd&65535)/65535, int(cmd>>16)
			if now.UnixNano()-p.heartbeat.Load() > int64(160*time.Millisecond) {
				gain = 0
			}
			if gain > 0 || len(short) > 0 {
				lastActive = now
			}
			if d == nil {
				if (gain == 0 && len(short) == 0) || now.Before(retry) {
					continue
				}
				d = newWaveDevice()
				if d == nil {
					retry = now.Add(2 * time.Second)
					continue
				}
			}
			if now.Sub(lastActive) > 450*time.Millisecond {
				d.close()
				d = nil
				voice = sweepVoice{}
				continue
			}
			for _, c := range d.chunks {
				if c.queued && atomic.LoadUint32(&c.header.flags)&waveDone == 0 {
					continue
				}
				voice.render(c.samples[:], gain, tone)
				level := float64(p.effectTarget.Load()) / 100
				for j, sample := range c.samples {
					effectLevel += (level - effectLevel) * .00086
					v := float64(sample)
					for k := range short {
						s := &short[k]
						if s.position < len(s.samples) {
							v += float64(s.samples[s.position]) * effectLevel
							s.position++
						}
					}
					c.samples[j] = int16(max(-29000, min(29000, v)))
				}
				queue := short[:0]
				for _, s := range short {
					if s.position < len(s.samples) {
						queue = append(queue, s)
					}
				}
				short = queue
				result, _, _ := writeWave.Call(d.handle, uintptr(unsafe.Pointer(&c.header)), unsafe.Sizeof(c.header))
				if result != 0 {
					d.close()
					d = nil
					retry = now.Add(time.Second)
					break
				}
				c.queued = true
			}
		}
	}
}
