package main

import (
	"fmt"
	"math"
	"syscall"
	"time"
	"unsafe"
)

type actorWindow struct {
	window uintptr
	buffer *surface
	anchor vector
	shown  bool
}

type desktopScene struct {
	actors                          [actorCount]actorWindow
	area                            rect
	scale                           float64
	ready, visible                  bool
	enabled, shown, blocked, failed int
	zorderAge                       float64
	art                             decorations
	zones                           []sceneZone
	layers                          [actorCount]int
}

var winterScene desktopScene

type sceneMonitor struct {
	size       uint32
	area, work rect
	flags      uint32
	name       [32]uint16
}

var sceneMonitors []sceneMonitor
var collectSceneMonitors = callback(func(monitor, _, _, _ uintptr) uintptr {
	var m sceneMonitor
	m.size = uint32(unsafe.Sizeof(m))
	ok := u("GetMonitorInfoW", monitor, uintptr(unsafe.Pointer(&m))) != 0
	if !ok {
		m.size = 40
		ok = u("GetMonitorInfoW", monitor, uintptr(unsafe.Pointer(&m))) != 0
	}
	if ok && m.work.w() >= 200 && m.work.h() >= 144 {
		sceneMonitors = append(sceneMonitors, m)
	}
	return 1
})

func (d *desktopScene) index(h uintptr) int {
	if h != 0 {
		for i, actor := range d.actors {
			if actor.window == h {
				return i
			}
		}
	}
	return -1
}

func desktopInFront(h uintptr) bool {
	if h == 0 || h == u("GetDesktopWindow") || h == u("GetShellWindow") || winterScene.index(h) >= 0 {
		return true
	}
	var name [128]uint16
	u("GetClassNameW", h, uintptr(unsafe.Pointer(&name[0])), uintptr(len(name)))
	switch syscall.UTF16ToString(name[:]) {
	case "Progman", "WorkerW", "SHELLDLL_DefView", "Shell_TrayWnd", "Shell_SecondaryTrayWnd":
		return true
	default:
		return false
	}
}

func (d *desktopScene) open() {
	sceneMonitors = sceneMonitors[:0]
	u("EnumDisplayMonitors", 0, 0, collectSceneMonitors, 0)
	if len(sceneMonitors) == 0 {
		var work rect
		w, h := int(u("GetSystemMetrics", 0)), int(u("GetSystemMetrics", 1))
		if w < 200 || h < 144 {
			return
		}
		area := bounds(0, 0, w, h)
		if u("SystemParametersInfoW", 0x0030, 0, uintptr(unsafe.Pointer(&work)), 0) == 0 || work.w() < 200 || work.h() < 144 {
			work = area
		}
		sceneMonitors = append(sceneMonitors, sceneMonitor{area: area, work: work, flags: 1})
	}
	for i, m := range sceneMonitors {
		if m.flags&1 != 0 {
			sceneMonitors[0], sceneMonitors[i] = m, sceneMonitors[0]
			break
		}
	}
	d.area = sceneMonitors[0].work
	d.scale = min(1.65, max(.68, float64(d.area.w())/1670)) * (.66 + float64(cfg.DecorSize)*.0068)
	for _, m := range sceneMonitors {
		d.scale = min(d.scale, float64(m.work.h())/320)
	}
	if d.scale < .28 {
		return
	}
	d.zones = make([]sceneZone, 0, len(sceneMonitors))
	for _, m := range sceneMonitors {
		d.zones = append(d.zones, sceneZone{name: syscall.UTF16ToString(m.name[:]), x: float64(m.work.left-d.area.left) / d.scale, y: float64(m.work.top-d.area.top) / d.scale, w: float64(m.work.w()) / d.scale, h: float64(m.work.h()) / d.scale})
	}

	d.art = newDecorations()
	d.updateModel()
	d.ready = true
}

func (d *desktopScene) updateModel() {
	if d.scale <= 0 {
		return
	}
	d.art.applyZones(cfg, d.zones)
}

func (a *actorWindow) open(i int, d *desktopScene) bool {
	w, h := actorCanvasSize(i)
	a.anchor = vector{w / 2, h - 27}
	width, height := int(math.Ceil(w*d.scale)), int(math.Ceil(h*d.scale))
	a.window = makeWindow(0x08080088, "Sever.Decorations", "", 0x80000000, int(d.area.left), int(d.area.top), width, height)
	if a.window == 0 {
		return false
	}
	uintOff := uint32(1)
	call(dwm, "DwmSetWindowAttribute", a.window, 2, uintptr(unsafe.Pointer(&uintOff)), 4)
	a.buffer = newSurface(width, height)
	if a.buffer == nil {
		a.close()
		return false
	}
	return true
}

func actorCanvasSize(i int) (float64, float64) {
	switch i {
	case petActor:
		return 505, 310
	case treeActor:
		return 273, 346
	default:
		return 261, 192
	}
}

func (a *actorWindow) close() {
	if a.window != 0 {
		u("DestroyWindow", a.window)
	}
	a.buffer.close()
	*a = actorWindow{}
}

func (d *desktopScene) close() {
	for i := range d.actors {
		d.actors[i].close()
	}
	*d = desktopScene{}
}

func (d *desktopScene) cursor(p point) vector {
	return vector{float64(p.x-d.area.left) / d.scale, float64(p.y-d.area.top) / d.scale}
}

func (d *desktopScene) frame(dt float64, cursor point, cursorOK, gust bool, blockers []rect) {
	d.visible = false
	d.enabled, d.shown, d.blocked, d.failed = 0, 0, 0, 0
	if !d.ready || !cfg.Decorations {
		return
	}
	d.zorderAge += dt
	d.updateModel()
	d.art.tick(dt, d.cursor(cursor), cursorOK, d.art.held >= 0 && keyDown(1), gust)
	d.commit()
	for i := range d.actors {
		a := &d.actors[i]
		if !d.art.enabled(i) {
			a.hide()
			continue
		}
		d.enabled++
		if a.window == 0 && !a.open(i, d) {
			d.failed++
			continue
		}
		pos := d.art.pos[i]
		x := d.area.left + int32(math.Round((pos.x-a.anchor.x)*d.scale))
		y := d.area.top + int32(math.Round((pos.y-a.anchor.y)*d.scale))
		clip := bounds(int(x), int(y), a.buffer.w, a.buffer.h)
		hidden := false
		for _, blocker := range blockers {
			if enclosed(clip, blocker) {
				hidden = true
				break
			}
		}
		if hidden {
			d.blocked++
			a.hide()
			continue
		}
		clear(a.buffer.pixels)
		d.art.paintActor(sprite{a.buffer.pixels, a.buffer.w, a.buffer.h, d.scale}, i, a.anchor.x, a.anchor.y)
		if !a.buffer.excludeCovered(x, y, blockers) {
			d.blocked++
			a.hide()
			continue
		}
		if !a.buffer.present(a.window, x, y) {
			d.failed++
			a.hide()
			continue
		}
		if !a.shown || u("IsWindowVisible", a.window) == 0 || u("IsIconic", a.window) != 0 {
			topmost(a.window)
			if u("IsWindowVisible", a.window) == 0 {
				u("ShowWindow", a.window, 8) // SW_SHOWNA
			}
			a.shown = u("IsWindowVisible", a.window) != 0 && u("IsIconic", a.window) == 0
			d.zorderAge = 1
		}
		if a.shown {
			d.shown++
		} else {
			d.failed++
		}
		d.visible = d.shown > 0
	}
	now := time.Now()
	for _, e := range d.art.events {
		if d.actors[e.from].shown {
			cleaningSound.effect(e.kind, now)
		}
	}
	d.art.events = d.art.events[:0]
}

func (a *actorWindow) hide() {
	if a.window != 0 && a.shown {
		u("ShowWindow", a.window, 0)
		a.shown = false
	}
}

func sceneProc(h uintptr, m uint32, w, l uintptr) uintptr {
	d := &winterScene
	switch m {
	case 0x0021:
		return 3 // Deliver the click without taking focus.
	case 0x0201, 0x0205, 0x0202:
		i := d.index(h)
		if i < 0 || !d.ready {
			return 0
		}
		if p, ok := cursorPosition(); ok {
			pos := d.cursor(p)
			switch m {
			case 0x0201:
				d.art.press(i, pos)
				d.commit()
			case 0x0205:
				d.art.secondary(i, pos)
				d.commit()
			case 0x0202:
				d.art.move(pos)
				d.art.release()
				d.commit()
			}
		}
		return 0
	}
	return u("DefWindowProcW", h, uintptr(m), w, l)
}

func (d *desktopScene) commit() {
	if !d.art.dirty {
		return
	}
	cfg.Positions, cfg.Objects = d.art.config.Positions, d.art.config.Objects
	cfg.ActorOrder = d.art.config.ActorOrder
	cfg.Lights, cfg.LightStyle = d.art.config.Lights, d.art.config.LightStyle
	d.art.dirty = false
	changed(false)
}

func (d *desktopScene) raise(force bool) {
	order := cfg.ActorOrder
	if !d.visible || (!force && d.zorderAge < .65 && d.layers == order) {
		return
	}
	d.zorderAge = 0
	d.layers = order
	for _, i := range order {
		a := d.actors[i]
		if a.shown {
			topmost(a.window)
		}
	}
}

func (d *desktopScene) status() string {
	switch {
	case !cfg.Decorations:
		return "Украшения выключены."
	case !d.ready:
		return "Не удалось определить рабочую область."
	case !cfg.Snowman && !cfg.Tree && !cfg.Gifts:
		return "Включи хотя бы одну фигурку: снеговика, ёлку или подарки."
	case d.shown > 0 && d.shown == d.enabled:
		return fmt.Sprintf("На рабочем столе видны все фигурки (%d).", d.shown)
	case d.shown > 0:
		return fmt.Sprintf("Видно фигурок: %d из %d.", d.shown, d.enabled)
	case d.failed > 0:
		return "Windows не показала слой украшений."
	case d.blocked > 0:
		return "Фигурки закрыты окнами. Нажми Win + D."
	default:
		return "Украшения готовятся к показу."
	}
}
