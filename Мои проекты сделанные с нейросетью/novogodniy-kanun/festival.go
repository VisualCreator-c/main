package main

import (
	"math"
	"math/rand"
)

type rocket struct {
	at, speed  vector
	wait, fuse float64
	tint       uint32
}
type fireSpark struct {
	at, speed      vector
	life, duration float64
	tint           uint32
}
type shootingStar struct {
	at, speed           vector
	remaining, duration float64
}

type festival struct {
	rockets               []rocket
	sparks                []fireSpark
	star                  shootingStar
	starWait              float64
	burstSound, starSound bool
}

var saluteColors = [...]uint32{0xffbf77, 0xa6ffdf, 0xe9b3ff, 0xff8dae, 0xc4e6ff}

func (f *festival) launch(w, h int, size int) {
	if w <= 0 || h <= 0 {
		return
	}
	f.rockets = f.rockets[:0]
	f.sparks = f.sparks[:0]
	height := float64(h)
	for i := 0; i < 3+size/45; i++ {
		x := float64(w) * (.18 + .64*rand.Float64())
		y := height * (.84 + .05*rand.Float64())
		vy := height * (.50 + .26*rand.Float64())
		tint := saluteColors[i%len(saluteColors)]
		f.rockets = append(f.rockets, rocket{at: vector{x, y}, speed: vector{float64(w) * (.07*rand.Float64() - .035), -vy},
			wait: float64(i) * .31, fuse: .77 + .24*rand.Float64(), tint: tint})
	}
}

func (f *festival) tick(dt float64, w, h int, stars bool, size int) {
	if w < 1 || h < 1 {
		return
	}
	dt = min(.10, max(0, dt))
	f.burstSound, f.starSound = false, false
	if !stars {
		f.star = shootingStar{}
		f.starWait = 0
	} else {
		f.advanceStar(dt, w, h)
	}
	scale := max(.6, min(1.75, float64(h)/730))
	sparks := f.sparks[:0]
	for _, p := range f.sparks {
		p.life -= dt
		if p.life <= 0 {
			continue
		}
		p.at.x += p.speed.x * dt
		p.at.y += p.speed.y*dt + .5*140*scale*dt*dt
		p.speed.y += 140 * scale * dt
		air := math.Exp(-1.65 * dt)
		p.speed.x *= air
		p.speed.y *= air
		sparks = append(sparks, p)
	}
	f.sparks = sparks
	rockets := f.rockets[:0]
	for _, r := range f.rockets {
		if r.wait > 0 {
			r.wait -= dt
			rockets = append(rockets, r)
			continue
		}
		r.at.x += r.speed.x * dt
		r.at.y += r.speed.y * dt
		r.speed.y += 95 * scale * dt
		r.fuse -= dt
		if r.fuse <= 0 || r.at.y < float64(h)*.10 {
			f.burst(r, scale, size)
			f.burstSound = true
			continue
		}
		rockets = append(rockets, r)
	}
	f.rockets = rockets
}

func (f *festival) burst(r rocket, scale float64, size int) {
	n := min(360-len(f.sparks), 24+size/2)
	spin := rand.Float64() * math.Pi
	for i := 0; i < n; i++ {
		angle := spin + float64(i)*math.Pi*2/float64(n)
		speed := scale * (52 + float64(size)*1.70) * (0.53 + rand.Float64()*.54)
		life := .64 + rand.Float64()*1.08
		tint := r.tint
		if i%7 == 0 {
			tint = 0xffffd8
		}
		f.sparks = append(f.sparks, fireSpark{at: r.at, speed: vector{speed * math.Cos(angle), speed * math.Sin(angle)}, life: life, duration: life, tint: tint})
	}
}

func (f *festival) advanceStar(dt float64, w, h int) {
	s := &f.star
	if s.remaining > 0 {
		s.at.x += s.speed.x * dt
		s.at.y += s.speed.y * dt
		s.remaining = max(0, s.remaining-dt)
		return
	}
	if f.starWait == 0 {
		f.starWait = 2.2 + rand.Float64()*3.5
	}
	f.starWait -= dt
	if f.starWait > 0 {
		return
	}
	short := float64(min(w, h))
	t := 1.00 + rand.Float64()*.47
	*s = shootingStar{
		at:    vector{float64(w) * (.12 + rand.Float64()*.41), float64(h) * (.05 + rand.Float64()*.16)},
		speed: vector{short * .46, short * (.105 + rand.Float64()*.09)}, remaining: t, duration: t,
	}
	f.starWait = 4.7 + rand.Float64()*6.4
	f.starSound = true
}

func (f *festival) draw(plot func(x, y float64, tint uint32, alpha int)) {
	for _, r := range f.rockets {
		if r.wait > 0 {
			continue
		}
		for n := 0; n < 14; n++ {
			t := float64(n) * .0062
			plot(r.at.x-r.speed.x*t, r.at.y-r.speed.y*t, r.tint, int(244*(1-float64(n)/14)))
		}
	}
	for i, p := range f.sparks {
		a := min(1, p.life*1.45) * min(1, (p.duration-p.life)*12)
		if i%4 == 0 {
			a *= .73 + .27*math.Sin(p.life*34)
		}
		for n := 0; n < 5; n++ {
			t := float64(n) * .0135
			plot(p.at.x-p.speed.x*t, p.at.y-p.speed.y*t, p.tint, int(255*a*(1-float64(n)/5)))
		}
	}
	if s := f.star; s.remaining > 0 {
		a := min(1, s.remaining*3.6) * min(1, (s.duration-s.remaining)*5.8)
		for n := 0; n < 36; n++ {
			t := float64(n) * .0047
			plot(s.at.x-s.speed.x*t, s.at.y-s.speed.y*t, 0xdcf5ff, int(251*a*(1-float64(n)/36)))
		}
		plot(s.at.x, s.at.y, 0xffffff, int(255*a))
	}
}
