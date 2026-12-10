package main

import "math"

type sceneZone struct {
	name       string
	x, y, w, h float64
}

func (z sceneZone) distance(v vector) float64 {
	dx := max(z.x-v.x, 0, v.x-z.x-z.w)
	dy := max(z.y-v.y, 0, v.y-z.y-z.h)
	return dx*dx + dy*dy
}

func (d *decorations) zoneFor(p vector) sceneZone {
	best := d.zones[0]
	distance := best.distance(p)
	for _, z := range d.zones[1:] {
		if next := z.distance(p); next < distance {
			best, distance = z, next
		}
	}
	return best
}

func (d *decorations) homeFor(i int, s settings) vector {
	z := d.zones[0]
	if p := s.Positions[i]; p.Set {
		for _, zone := range d.zones {
			if zone.name == p.Display {
				z = zone
				break
			}
		}
		return d.clampOn(i, vector{z.x + float64(p.X)*z.w/1000, z.y + float64(p.Y)*z.h/1000}, z)
	}
	x := z.x + z.w - float64([...]int{424, 126, 191, 129, 70}[i]) + float64(s.Objects[i])*min(z.w, 535)/1000
	y := z.y + z.h - float64([...]int{44, 44, 21, 16, 23}[i])
	return d.clampOn(i, vector{x, y}, z)
}

func (d *decorations) clamp(i int, v vector) vector { return d.clampOn(i, v, d.zoneFor(v)) }

func (d *decorations) clampOn(i int, v vector, z sceneZone) vector {
	xMargin := float64([...]int{45, 87, 34, 33, 36}[i])
	yMargin := float64([...]int{141, 217, 62, 59, 66}[i])
	return vector{z.x + inFrame(v.x-z.x, xMargin, xMargin, z.w), z.y + inFrame(v.y-z.y, yMargin, 8, z.h)}
}

func inFrame(p, near, far, span float64) float64 {
	if span <= near+far {
		return span / 2
	}
	return max(near, min(span-far, p))
}

func (d *decorations) savePosition(i int, v vector) {
	z := d.zoneFor(v)
	name := z.name
	if len(d.zones) == 1 && name == "" {
		name = d.config.Positions[i].Display
	}
	d.home[i] = v
	d.config.Objects[i] = 0
	d.config.Positions[i] = placement{
		X:   clamp(int(math.Round((v.x-z.x)*1000/z.w)), 0, 1000),
		Y:   clamp(int(math.Round((v.y-z.y)*1000/z.h)), 0, 1000),
		Set: true, Display: name,
	}
	d.dirty = true
}
