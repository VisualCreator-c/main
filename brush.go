package main

type vector struct{ x, y float64 }

type eraseStroke struct {
	from, to vector
	radius   float64
	active   bool
}

func (s eraseStroke) distanceSquared(x, y float64) float64 {
	dx, dy := s.to.x-s.from.x, s.to.y-s.from.y
	t := 0.0
	if d := dx*dx + dy*dy; d > 0 {
		t = max(0, min(1, ((x-s.from.x)*dx+(y-s.from.y)*dy)/d))
	}
	x -= s.from.x + t*dx
	y -= s.from.y + t*dy
	return x*x + y*y
}

func (s eraseStroke) hits(x, y float64) bool {
	return s.active && s.distanceSquared(x, y) < s.radius*s.radius
}

func erasePixels(cfg settings) float64 { return 16 + 2.44*float64(cfg.EraserRadius) }

type brushTracker struct {
	previous    vector
	down, moved bool
}

func (b *brushTracker) stroke(p vector, active bool, radius float64) eraseStroke {
	from := p
	dx, dy := p.x-b.previous.x, p.y-b.previous.y
	gap := dx*dx + dy*dy
	b.moved = active && (!b.down || gap > 1)
	if b.down && active && gap < 950*950 {
		from = b.previous
	}
	b.previous, b.down = p, active
	return eraseStroke{from: from, to: p, radius: radius, active: active}
}
