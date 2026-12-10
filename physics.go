package main

import (
	"math"
	"math/rand"
)

const snowCell = 10

type flake struct {
	x, y, depth, phase float64
	pushX, pushY       float64
	objectCooldown     float64
	driftX             float64
}
type snowBreeze struct {
	x, y, radius, strength float64
	active                 bool
}
type ledge struct {
	left, right, y int
	owner          uintptr
}
type snowbank struct {
	edge        ledge
	height      []float64
	limit, gain float64
}
type snowfall struct {
	flakes, spray          []flake
	elapsed, sprayCooldown float64
	banks                  [2]snowbank
	obstacles              [5]ledge
	eraser                 eraseStroke
	cleaned                float64
}

func (b *snowbank) place(edge ledge) {
	if edge == b.edge {
		return
	}
	if edge.right <= edge.left {
		b.edge = edge
		b.height = nil
		return
	}
	n := (edge.right - edge.left + snowCell - 1) / snowCell
	if n != len(b.height) {
		b.height = make([]float64, n)
	}
	if b.edge.right-b.edge.left != edge.right-edge.left || b.edge.owner != edge.owner {
		clear(b.height)
	}
	b.edge = edge
}

func (b snowbank) column(x float64) int {
	if x < float64(b.edge.left) || x >= float64(b.edge.right) || len(b.height) == 0 {
		return -1
	}
	return min(len(b.height)-1, int(x-float64(b.edge.left))/snowCell)
}

func (b *snowbank) settle(f flake, oldY float64, limit float64) bool {
	i := b.column(f.x)
	if i < 0 {
		return false
	}
	surface := float64(b.edge.y) - b.level(int(f.x))
	if f.y < surface || oldY > surface || f.y < oldY {
		return false
	}
	gain := (.85 + f.depth*1.78) * b.gain
	b.height[i] = min(limit, b.height[i]+gain)
	if i > 0 {
		b.height[i-1] = min(limit, b.height[i-1]+gain*.35)
	}
	if i+1 < len(b.height) {
		b.height[i+1] = min(limit, b.height[i+1]+gain*.35)
	}
	return true
}
func (b snowbank) level(x int) float64 {
	i := b.column(float64(x))
	if i < 0 {
		return 0
	}
	p := float64(x-b.edge.left)/snowCell - .5
	left := clamp(int(math.Floor(p)), 0, len(b.height)-1)
	right := clamp(int(math.Floor(p))+1, 0, len(b.height)-1)
	f := p - math.Floor(p)
	return b.height[left]*(1-f) + b.height[right]*f
}

func (s *snowfall) step(dt float64, w, h, count int, cfg settings, breeze snowBreeze) []flake {
	return s.stepOn(dt, w, h, count, cfg, breeze, [2]ledge{})
}

func (s *snowfall) stepOn(dt float64, w, h, count int, cfg settings, breeze snowBreeze, edges [2]ledge) []flake {
	s.cleaned = 0
	for len(s.flakes) < count {
		s.flakes = append(s.flakes, flake{x: rand.Float64() * float64(w), y: rand.Float64() * float64(h), depth: rand.Float64(), phase: rand.Float64() * 2 * math.Pi})
	}
	if !cfg.CollectSnow || cfg.Drift == 0 {
		edges = [2]ledge{}
	}
	for i := range s.banks {
		b := &s.banks[i]
		b.place(edges[i])
		b.limit = 3 + float64(cfg.Drift)*.32
		b.gain = .66 + float64(cfg.FillSpeed)*.0085
		if i == 0 && cfg.DeepSnow {
			b.limit += float64(h) * float64(cfg.Drift) * .0079
			b.gain *= 2.7
		}
	}
	dt = max(0, min(.10, dt))
	steps := max(1, int(math.Ceil(dt*60)))
	interval := dt / float64(steps)
	particles := s.flakes[:count]
	for range steps {
		s.integrate(interval, w, h, particles, cfg, breeze)
	}
	return particles
}

func (s *snowfall) integrate(dt float64, w, h int, particles []flake, cfg settings, breeze snowBreeze) {
	s.elapsed += dt
	s.sprayCooldown = max(0, s.sprayCooldown-dt)
	s.weatherBanks(dt, cfg, breeze)
	damping := math.Exp(-4.3 * dt)
	for i := range particles {
		f := &particles[i]
		oldX, oldY := f.x, f.y
		f.pushX *= damping
		f.pushY *= damping
		if breeze.active && breeze.radius > 0 {
			dx, dy := f.x-breeze.x, f.y-breeze.y
			squared := dx*dx + dy*dy
			if squared < breeze.radius*breeze.radius {
				distance := max(1, math.Sqrt(squared))
				falloff := 1 - distance/breeze.radius
				force := breeze.strength * falloff * falloff * dt / (.64 + f.depth*.66)
				f.pushX += force * dx / distance
				f.pushY += force * dy / distance
			}
		}
		swirl := math.Sin(s.elapsed*.94+f.phase+f.y*.009)*.70 + math.Cos(s.elapsed*2.6+f.phase*1.2+f.x*.007)*.30
		gust := math.Sin(s.elapsed*.49+f.y*.004) * float64(cfg.Turbulence) * .13
		targetWind := (float64(cfg.Wind-50)*1.85 + swirl*float64(cfg.Turbulence)*.78 + gust) * (.55 + f.depth)
		f.driftX += (targetWind - f.driftX) * min(1, dt*(2.0+f.depth))
		terminal := (16 + float64(cfg.Speed)*1.5) * (.55 + float64(cfg.Gravity)*.011)
		f.x += (f.pushX + f.driftX) * dt
		fallSpeed := terminal * (.28 + f.depth*.83)
		lift := math.Sin(f.phase+s.elapsed*1.4) * float64(cfg.Turbulence) * .066 * (1 - f.depth)
		f.y += (f.pushY + fallSpeed + lift) * dt
		f.objectCooldown = max(0, f.objectCooldown-dt)
		if cfg.FlakeBounce && f.objectCooldown == 0 && f.y > oldY {
			if y, found := firstCollision(s.obstacles, oldX, oldY, f.x, f.y); found {
				impact := max(0, f.pushY+fallSpeed+lift)
				rebound := min(65, 13+impact*(.24+.11*f.depth))
				f.y = y - .45
				f.pushY = -fallSpeed - lift - rebound
				f.pushX += 23 * math.Sin(f.phase)
				f.objectCooldown = .39
			}
		}
		erased := s.eraser.hits(f.x, f.y)
		deposited := false
		if erased {
			s.cleaned += .24 + f.depth*.3
		} else {
			for i := len(s.banks) - 1; i >= 0; i-- {
				if s.banks[i].settle(*f, oldY, s.banks[i].limit) {
					if rand.Float64() < .16 {
						s.kick(f.x, f.y, 1)
					}
					deposited = true
					break
				}
			}
		}
		if deposited || erased || f.y > float64(h+10) || f.y < -160 {
			f.x, f.y = rand.Float64()*float64(w), -9-rand.Float64()*18
			f.pushX, f.pushY, f.objectCooldown = 0, 0, 0
		}
		if f.x < -24 {
			f.x = float64(w + 8)
		}
		if f.x > float64(w+24) {
			f.x = -8
		}
	}
	visible := s.spray[:0]
	for _, f := range s.spray {
		f.x += f.pushX * dt
		f.y += f.pushY * dt
		f.pushY += 190 * dt
		f.pushX *= math.Exp(-1.4 * dt)
		for _, bank := range s.banks {
			if bank.column(f.x) < 0 {
				continue
			}
			surface := float64(bank.edge.y) - bank.level(int(f.x))
			if f.y >= surface && f.pushY > 0 {
				f.y = surface - .5
				f.pushX *= .58
				f.pushY *= -.29
				if f.pushY > -15 {
					f.phase = min(f.phase, .085)
				}
			}
		}
		f.phase -= dt
		if f.phase > 0 && !s.eraser.hits(f.x, f.y) {
			visible = append(visible, f)
		}
	}
	s.spray = visible
}

func (s *snowfall) weatherBanks(dt float64, cfg settings, breeze snowBreeze) {
	for i := range s.banks {
		b := &s.banks[i]
		near := breeze.active && math.Abs(breeze.y-float64(b.edge.y)) < breeze.radius
		for n, height := range b.height {
			if height <= 0 {
				continue
			}
			x := float64(b.edge.left + n*snowCell + snowCell/2)
			if s.eraser.hits(x, float64(b.edge.y)-height+.5) {
				removed := min(height, max(6, s.eraser.radius*.29))
				s.cleaned += min(2, removed*.18)
				b.height[n] = height - removed
				continue
			}
			melt := float64(cfg.Melt) * .0024
			if height > b.limit {
				melt += (height - b.limit) * 1.5
			}
			if near && math.Abs(x-breeze.x) < breeze.radius {
				melt += min(82, breeze.strength*.022) * (1 - math.Abs(x-breeze.x)/breeze.radius)
				if height > .55 && s.sprayCooldown == 0 && math.Abs(x-breeze.x) < 38 {
					s.kick(x, float64(b.edge.y)-height, 8)
					s.sprayCooldown = .048
				}
			}
			b.height[n] = max(0, height-melt*dt)
		}
		for n := 1; n < len(b.height); n++ {
			diff := b.height[n] - b.height[n-1]
			ramp := 2.1
			if math.Abs(diff) <= ramp {
				continue
			}
			transfer := math.Copysign((math.Abs(diff)-ramp)*min(.30, .70*dt), diff)
			b.height[n] -= transfer
			b.height[n-1] += transfer
		}
	}
}

func (s *snowfall) kick(x, y float64, count int) {
	for range min(count, 160-len(s.spray)) {
		s.spray = append(s.spray, flake{x: x + rand.Float64()*10 - 5, y: y, depth: rand.Float64(), phase: .18 + rand.Float64()*.59, pushX: rand.Float64()*184 - 92, pushY: -25 - rand.Float64()*123})
	}
}

func (s *snowfall) deepBanks() bool {
	for _, b := range s.banks {
		for _, h := range b.height {
			if h > 58 {
				return true
			}
		}
	}
	return false
}

func firstCollision(obstacles [actorCount]ledge, x0, y0, x1, y1 float64) (float64, bool) {
	if y1 <= y0 {
		return 0, false
	}
	best := math.Inf(1)
	for _, edge := range obstacles {
		y := float64(edge.y)
		if y < y0 || y > y1 || y >= best {
			continue
		}
		fraction := (y - y0) / (y1 - y0)
		x := x0 + (x1-x0)*fraction
		if x >= float64(edge.left) && x < float64(edge.right) {
			best = y
		}
	}
	return best, !math.IsInf(best, 1)
}
