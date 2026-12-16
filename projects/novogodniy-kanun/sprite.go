package main

import "math"

type sprite struct {
	pixels []uint32
	w, h   int
	scale  float64
}

type vertex struct{ x, y float64 }

func (s sprite) blend(x, y int, col uint32, a int) {
	i := y*s.w + x
	p := s.pixels[i]
	inv := 255 - a
	b := func(shift uint) uint32 {
		return (((col>>shift)&255)*uint32(a) + ((p>>shift)&255)*uint32(inv) + 127) / 255
	}
	alpha := uint32(a) + ((p>>24)*uint32(inv)+127)/255
	s.pixels[i] = alpha<<24 | b(16)<<16 | b(8)<<8 | b(0)
}

func (s sprite) ellipse(x, y, rx, ry float64, col uint32, alpha int) {
	x, y, rx, ry = x*s.scale, y*s.scale, rx*s.scale, ry*s.scale
	edge := min(rx, ry)
	if edge == 0 {
		return
	}
	for py := max(0, int(math.Floor(y-ry-1))); py < min(s.h, int(math.Ceil(y+ry+1))); py++ {
		dy := (float64(py) + .5 - y) / ry
		for px := max(0, int(math.Floor(x-rx-1))); px < min(s.w, int(math.Ceil(x+rx+1))); px++ {
			dx := (float64(px) + .5 - x) / rx
			a := int(float64(alpha) * min(1, max(0, (1-math.Sqrt(dx*dx+dy*dy))*edge+.5)))
			if a > 0 {
				s.blend(px, py, col, a)
			}
		}
	}
}

func (s sprite) block(x, y, w, h float64, col uint32) {
	s.poly(col, vertex{x, y}, vertex{x + w, y}, vertex{x + w, y + h}, vertex{x, y + h})
}

func (s sprite) poly(col uint32, v ...vertex) {
	y0, y1 := v[0].y, v[0].y
	for _, p := range v[1:] {
		y0, y1 = min(y0, p.y), max(y1, p.y)
	}
	for y := max(0, int(math.Floor(y0*s.scale))); y < min(s.h, int(math.Ceil(y1*s.scale))); y++ {
		scan := (float64(y) + .5) / s.scale
		left, right := math.Inf(1), math.Inf(-1)
		for i, p := range v {
			q := v[(i+1)%len(v)]
			if (p.y <= scan && scan < q.y) || (q.y <= scan && scan < p.y) {
				x := p.x + (scan-p.y)*(q.x-p.x)/(q.y-p.y)
				left, right = min(left, x), max(right, x)
			}
		}
		if right <= left {
			continue
		}
		for x := max(0, int(math.Floor(left*s.scale))); x < min(s.w, int(math.Ceil(right*s.scale))); x++ {
			coverage := min(right*s.scale, float64(x+1)) - max(left*s.scale, float64(x))
			if coverage > 0 {
				s.blend(x, y, col, int(coverage*255))
			}
		}
	}
}

func (s sprite) line(x, y, toX, toY, r float64, col uint32) {
	dist := math.Hypot(toX-x, toY-y)
	if dist == 0 {
		return
	}
	dx, dy := -(toY-y)*r/dist, (toX-x)*r/dist
	s.poly(col, vertex{x + dx, y + dy}, vertex{toX + dx, toY + dy}, vertex{toX - dx, toY - dy}, vertex{x - dx, y - dy})
	s.ellipse(x, y, r, r, col, 255)
	s.ellipse(toX, toY, r, r, col, 255)
}

func (s sprite) star(x, y, r float64, col uint32) {
	// Draw the two overlapping rays separately so the scan lines stay convex.
	s.poly(col, vertex{x, y - r}, vertex{x + r*.31, y}, vertex{x, y + r}, vertex{x - r*.31, y})
	s.poly(col, vertex{x - r*.84, y}, vertex{x, y - r*.30}, vertex{x + r*.84, y}, vertex{x, y + r*.30})
}

type giftStyle struct {
	w, h         float64
	base, ribbon uint32
}

var giftArt = [3]giftStyle{
	{49, 34, 0xc45565, 0xffcc89},
	{46, 29, 0x397f9e, 0xc9fff0},
	{53, 37, 0xa970af, 0xffd2a4},
}

func (d *decorations) paint(s sprite) {
	for _, i := range d.config.ActorOrder {
		p := d.pos[i]
		if d.enabled(i) {
			d.paintActor(s, i, p.x, p.y)
		}
	}
}

func (d *decorations) paintActor(s sprite, i int, x, y float64) {
	switch i {
	case petActor:
		if d.motion.broken {
			d.paintPieces(s, x, y)
		} else {
			d.paintSnowman(s, x, y)
		}
	case treeActor:
		d.paintTree(s, x, y)
	default:
		d.paintGift(s, i, x, y)
	}
	for n, p := range d.sparks[i] {
		alpha := int(190 * min(1, p.life*4))
		r := 1.25 + max(0, p.life)*2.2
		if n%4 == 0 && p.life > .23 {
			s.star(x+p.x, y+p.y, r, p.color)
		} else {
			s.ellipse(x+p.x, y+p.y, r, r*.55, p.color, alpha)
		}
	}
	if i == petActor && d.snowball.life > 0 {
		b := d.snowball
		s.photo(snowTexture, x+b.x, y+b.y, 16, 15, b.dx*.05, 0)
	}
}

func (d *decorations) paintTree(s sprite, x, y float64) {
	sway := max(-13, min(13, d.treeSway*11.5)) + 1.4*math.Sin(d.clock*1.16)
	s.photo(treeTexture, x, y-105, 174, 211, 0, sway)
	on := d.config.Lights
	palette := d.palette()
	for tier := 0; tier < 4; tier++ {
		width := float64(23 + tier*15)
		h := y - 143 + float64(tier*34)
		last := vertex{}
		for k := 0; k < 8+tier*2; k++ {
			f := float64(k) / float64(7+tier*2)
			proportion := 1 - float64(57+tier*35)/210
			lx := x + width*(2*f-1) + sway*proportion*proportion
			ly := h + 9*math.Sin(f*math.Pi)
			if k > 0 {
				s.line(last.x, last.y, lx, ly, .65, 0x315b50)
			}
			last = vertex{lx, ly}
			color := palette[(k+2*tier)%len(palette)]
			if !on {
				color = mix(color, 0x173d39, .82)
			} else {
				phase := d.clock*2.1 + float64(k)*.46 + float64(tier)*1.11
				pulse := .5 + .5*math.Sin(phase)
				if d.config.GarlandWave {
					pulse = math.Pow(.5+.5*math.Sin(d.clock*4-f*5-float64(tier)*1.12), 2.4)
					color = mix(color, 0xffffff, .29*pulse)
				}
				r := 4.8 + 2.6*pulse
				s.ellipse(lx, ly, r, r, color, int(13+68*pulse))
			}
			if k%4 == 1 {
				s.ellipse(lx, ly+3, 4.3, 5.2, color, 255)
				s.ellipse(lx-1.4, ly+1.4, 1.1, 1.1, mix(color, 0xffffff, .62), 215)
			} else {
				s.ellipse(lx, ly, 2.35, 2.55, color, 255)
			}
		}
	}
	sx, sy := x+sway, y-207
	if on {
		glow := 22 + 5*math.Sin(d.clock*2)
		s.ellipse(sx, sy, glow, glow, 0xffc775, 39)
		s.ellipse(sx, sy, 15, 15, 0xffc775, 54)
	}
	s.metalStar(sx, sy, 11, 0xffdb90)
}

func (d *decorations) paintGift(s sprite, i int, x, y float64) {
	n := i - giftActor
	b := giftArt[n]
	tex := giftTextures[n]
	w, h := b.w*1.19, b.h+28
	f := max(0, min(1.08, d.lid[n]))
	top := y - h
	if f < .012 {
		s.photo(tex, x, top+h*.5, w, h, 0, 0)
	} else {
		cut := int(float64(tex.h) * .435)
		lidH := h * float64(cut) / float64(tex.h)
		opening := top + lidH
		s.photo(tex.rows(cut, tex.h), x, opening+(h-lidH)*.5, w, h-lidH, 0, 0)
		s.poly(mix(b.base, 0x07141c, .80), vertex{x - w*.45, opening}, vertex{x - w*.37, opening - 5},
			vertex{x + w*.43, opening - 5}, vertex{x + w*.35, opening + 1})
		cos := math.Cos(f * .68)
		s.photo(tex.rows(0, cut), x+5*f, top+lidH*.5-15*f, w*cos, lidH, -.49*f, 0)
	}
	if d.config.GiftSurprises && d.rewardAge[n] > 0 {
		t := 1 - d.rewardAge[n]/1.82
		r := 10 * min(1, t*8)
		a := int(255 * min(1, d.rewardAge[n]/.31))
		py := top - 19 - 98*(1-math.Exp(-4*t))
		s.paintReward(x+9*math.Sin(t*6+float64(n)), py, r, d.rewardKind[n], a)
	}
	if d.hover == i && f > .6 {
		s.star(x+w*.54, top-13+2*math.Sin(d.clock*5), 3.4, b.ribbon)
	}
}

func (s sprite) metalStar(x, y, r float64, base uint32) {
	var shape [10]vertex
	for k := range shape {
		theta := float64(k)*math.Pi/5 - math.Pi/2
		d := r
		if k%2 != 0 {
			d *= .43
		}
		shape[k] = vertex{x + d*math.Cos(theta), y + d*math.Sin(theta)}
	}
	for i, p := range shape {
		col := base
		if p.x < x && i%2 == 0 {
			col = mix(col, 0xffffff, .42)
		} else if i%2 != 0 {
			col = mix(col, 0xbd7443, .38)
		}
		s.poly(col, vertex{x, y}, p, shape[(i+1)%len(shape)])
	}
}

func (d *decorations) paintSnowman(s sprite, x, feet float64) {
	y := feet - d.hop - math.Abs(math.Sin(d.gait))*min(4, math.Abs(d.vel)*.10)
	lean := d.lean
	compress := max(-2, min(9, d.compression))
	headX := x + lean
	headY := y + compress*.78
	if d.shiver > 0 {
		jitter := 1.9 * math.Sin(d.clock*38)
		x += jitter
		headX += jitter
	}
	face := d.face
	wave := 0.0
	if d.happy > 0 {
		wave = 10 + 12*math.Sin(d.clock*17)
	}
	if d.nextThrow > .41 {
		wave = 34
	}
	for _, side := range []float64{-1, 1} {
		endX, endY := x+side*43+lean*.65, y-75+5*math.Sin(d.gait+side*1.57)*min(1, math.Abs(d.vel)/40)
		if d.landing > 0 {
			balance := min(1, d.landing/.44)
			endX += side * 7 * balance
			endY -= 19 * balance
		} else if side == face {
			endY -= wave
		}
		s.line(x+side*21, y-65, endX, endY, 2.1, 0x8d6150)
		s.line(endX-side*5, endY+2, endX-side*2, endY-6, 1.15, 0x8d6150)
		s.line(endX-side*4, endY+2, endX+side*2, endY+6, 1.05, 0x8d6150)
	}
	s.photo(snowTexture, x, y-28+compress*.42, 68+compress*.60, 56-compress*.85, lean*.010, 0)
	s.photo(snowTexture, x+lean*.48, y-64+compress*.55, 52, 47, -.14+lean*.014, 0)
	x, y = headX, headY
	s.photo(snowTexture, x, y-94, 44, 42, .21+lean*.017, 0)
	eyeY := y - 96 + d.eyeY
	if d.blink > 0 || d.shiver > .46 {
		s.line(x-9+d.eye, eyeY, x-4+d.eye, eyeY, 1, 0x30445a)
		s.line(x+4+d.eye, eyeY, x+9+d.eye, eyeY, 1, 0x30445a)
	} else {
		s.ellipse(x-6+d.eye, eyeY, 2.2, 2.65, 0x293e53, 255)
		s.ellipse(x+7+d.eye, eyeY, 2.2, 2.65, 0x293e53, 255)
	}
	s.ellipse(x-face*10, y-88, 4.3, 2.3, 0xf0a6b3, 190)
	s.poly(0xe89259, vertex{x + face*3, y - 94}, vertex{x + face*26, y - 88}, vertex{x + face*3, y - 88})
	s.poly(0xffb986, vertex{x + face*3, y - 93}, vertex{x + face*21, y - 89}, vertex{x + face*4, y - 91})
	if d.landing > .43 {
		s.ellipse(x+face*5, y-84, 2.0, 2.9, 0x354859, 250)
	} else if d.happy > 0 || d.landing > 0 {
		s.ellipse(x+face*4, y-84, 3.8, 3.2, 0x30445a, 255)
		s.ellipse(x+face*4, y-83.3, 2.3, 1.1, 0xe69c9e, 242)
	} else if d.curious > 0 {
		s.ellipse(x+face*5, y-84, 2.15, 2.6, 0x45576a, 235)
	} else {
		s.line(x-3+face*3, y-84, x+face*3, y-82.8, .7, 0x516075)
		s.line(x+face*3, y-82.8, x+4+face*3, y-84, .7, 0x516075)
	}
	for k := 0; k < 3; k++ {
		py := y - 58 + float64(k*11)
		s.ellipse(x+face*3, py, 2.6, 2.6, 0x3b5567, 255)
		s.ellipse(x+face*3-.8, py-.8, .9, .9, 0x7998ac, 230)
	}
	swing := d.scarf + math.Sin(d.clock*4+face)*2.4
	if d.shiver > 0 {
		swing += 11 * math.Sin(d.clock*19)
	}
	s.ellipse(x, y-76, 21, 5.5, 0xb94e66, 255)
	s.poly(0xd46e80, vertex{x - 9, y - 76}, vertex{x + 2, y - 74}, vertex{x - 4 + swing, y - 48}, vertex{x - 16 + swing, y - 51})
	s.line(x-15+swing, y-52, x-5+swing, y-49, 1.2, 0xffb4aa)
	s.poly(0x2b405b, vertex{x - 15, y - 131}, vertex{x + 14, y - 130}, vertex{x + 13, y - 109}, vertex{x - 13, y - 109})
	s.block(x-13, y-115, 26, 6, 0x59a5a2)
	s.ellipse(x, y-108, 25, 4.5, 0x223750, 255)
	s.ellipse(x-5, y-126, 5, 1.5, 0x42617a, 200)
}

func (d *decorations) paintPieces(s sprite, x, y float64) {
	for i, f := range d.motion.pieces {
		px, py := x+f.at.x, y+f.at.y
		r := pieceRadius[i]
		switch {
		case i < 3:
			s.photo(snowTexture, px, py, r*2, r*2, f.angle, 0)
			if i == 0 {
				s.ellipse(px+r*.27, py-r*.16, 2.9, 2.9, 0x50677a, 245)
			}
			if i == 2 {
				for _, side := range []float64{-1, 1} {
					s.ellipse(px+side*6, py-3, 2.1, 2.5, 0x334854, 255)
				}
				s.ellipse(px, py+6, 3, 2, 0x4c6570, 210)
			}
		case i == 3:
			sx, sy := math.Cos(f.angle), math.Sin(f.angle)
			s.poly(0x293f59, vertex{px - 13*sx, py - 13*sy}, vertex{px + 13*sx, py + 13*sy}, vertex{px + 13*sx + 18*sy, py + 13*sy - 18*sx}, vertex{px - 13*sx + 18*sy, py - 13*sy - 18*sx})
			s.line(px-23*sx, py-23*sy, px+23*sx, py+23*sy, 2.5, 0x293f59)
		default:
			dx, dy := math.Cos(f.angle)*16, math.Sin(f.angle)*16
			s.poly(0xec9168, vertex{px + dy*.25, py - dx*.25}, vertex{px + dx, py + dy}, vertex{px - dy*.25, py + dx*.25})
		}
	}
}

func (s sprite) paintReward(x, y, r float64, kind, a int) {
	switch kind {
	case 0:
		s.ellipse(x-r*.33, y-r*.25, r*.58, r*.53, 0xff91ac, a)
		s.ellipse(x+r*.33, y-r*.25, r*.58, r*.53, 0xffaac0, a)
		for j := 0; j < 9; j++ {
			t := float64(j) / 8
			s.ellipse(x, y+t*r*.86, max(.30, r*(.69-.62*t)), r*.27, 0xff9ab7, a)
		}
	case 1:
		s.ellipse(x, y, r, r, 0x8ee5e0, a)
		s.ellipse(x-2, y-2, r*.71, r*.72, 0xb6f7ed, a)
		s.ellipse(x, y-r*1.04, r*.25, r*.17, 0xffdc97, a)
	case 2:
		s.ellipse(x-r*.13, y-r*.29, r*.55, r*.53, 0xffe7d7, a)
		s.ellipse(x-r*.38, y+r*.02, r*.22, r*.78, 0xffebe1, a)
		for j := 0; j < 4; j++ {
			s.ellipse(x-r*.38, y+float64(j-1)*r*.39, r*.23, r*.12, 0xee6168, a)
		}
	default:
		for j := 0; j < 5; j++ {
			q := float64(j)*math.Pi*2/5 - math.Pi/2
			s.ellipse(x+math.Cos(q)*r*.50, y+math.Sin(q)*r*.50, r*.36, r*.36, 0xffd38b, a)
		}
		s.ellipse(x, y, r*.54, r*.54, 0xffebbf, a)
	}
}

// Sample the same alpha artwork that the preview paints. A transparent gap
// in a front object should still let the user grab the visible shape behind it.
func (d *decorations) pick(p vector) int {
	for k := actorCount - 1; k >= 0; k-- {
		i := d.config.ActorOrder[k]
		if !d.enabled(i) {
			continue
		}
		pos := d.pos[i]
		var pixels [9]uint32
		d.paintActor(sprite{pixels[:], 3, 3, 1}, i, 1+pos.x-p.x, 1+pos.y-p.y)
		if pixels[4]>>24 >= 72 {
			return i
		}
	}
	return -1
}
