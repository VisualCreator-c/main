package main

import (
	"math"
	"time"
	"unsafe"
)

type monitorInfo struct {
	size       uint32
	area, work rect
	flags      uint32
}

type overlay struct {
	window        uintptr
	area, work    rect
	buf           *surface
	snow          snowfall
	touched       []int
	shown         bool
	zorderElapsed float64
	dense         bool
	fog           condensation
	fogPixels     []uint32
	fogAge        float64
	color         uint32
	festival      festival
}

var overlays []*overlay
var snowStackChanged bool
var monitorCollector = callback(func(monitor, _, _, _ uintptr) uintptr {
	info := monitorInfo{size: 40}
	if u("GetMonitorInfoW", monitor, uintptr(unsafe.Pointer(&info))) != 0 {
		o := &overlay{area: info.area, work: info.work}
		o.window = makeWindow(0x080800A8, "Sever.Overlay", "", 0x80000000, int(o.area.left), int(o.area.top), o.area.w(), o.area.h())
		if o.window != 0 {
			overlays = append(overlays, o)
		}
	}
	return 1
})

func resetDisplays() {
	for _, o := range overlays {
		u("DestroyWindow", o.window)
		o.buf.close()
	}
	overlays = nil
	if desktopEffectsOn() {
		u("EnumDisplayMonitors", 0, 0, monitorCollector, 0)
	}
}

func (o *overlay) hide() {
	if o.shown {
		u("ShowWindow", o.window, 0)
		o.shown = false
	}
}

func foregroundWindowRect() (uintptr, rect) {
	h := u("GetForegroundWindow")
	if desktopInFront(h) || h == mainWindow || u("IsZoomed", h) != 0 {
		return 0, rect{}
	}
	var r rect
	if call(dwm, "DwmGetWindowAttribute", h, 9, uintptr(unsafe.Pointer(&r)), 16) != 0 {
		u("GetWindowRect", h, uintptr(unsafe.Pointer(&r)))
	}
	return h, r
}

func desktopFrame(dt float64, cursor point, cursorOK, gust bool, brush eraseStroke, blockers []rect) (string, float64) {
	if !desktopEffectsOn() {
		return "Снег на паузе", 0
	}
	var target rect
	var owner uintptr
	if cfg.Caps && cfg.Active {
		owner, target = foregroundWindowRect()
	}
	drawn := 0
	cleared := 0.0
	for _, o := range overlays {
		if o.frame(dt, target, owner, cursor, cursorOK, gust, brush, blockers) {
			drawn++
		}
		if cfg.Active {
			cleared += o.snow.cleaned
		}
	}
	if drawn == 0 {
		return "Слой рабочего стола недоступен", 0
	}
	if cfg.Fog && cfg.Active {
		return "Снег и запотевание включены", cleared
	}
	if cfg.Fog {
		return "Запотевание включено · снег на паузе", cleared
	}
	if cfg.Active {
		return "Снег включён", cleared
	}
	return "Эффекты рабочего стола включены", cleared
}

func (o *overlay) frame(dt float64, window rect, owner uintptr, cursor point, cursorOK, gust bool, brush eraseStroke, blockers []rect) bool {
	if o.buf == nil {
		o.buf = newSurface(o.area.w(), o.area.h())
	}
	if o.buf == nil {
		return false
	}
	shift := vector{float64(o.area.left), float64(o.area.top)}
	brush.from.x -= shift.x
	brush.from.y -= shift.y
	brush.to.x -= shift.x
	brush.to.y -= shift.y
	o.color = cfg.theme().snow
	hasFog := cfg.Fog && cfg.FogAmount > 0
	o.fog.tick(dt, o.buf.w, o.buf.h, cfg, brush)
	dense := hasFog || (cfg.Active && (cfg.DeepSnow || o.snow.deepBanks()))
	if hasFog {
		if o.fogPixels == nil {
			o.fogPixels = make([]uint32, len(o.buf.pixels))
			o.fogAge = 1
		}
		o.fogAge += dt
		estimate := .10
		if brush.active {
			estimate = .047
		}
		if o.fogAge >= estimate {
			o.fog.draw(o.fogPixels, mix(o.color, 0xc6e1ed, .48), false)
			o.fogAge = 0
		}
		copy(o.buf.pixels, o.fogPixels)
	} else if o.dense || dense {
		clear(o.buf.pixels)
		o.fogPixels = nil
	} else {
		for _, i := range o.touched {
			o.buf.pixels[i] = 0
		}
	}
	o.dense = dense
	o.touched = o.touched[:0]
	if cfg.Active {
		o.drawSnow(dt, window, owner, cursor, cursorOK, gust, brush)
	}
	o.drawFestival(dt, blockers)
	if brush.active {
		o.drawEraser(brush)
	}
	if len(o.touched) == 0 && !dense {
		o.hide()
		return true
	}
	if !o.buf.present(o.window, o.area.left, o.area.top) {
		o.hide()
		return false
	}
	o.zorderElapsed += dt
	if !o.shown || o.zorderElapsed > .65 || u("IsWindowVisible", o.window) == 0 || u("IsIconic", o.window) != 0 {
		topmost(o.window)
		snowStackChanged = true
		o.shown = true
		o.zorderElapsed = 0
	}
	return true
}

func (o *overlay) drawSnow(dt float64, window rect, owner uintptr, cursor point, cursorOK, gust bool, brush eraseStroke) {
	o.snow.eraser = brush
	count := 25 + cfg.Density*3
	if cfg.Density == 0 {
		count = 0
	}
	resolution := math.Sqrt(float64(o.area.w()) * float64(o.area.h()) / (1920 * 1080))
	count = min(580, int(float64(count)*resolution))
	edges := [2]ledge{}
	if cfg.Ground {
		edges[0] = ledge{left: 0, right: o.area.w(), y: int(o.work.bottom-o.area.top) - 2}
	}
	if cfg.Caps && window.w() > 100 && window.h() > 100 && window.top >= o.area.top+10 && window.top < o.area.bottom {
		edges[1] = ledge{left: max(0, int(window.left-o.area.left)+6), right: min(o.area.w(), int(window.right-o.area.left)-6), y: int(window.top-o.area.top) + 2, owner: owner}
	}
	breeze := snowBreeze{x: float64(cursor.x - o.area.left), y: float64(cursor.y - o.area.top), radius: 52 + float64(cfg.Push)*.62,
		strength: 280 + float64(cfg.Push)*19, active: cfg.Interactive && cursorOK && cfg.Push > 0 && !brush.active}
	if gust {
		breeze.radius *= 1.62
		breeze.strength *= 2.55
	}
	o.snow.obstacles = [5]ledge{}
	d := &winterScene
	if d.visible && d.scale > 0 {
		o.snow.obstacles = d.art.snowObstacles(d.scale, vector{float64(d.area.left - o.area.left), float64(d.area.top - o.area.top)})
		for i, a := range d.actors {
			if !a.shown {
				o.snow.obstacles[i] = ledge{}
			}
		}
	}
	particles := o.snow.stepOn(dt, o.area.w(), o.area.h(), count, cfg, breeze, edges)
	for _, bank := range o.snow.banks {
		o.drawBank(bank)
	}
	for _, f := range particles {
		o.drawFlake(f, resolution, false)
	}
	for _, f := range o.snow.spray {
		o.drawFlake(f, resolution, true)
	}
}

func (o *overlay) drawBank(bank snowbank) {
	bank.paint(cfg.theme(), o.putColor)
}

func (o *overlay) drawFlake(f flake, resolution float64, spray bool) {
	r := (.58 + f.depth*1.6) * (.53 + float64(cfg.Size)*.023) * min(1.75, max(.8, resolution))
	a := int(82 + f.depth*155)
	if spray {
		r = max(.6, r*.64)
		a = int(float64(a) * min(1, f.phase*3.5))
	}
	x, y := int(f.x), int(f.y)
	if cfg.Crystals && !spray && f.depth > .87 && r > 2.5 {
		o.drawCrystal(x, y, r, f.phase+o.snow.elapsed*(.3+f.depth*.42), a)
		return
	}
	n := int(math.Ceil(r + .3))
	for dy := -n; dy <= n; dy++ {
		for dx := -n; dx <= n; dx++ {
			coverage := r + .51 - math.Sqrt(float64(dx*dx)+float64(dy*dy)*.81)
			if coverage > 0 {
				o.put(x+dx, y+dy, int(float64(a)*math.Pow(min(1, coverage), 1.34)))
			}
		}
	}
}

func (o *overlay) drawCrystal(x, y int, r, angle float64, a int) {
	for j := 0; j < 6; j++ {
		phase := angle + float64(j)*math.Pi/3
		dx, dy := math.Cos(phase), math.Sin(phase)
		for n := 1; n <= int(r*1.52); n++ {
			o.put(x+int(math.Round(dx*float64(n))), y+int(math.Round(dy*float64(n))), a)
		}
	}
	o.put(x, y, a)
}

// The DIB holds BGRA pixels with color channels premultiplied by alpha.
func (o *overlay) put(x, y, a int) { o.putColor(x, y, o.color, a) }

func (o *overlay) putColor(x, y int, tint uint32, a int) {
	if x < 0 || x >= o.buf.w || y < 0 || y >= o.buf.h || a == 0 {
		return
	}
	i := y*o.buf.w + x
	old := o.buf.pixels[i]
	if old == 0 && !o.dense {
		o.touched = append(o.touched, i)
	}
	o.buf.pixels[i] = over(old, tint, uint32(a))
}

func (o *overlay) drawEraser(b eraseStroke) {
	if b.to.x+b.radius < 0 || b.to.x-b.radius >= float64(o.buf.w) || b.to.y+b.radius < 0 || b.to.y-b.radius >= float64(o.buf.h) {
		return
	}
	const alpha = 145
	pixel := uint32(alpha)<<24 | uint32(40*alpha/255)<<16 | uint32(108*alpha/255)<<8 | uint32(131*alpha/255)
	steps := max(22, int(b.radius*1.6))
	for i := 0; i < steps; i++ {
		if i%9 > 5 {
			continue
		}
		a := float64(i) * 2 * math.Pi / float64(steps)
		x, y := int(math.Round(b.to.x+b.radius*math.Cos(a))), int(math.Round(b.to.y+b.radius*math.Sin(a)))
		if x < 0 || x >= o.buf.w || y < 0 || y >= o.buf.h {
			continue
		}
		index := y*o.buf.w + x
		if !o.dense && o.buf.pixels[index] == 0 {
			o.touched = append(o.touched, index)
		}
		o.buf.pixels[index] = pixel
	}
}

func (o *overlay) drawFestival(dt float64, blockers []rect) {
	o.festival.tick(dt, o.buf.w, o.buf.h, cfg.ShootingStars, cfg.SaluteSize)
	if len(o.festival.rockets) > 0 || len(o.festival.sparks) > 0 || o.festival.star.remaining > 0 {
		if o.festival.burstSound {
			cleaningSound.effect(soundSaluteBurst, time.Now())
		}
		if o.festival.starSound {
			cleaningSound.effect(soundStar, time.Now())
		}
	}
	o.festival.draw(func(x, y float64, col uint32, a int) {
		if a <= 0 {
			return
		}
		cx, cy := int(x), int(y)
		for dy := -1; dy <= 1; dy++ {
			for dx := -1; dx <= 1; dx++ {
				if dx*dx+dy*dy > 1 {
					continue
				}
				px, py := cx+dx, cy+dy
				if px < 0 || px >= o.buf.w || py < 0 || py >= o.buf.h {
					continue
				}
				blocked := false
				for _, b := range blockers {
					if b.contains(px+int(o.area.left), py+int(o.area.top)) {
						blocked = true
						break
					}
				}
				if blocked {
					continue
				}
				alpha := a
				if dx != 0 || dy != 0 {
					alpha = a / 4
				}
				i := py*o.buf.w + px
				old := o.buf.pixels[i]
				if old == 0 && !o.dense {
					o.touched = append(o.touched, i)
				}
				o.buf.pixels[i] = over(old, col, uint32(alpha))
			}
		}
	})
}
