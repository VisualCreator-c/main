package main

import (
	"math"
	"time"
)

func (p *panel) previewPress(x, y int) {
	if keyDown(18) {
		return
	}
	pos := p.scenePoint(x, y)
	p.art.press(p.art.pick(pos), pos)
	if p.art.held >= 0 {
		p.previewDrag = true
		u("SetCapture", mainWindow)
		p.commitPreview()
	} else if cfg.Density > 0 {
		p.snow.kick(float64(x-int(preview.left)), float64(y-int(preview.top)), 24)
	}
	invalidate()
}

func (p *panel) previewSecondary(x, y int) {
	if !preview.contains(x, y) {
		return
	}
	pos := p.scenePoint(x, y)
	p.art.secondary(p.art.pick(pos), pos)
	p.commitPreview()
}

func (p *panel) commitPreview() {
	if !p.art.dirty {
		return
	}
	cfg.Positions, cfg.Objects = p.art.config.Positions, p.art.config.Objects
	cfg.ActorOrder = p.art.config.ActorOrder
	cfg.Lights, cfg.LightStyle = p.art.config.Lights, p.art.config.LightStyle
	p.art.dirty = false
	changed(false)
}

func (p *panel) sceneScale() float64 { return .51 + float64(cfg.DecorSize)*.0033 }
func (p *panel) scenePoint(x, y int) vector {
	s := p.sceneScale()
	return vector{float64(x-int(preview.left)) / s, float64(y-int(preview.top)) / s}
}

func (p *panel) advance(dt float64, erase, gust bool) float64 {
	x, y := int(p.pointer.x), int(p.pointer.y)
	inside := preview.contains(x, y) && p.tracking
	v := vector{float64(x - int(preview.left)), float64(y - int(preview.top))}
	if cfg.LiveWallpaper {
		mx, my := 0.0, 0.0
		if inside && cfg.WallpaperCursor {
			mx, my = v.x*2/float64(preview.w())-1, v.y*2/float64(preview.h())-1
		}
		p.wallpaperMotion.advance(dt, mx, my)
	}
	brush := p.brushTracking.stroke(v, inside && erase, erasePixels(cfg)*.56)
	p.snow.eraser = brush
	p.festival.tick(dt, preview.w(), preview.h(), cfg.ShootingStars, cfg.SaluteSize)
	p.navPosition += (float64(p.tab) - p.navPosition) * (1 - math.Exp(-16*dt))
	if len(p.oldPixels) > 0 {
		p.themeFade = min(1, p.themeFade+dt*3.4)
		if p.themeFade == 1 {
			p.oldPixels = nil
		}
	}
	p.previewFog.tick(dt, preview.w(), preview.h(), cfg, brush)
	on := inside && cfg.Interactive && cfg.Push > 0 && !erase
	breeze := snowBreeze{v.x, v.y, 48 + float64(cfg.Push)*.23, 350 + 13*float64(cfg.Push), on}
	if gust && on {
		breeze.radius *= 1.45
		breeze.strength *= 2.4
	}
	var edges [2]ledge
	if cfg.Ground {
		edges[0] = ledge{left: 0, right: preview.w(), y: preview.h() - 2}
	}
	count := 0
	if cfg.Density > 0 {
		count = 12 + cfg.Density*13/10
	}
	scale := p.sceneScale()
	p.art.apply(cfg, float64(preview.w())/scale, float64(preview.h())/scale)
	p.art.tick(dt, p.scenePoint(x, y), inside || p.previewDrag, p.previewDrag, gust)
	now := time.Now()
	for _, e := range p.art.events {
		cleaningSound.effect(e.kind, now)
	}
	p.art.events = p.art.events[:0]
	if p.festival.burstSound {
		cleaningSound.effect(soundSaluteBurst, now)
	}
	if p.festival.starSound {
		cleaningSound.effect(soundStar, now)
	}
	p.commitPreview()
	p.snow.obstacles = p.art.snowObstacles(scale, vector{})
	p.snow.stepOn(dt, preview.w(), preview.h(), count, cfg, breeze, edges)
	if !p.brushTracking.moved {
		return 0
	}
	return p.snow.cleaned
}

func (p *panel) previewImage(w, h int) {
	prior := p.basePixels
	p.previewBuffer.close()
	p.previewBuffer = newSurface(w, h)
	p.cachedWallpaper, p.cachedFit = cfg.Wallpaper, cfg.Fit
	p.basePixels = nil
	if p.previewBuffer == nil {
		return
	}
	p.basePixels = make([]uint32, w*h)
	p.oldPixels = nil
	if len(prior) == len(p.basePixels) {
		p.oldPixels = prior
		p.themeFade = 0
	}
	p.wallpaperArt, _ = makeWallpaperImage(backgrounds[cfg.Wallpaper], w, h, cfg.Fit, cfg.Wallpaper)
	if p.wallpaperArt == nil {
		for i := range p.basePixels {
			p.basePixels[i] = 0xff183144
		}
	}
}

func (p *panel) paintLive(c canvas) {
	r := c.scaled(preview)
	if p.previewBuffer == nil || p.cachedWallpaper != cfg.Wallpaper || p.cachedFit != cfg.Fit {
		p.previewImage(preview.w(), preview.h())
	}
	b := p.previewBuffer
	c.card(preview, 20, cardEdge, card)
	if b == nil {
		return
	}
	g("GdiFlush")
	if p.wallpaperArt != nil {
		if cfg.LiveWallpaper {
			p.wallpaperArt.render(p.basePixels, p.wallpaperMotion, cfg.WallpaperMotion, cfg.WallpaperSnow, 0)
		} else {
			p.wallpaperArt.still(p.basePixels)
		}
	}
	copy(b.pixels, p.basePixels)
	if len(p.oldPixels) == len(b.pixels) {
		x := p.themeFade
		alpha := uint32(255 * x * x * (3 - 2*x))
		for i, old := range p.oldPixels {
			b.pixels[i] = over(old, p.basePixels[i], alpha)
		}
	}
	s := sprite{b.pixels, b.w, b.h, float64(b.w) / float64(preview.w())}
	scale := p.sceneScale()
	p.art.apply(cfg, float64(b.w)/scale, float64(b.h)/scale)
	if cfg.Fog && cfg.FogAmount > 0 {
		p.previewFog.draw(b.pixels, mix(cfg.theme().snow, 0xc6e1ed, .48), true)
	}
	p.festival.draw(func(x, y float64, col uint32, a int) {
		if a > 0 {
			s.ellipse(x, y, 1.1, 1.1, col, a)
		}
	})
	p.art.paint(sprite{b.pixels, b.w, b.h, scale})
	p.paintPreviewSnow(s)
	if b := p.snow.eraser; b.active {
		for n := 0; n < 110; n++ {
			if n%7 > 4 {
				continue
			}
			angle := 2 * math.Pi * float64(n) / 110
			x, y := b.to.x+b.radius*math.Cos(angle), b.to.y+b.radius*math.Sin(angle)
			s.ellipse(x, y, 1, 1, 0x2c748c, 206)
		}
	}

	region := g("CreateRoundRectRgn", uintptr(r.left), uintptr(r.top), uintptr(r.right), uintptr(r.bottom), uintptr(p.scale(38)), uintptr(p.scale(38)))
	g("SelectClipRgn", c.dc, region)
	if r.w() == b.w && r.h() == b.h {
		g("BitBlt", c.dc, uintptr(r.left), uintptr(r.top), uintptr(r.w()), uintptr(r.h()), b.dc, 0, 0, 0xcc0020)
	} else {
		g("SetStretchBltMode", c.dc, 4)
		g("StretchBlt", c.dc, uintptr(r.left), uintptr(r.top), uintptr(r.w()), uintptr(r.h()), b.dc, 0, 0, uintptr(b.w), uintptr(b.h), 0xcc0020)
	}
	g("SelectClipRgn", c.dc, 0)
	if region != 0 {
		g("DeleteObject", region)
	}
	c.rounded(bounds(45, 168, 142, 28), 10, 0x152a38)
	c.circle(59, 182, 3, accent)
	c.text(70, 168, 112, 28, 12, 650, titleColor, "Живое превью", 0)
	label := backgroundNames[cfg.Wallpaper]
	if holidayOn {
		label = "Статичные обои"
		if animatedWallpaperWanted() && len(liveDesktop.layers) > 0 {
			label = "Живые обои включены"
		}
	}
	c.rounded(bounds(306, 168, 185, 28), 10, 0x152a38)
	c.text(313, 168, 171, 28, 12, 600, accent, label, 1|0x8000)
}

func (p *panel) paintPreviewSnow(s sprite) {
	count := 0
	if cfg.Density > 0 {
		count = min(len(p.snow.flakes), 12+cfg.Density*13/10)
	}
	for _, f := range p.snow.flakes[:count] {
		r := (.48 + f.depth*1.25) * (.62 + float64(cfg.Size)*.015)
		a := int(100 + f.depth*151)
		if cfg.Crystals && f.depth > .91 {
			s.star(f.x, f.y, r+1.6, cfg.theme().snow)
		} else {
			s.ellipse(f.x, f.y, r, r, cfg.theme().snow, a)
		}
	}
	for _, f := range p.snow.spray {
		s.ellipse(f.x, f.y, 1.25, 1.25, cfg.theme().snow, int(min(1, f.phase*4)*230))
	}
	for _, bank := range p.snow.banks {
		bank.paint(cfg.theme(), func(x, y int, col uint32, a int) {
			if x >= 0 && x < s.w && y >= 0 && y < s.h {
				s.blend(x, y, col, a)
			}
		})
	}
}
