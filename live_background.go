package main

import (
	"bytes"
	"image/jpeg"
	"math"
	"math/rand"
)

// Every photograph has a horizon and an area where the available light changes.
type sceneLight uint8

const (
	moonlight sceneLight = iota
	aurora
	lamplight
	dawnlight
	waterlight
)

type backgroundScene struct {
	horizon, lightX, lightY, lightW, lightH float64
	light                                   sceneLight
	drift, snow                             float64
}

var backgroundScenes = [len(winterThemes)]backgroundScene{
	{.46, .56, .25, .43, .28, moonlight, .70, .79},
	{.47, .52, .23, .60, .37, aurora, .69, .62},
	{.42, .57, .53, .51, .26, lamplight, .52, .93},
	{.40, .52, .39, .38, .38, moonlight, .58, .81},
	{.49, .54, .30, .64, .39, dawnlight, .65, .56},
	{.46, .50, .55, .56, .28, lamplight, .60, .92},
	{.48, .48, .47, .51, .46, lamplight, .47, 1.03},
	{.40, .43, .59, .52, .20, waterlight, .64, .64},
	{.49, .57, .51, .47, .32, lamplight, .54, .96},
	{.46, .31, .24, .59, .33, dawnlight, .64, .68},
}

const (
	wallpaperMargin = 28
	depthSteps      = 16
)

const (
	harborScene = 7
	cabinScene  = 8
	bridgeScene = 9
)

type wallpaperImage struct {
	w, h, stride        int
	scene               int
	left, top, iw, ih   float64
	pixels              []uint32
	depth, light, water []uint8
	look                backgroundScene
}

func smoothUnit(v float64) float64 {
	v = max(0, min(1, v))
	return v * v * (3 - 2*v)
}

func makeWallpaperImage(data []byte, w, h, fit, scene int) (*wallpaperImage, error) {
	img, err := jpeg.Decode(bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	look := backgroundScenes[scene]
	stride := w + wallpaperMargin*2
	p := &wallpaperImage{w: w, h: h, stride: stride, look: look, scene: scene}
	p.pixels = make([]uint32, stride*(h+wallpaperMargin*2))
	p.depth = make([]uint8, w*h)
	p.light = make([]uint8, len(p.pixels))
	if scene == harborScene || scene == bridgeScene {
		p.water = make([]uint8, len(p.pixels))
	}
	b := img.Bounds()
	sx, sy := float64(w)/float64(b.Dx()), float64(h)/float64(b.Dy())
	if fit == 0 {
		sx, sy = max(sx, sy), max(sx, sy)
	} else if fit == 1 {
		sx, sy = min(sx, sy), min(sx, sy)
	}
	left := (float64(w) - float64(b.Dx())*sx) / 2
	top := (float64(h) - float64(b.Dy())*sy) / 2
	p.left, p.top, p.iw, p.ih = left, top, float64(b.Dx())*sx, float64(b.Dy())*sy
	for y := -wallpaperMargin; y < h+wallpaperMargin; y++ {
		py := (float64(y) - top) / sy / float64(b.Dy())
		iy := b.Min.Y + min(b.Dy()-1, max(0, int(py*float64(b.Dy()))))
		for x := -wallpaperMargin; x < w+wallpaperMargin; x++ {
			px := (float64(x) - left) / sx / float64(b.Dx())
			ix := b.Min.X + min(b.Dx()-1, max(0, int(px*float64(b.Dx()))))
			i := (y+wallpaperMargin)*stride + x + wallpaperMargin
			if fit == 1 && (px < 0 || px >= 1 || py < 0 || py >= 1) {
				p.pixels[i] = 0xff101e2b
				continue
			}
			r, g, bl, _ := img.At(ix, iy).RGBA()
			p.pixels[i] = 0xff000000 | (r>>8)<<16 | (g>>8)<<8 | bl>>8
			p.light[i] = look.lightMask(px, py, float64(r>>8), float64(g>>8), float64(bl>>8))
			if p.water != nil {
				p.water[i] = waterRipples(scene, px, py)
			}
			if x >= 0 && x < w && y >= 0 && y < h {
				near := smoothUnit((py - look.horizon + .08) / (.99 - look.horizon))
				edge := smoothUnit((math.Abs(px-.5) - .28) / .22)
				silhouette := edge * smoothUnit((136-(float64(r>>8)+float64(g>>8)+float64(bl>>8))/3)/120)
				// Dark trees at the frame edges are often closer than the horizon.
				p.depth[y*w+x] = uint8(min(depthSteps-1, math.Round((.14+.61*near+.25*silhouette)*(depthSteps-1))))
			}
		}
	}
	return p, nil
}

func waterRipples(scene int, x, y float64) uint8 {
	centerX, centerY, width, height := .49, .60, .50, .164
	if scene == bridgeScene {
		centerX, centerY, width, height = .634+(y-.76)*.58, .799, .139+max(0, y-.66)*.35, .15
	}
	dx, dy := (x-centerX)/width, (y-centerY)/height
	return uint8(255 * smoothUnit(1-dx*dx-dy*dy))
}

func (s backgroundScene) lightMask(x, y, r, g, b float64) uint8 {
	x, y = (x-s.lightX)/s.lightW, (y-s.lightY)/s.lightH
	shape := max(0, 1-x*x-y*y)
	var amount float64
	switch s.light {
	case aurora:
		amount = min(1, max(0, g-max(r, b*.82))/58)
	case lamplight:
		amount = min(1, max(0, r-b)/93) * (.36 + .64*r/255)
	case waterlight:
		amount = .22 + .78*min(1, math.Abs(r-b)/125)
	case dawnlight:
		amount = .34 + .66*min(1, max(0, r-b)/112)
	default:
		amount = .22 + .78*max(r, max(g, b))/255
	}
	return uint8(255 * shape * shape * amount)
}

func (p *wallpaperImage) still(dst []uint32) {
	for y := 0; y < p.h; y++ {
		at := (y+wallpaperMargin)*p.stride + wallpaperMargin
		copy(dst[y*p.w:(y+1)*p.w], p.pixels[at:at+p.w])
	}
}

type wallpaperMotion struct {
	t, mx, my float64
}

func (m *wallpaperMotion) advance(dt, mx, my float64) {
	dt = max(0, min(.16, dt))
	m.t += dt
	k := 1 - math.Exp(-4.5*dt)
	m.mx += (max(-1, min(1, mx)) - m.mx) * k
	m.my += (max(-1, min(1, my)) - m.my) * k
}

type pixelShift struct{ x, y, fx, fy int }

func (p *wallpaperImage) render(dst []uint32, motion wallpaperMotion, strength int, snow bool, salt int) {
	widthScale := min(1, float64(p.w)/900)
	power := float64(strength) * .01 * widthScale
	t := motion.t
	oscX := math.Sin(.38*t)*7 + math.Sin(.88*t)*1.6
	oscY := math.Sin(.32*t)*4 + math.Sin(.77*t)*.95
	var shifts [depthSteps]pixelShift
	for i := range shifts {
		d := float64(i) / (depthSteps - 1)
		x := (oscX*(.60+d*.47) + motion.mx*(2.15+d*11.2)) * power
		y := (oscY*(.56+d*.47) + motion.my*(1.35+d*7.0)) * power
		shift := pixelShift{x: int(math.Floor(x)), y: int(math.Floor(y))}
		shift.fx = int(256 * (x - float64(shift.x)))
		shift.fy = int(256 * (y - float64(shift.y)))
		shifts[i] = shift
	}
	for y := 0; y < p.h; y++ {
		base := (y+wallpaperMargin)*p.stride + wallpaperMargin
		wave := math.Sin(t*1.32+float64(y)*.040)*.48 + math.Sin(t*.71-float64(y)*.11)*.24
		level := backgroundIllumination(p.look.light, t, wave)
		ripple := int(266*wave + 117*math.Sin(t*2.4+float64(y)*.33))
		for x := 0; x < p.w; x++ {
			i := y*p.w + x
			s := shifts[p.depth[i]]
			at := base + x + s.y*p.stride + s.x
			if p.water != nil {
				s.fx += ripple * int(p.water[at]) >> 8
				at += s.fx >> 8
				s.fx &= 255
			}
			c := p.pixels[at]
			if s.fx != 0 || s.fy != 0 {
				a := blendWallpaperPixel(c, p.pixels[at+1], s.fx)
				b := blendWallpaperPixel(p.pixels[at+p.stride], p.pixels[at+p.stride+1], s.fx)
				c = blendWallpaperPixel(a, b, s.fy)
			}
			v := level * int(p.light[at]) >> 8
			if v != 0 {
				c = lightWallpaperPixel(c, v, p.look.light)
			}
			dst[i] = c
		}
	}
	if p.scene == cabinScene {
		p.paintChimney(dst, motion, shifts[2])
	}
	if snow {
		p.paintDepthSnow(dst, motion, power, salt)
	}
}

func backgroundIllumination(light sceneLight, t, wave float64) int {
	switch light {
	case aurora:
		return int(24*math.Sin(t*.52+wave*2) + 10*math.Sin(t*.94+wave))
	case lamplight:
		return int(14*math.Sin(t*.73) + 6*math.Sin(t*1.32+wave*.5))
	case dawnlight:
		return int(15*math.Sin(t*.39+wave*.4) + 5*math.Sin(t*.64))
	case waterlight:
		return int(29*wave + 6*math.Sin(t*.66))
	default:
		return int(12*math.Sin(t*.47+wave*1.4) + 7*math.Sin(t*.84+wave*.8))
	}
}

func blendWallpaperPixel(a, b uint32, weight int) uint32 {
	w := uint32(weight)
	lo := (((a&0xff00ff)*(256-w) + (b&0xff00ff)*w) >> 8) & 0xff00ff
	mid := (((a&0xff00)*(256-w) + (b&0xff00)*w) >> 8) & 0xff00
	return 0xff000000 | lo | mid
}

func lightWallpaperPixel(c uint32, v int, kind sceneLight) uint32 {
	r, g, b := int(c>>16&255), int(c>>8&255), int(c&255)
	switch kind {
	case aurora:
		r += v / 4
		g += v
		b += v * 2 / 3
	case lamplight, dawnlight:
		r += v
		g += v * 3 / 4
		b += v / 3
	default:
		r += v * 2 / 3
		g += v * 4 / 5
		b += v
	}
	return 0xff000000 | uint32(min(255, max(0, r)))<<16 | uint32(min(255, max(0, g)))<<8 | uint32(min(255, max(0, b)))
}

type distantFlake struct{ x, y, speed, phase, size float64 }

var backgroundFlakes = func() [240]distantFlake {
	rng := rand.New(rand.NewSource(379011))
	var f [240]distantFlake
	for i := range f {
		f[i] = distantFlake{rng.Float64(), rng.Float64(), .57 + rng.Float64()*.88, rng.Float64() * 2 * math.Pi, .67 + rng.Float64()*.66}
	}
	return f
}()

func wallpaperWrap(v float64) float64 { return v - math.Floor(v) }

func (p *wallpaperImage) paintDepthSnow(dst []uint32, m wallpaperMotion, power float64, salt int) {
	flakes := int(float64(len(backgroundFlakes)) * p.look.snow * min(1, .64+float64(p.w)/2300))
	scale := max(.60, float64(p.h)/510)
	t := m.t
	for i := 0; i < flakes; i++ {
		f := backgroundFlakes[(i+salt)%len(backgroundFlakes)]
		layer := i % 3
		z := float64(layer) / 2
		wind := p.look.drift * (.005 + .029*z)
		x := (wallpaperWrap(f.x+t*wind*f.speed+.015*math.Sin(t*(.55+z)+f.phase))*1.08-.04)*float64(p.w) - m.mx*(1+18*z)*power
		y := (wallpaperWrap(f.y+t*(.034+.112*z)*f.speed)*1.08-.04)*float64(p.h) - m.my*(1+10*z)*power
		ix, iy := int(x), int(y)
		if ix < 0 || ix >= p.w || iy < 0 || iy >= p.h {
			continue
		}
		if layer == 0 && p.depth[iy*p.w+ix] > 8 || layer == 1 && p.depth[iy*p.w+ix] > 13 {
			continue
		}
		radius := (.72 + z*z*2.7) * f.size * scale
		opacity := (76 - z*z*40) * (.81 + .19*math.Sin(t*.7+f.phase))
		p.paintSoftSpot(dst, x, y, radius, radius, opacity, 0xeafbff)
	}
}

func (p *wallpaperImage) paintChimney(dst []uint32, m wallpaperMotion, shift pixelShift) {
	x := p.left + .359*p.iw - float64(shift.x) - float64(shift.fx)/256
	y := p.top + .265*p.ih - float64(shift.y) - float64(shift.fy)/256
	const puffs = 12
	for k := 0; k < puffs; k++ {
		u := wallpaperWrap(m.t*.136 + float64(k)/puffs)
		drift := (.010*u + .047*u*u) * p.iw
		sway := .011 * u * math.Sin(5*u+m.t*.74) * p.iw
		radius := (.008 + .028*u) * p.ih
		alpha := math.Sin(u*math.Pi) * (1 - u) * 19
		p.paintSoftSpot(dst, x+drift+sway, y-(.153*u+.026*u*u)*p.ih, radius*.91, radius*1.19, alpha, 0x9cb2ca)
	}
}

func (p *wallpaperImage) paintSoftSpot(dst []uint32, x, y, rx, ry, opacity float64, color uint32) {
	for iy := max(0, int(y-ry)); iy < min(p.h, int(y+ry)+1); iy++ {
		dy := (float64(iy) + .5 - y) / ry
		for ix := max(0, int(x-rx)); ix < min(p.w, int(x+rx)+1); ix++ {
			dx := (float64(ix) + .5 - x) / rx
			amount := max(0, 1-dx*dx-dy*dy)
			if amount > 0 {
				i := iy*p.w + ix
				dst[i] = blendWallpaperPixel(dst[i], color, int(opacity*amount*amount))
			}
		}
	}
}
