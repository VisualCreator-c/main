package main

import (
	"math"
	"time"
	"unsafe"
)

const liveWallpaperClass = "Sever.LiveWallpaper"

const (
	windowNext     = 2
	backgroundSet  = 0x052c
	liveWallpaperZ = 0x0010 // SWP_NOACTIVATE
)

type wallpaperHost struct {
	parent, icons, worker uintptr
}

func childOf(parent uintptr, class string) uintptr {
	return u("FindWindowExW", parent, 0, uintptr(unsafe.Pointer(wide(class))), 0)
}

func sameWindowProcess(a, b uintptr) bool {
	var pa, pb uint32
	u("GetWindowThreadProcessId", a, uintptr(unsafe.Pointer(&pa)))
	u("GetWindowThreadProcessId", b, uintptr(unsafe.Pointer(&pb)))
	return pa != 0 && pa == pb
}

func detectWallpaperHost(shellWindow uintptr) wallpaperHost {
	if shellWindow == 0 {
		return wallpaperHost{}
	}
	if icons := childOf(shellWindow, "SHELLDLL_DefView"); icons != 0 {
		worker := childOf(shellWindow, "WorkerW")
		if worker != 0 && u("GetWindowLongPtrW", icons, ^uintptr(19))&windowLayered != 0 {
			return wallpaperHost{parent: shellWindow, icons: icons, worker: worker}
		}
	}
	for top, n := u("GetTopWindow", 0), 0; top != 0 && n < 2048; top, n = u("GetWindow", top, windowNext), n+1 {
		class := nativeWindowClass(top)
		if (class != "WorkerW" && class != "Progman") || childOf(top, "SHELLDLL_DefView") == 0 || !sameWindowProcess(top, shellWindow) {
			continue
		}
		// The classic shell uses a separate top-level WorkerW behind the icon window.
		for behind, k := u("GetWindow", top, windowNext), 0; behind != 0 && k < 96; behind, k = u("GetWindow", behind, windowNext), k+1 {
			if nativeWindowClass(behind) != "WorkerW" || !sameWindowProcess(behind, shellWindow) {
				continue
			}
			if childOf(behind, "SHELLDLL_DefView") != 0 {
				break
			}
			var r rect
			if u("IsWindowVisible", behind) != 0 && u("GetWindowRect", behind, uintptr(unsafe.Pointer(&r))) != 0 && r.w() > 100 && r.h() > 100 {
				return wallpaperHost{parent: behind, worker: behind}
			}
		}
	}
	return wallpaperHost{}
}

func findWallpaperHost() wallpaperHost {
	progman := u("FindWindowW", uintptr(unsafe.Pointer(wide("Progman"))), 0)
	if progman == 0 {
		return wallpaperHost{}
	}
	if host := detectWallpaperHost(progman); host.parent != 0 {
		return host
	}
	// Explorer only splits its background and icon layers when asked to raise the desktop.
	// Limit broadcasts so an unresponsive shell never blocks the application for long.
	var ignored uintptr
	for _, args := range [][2]uintptr{{0x0d, 0}, {0x0d, 1}, {0, 0}} {
		if u("SendMessageTimeoutW", progman, backgroundSet, args[0], args[1], 2, 120, uintptr(unsafe.Pointer(&ignored))) == 0 {
			break
		}
		if host := detectWallpaperHost(progman); host.parent != 0 {
			return host
		}
	}
	return wallpaperHost{}
}

func (h wallpaperHost) acceptsChild() bool {
	if h.parent == 0 || u("IsWindow", h.parent) == 0 || u("IsWindow", h.worker) == 0 {
		return false
	}
	if h.icons == 0 {
		return childOf(h.parent, "SHELLDLL_DefView") == 0
	}
	return u("GetParent", h.icons) == h.parent && u("GetParent", h.worker) == h.parent
}

type wallpaperLayer struct {
	window     uintptr
	area, work rect
	image      *wallpaperImage
	buf        *surface
	motion     wallpaperMotion
}

type desktopWallpaper struct {
	host          wallpaperHost
	layers        []*wallpaperLayer
	checked, next time.Time
	frame         time.Time
	theme, fit    int
	eco           bool
}

var liveDesktop desktopWallpaper

func animatedWallpaperWanted() bool { return holidayOn && cfg.LiveWallpaper }

func (d *desktopWallpaper) close() {
	for _, layer := range d.layers {
		if u("IsWindow", layer.window) != 0 {
			u("DestroyWindow", layer.window)
		}
		layer.buf.close()
	}
	*d = desktopWallpaper{}
}

func newWallpaperWindow(host wallpaperHost, area rect) uintptr {
	var restore uintptr
	getContext := user.NewProc("GetWindowDpiAwarenessContext")
	setContext := user.NewProc("SetThreadDpiAwarenessContext")
	if getContext.Find() == nil && setContext.Find() == nil {
		context, _, _ := getContext.Call(host.parent)
		if context != 0 {
			restore, _, _ = setContext.Call(context)
			if restore != 0 {
				defer setContext.Call(restore)
			}
		}
	}
	tl, br := point{area.left, area.top}, point{area.right, area.bottom}
	toLogical := user.NewProc("PhysicalToLogicalPointForPerMonitorDPI")
	if toLogical.Find() == nil {
		toLogical.Call(host.parent, uintptr(unsafe.Pointer(&tl)))
		toLogical.Call(host.parent, uintptr(unsafe.Pointer(&br)))
	}
	if u("ScreenToClient", host.parent, uintptr(unsafe.Pointer(&tl))) == 0 || u("ScreenToClient", host.parent, uintptr(unsafe.Pointer(&br))) == 0 {
		return 0
	}
	const passiveLayer = windowLayered | 0x20 | 0x08000000
	const childStyle = 0x40000000 | 0x04000000 // WS_CHILD | WS_CLIPSIBLINGS
	w := u("CreateWindowExW", passiveLayer, uintptr(unsafe.Pointer(wide(liveWallpaperClass))), 0, childStyle,
		uintptr(tl.x), uintptr(tl.y), uintptr(br.x-tl.x), uintptr(br.y-tl.y), host.parent, 0, instance, 0)
	if w == 0 {
		return 0
	}
	if u("SetLayeredWindowAttributes", w, 0, 255, 2) == 0 || !host.putBehindIcons(w) {
		u("DestroyWindow", w)
		return 0
	}
	return w
}

func (h wallpaperHost) putBehindIcons(window uintptr) bool {
	after := h.icons
	if after == 0 {
		after = 1 // HWND_BOTTOM in the classic WorkerW.
	}
	return u("SetWindowPos", window, after, 0, 0, 0, 0, liveWallpaperZ|3) != 0
}

func renderWallpaperSize(w, h int, eco bool) (int, int) {
	limit, area := 1440.0, 800000.0
	if eco {
		limit, area = 980, 360000
	}
	scale := min(1, limit/float64(max(w, h)), math.Sqrt(area/(float64(w)*float64(h))))
	return max(1, int(math.Round(float64(w)*scale))), max(1, int(math.Round(float64(h)*scale)))
}

func (d *desktopWallpaper) open(now time.Time) {
	d.next = now.Add(3 * time.Second)
	d.host = findWallpaperHost()
	if !d.host.acceptsChild() {
		return
	}
	d.theme, d.fit, d.eco = cfg.Wallpaper, cfg.Fit, cfg.Eco
	sceneMonitors = sceneMonitors[:0]
	u("EnumDisplayMonitors", 0, 0, collectSceneMonitors, 0)
	for _, monitor := range sceneMonitors {
		area := monitor.area
		w, h := renderWallpaperSize(area.w(), area.h(), d.eco)
		image, err := makeWallpaperImage(backgrounds[d.theme], w, h, d.fit, d.theme)
		if err != nil {
			continue
		}
		buf := newSurface(w, h)
		if buf == nil {
			continue
		}
		window := newWallpaperWindow(d.host, area)
		if window == 0 {
			buf.close()
			continue
		}
		layer := &wallpaperLayer{window: window, area: area, work: monitor.work, image: image, buf: buf}
		layer.image.still(buf.pixels)
		d.layers = append(d.layers, layer)
		u("ShowWindow", window, 4)
	}
	d.checked = now
}

func (d *desktopWallpaper) checkLayers(now time.Time) {
	if now.Sub(d.checked) < time.Second || len(d.layers) == 0 {
		return
	}
	d.checked = now
	if !d.host.acceptsChild() {
		d.close()
		return
	}
	for _, layer := range d.layers {
		if u("GetParent", layer.window) != d.host.parent || !d.host.putBehindIcons(layer.window) {
			d.close()
			return
		}
	}
}

func (d *desktopWallpaper) tick(now time.Time, pointer point, pointerOK bool, blockers []rect) {
	if !animatedWallpaperWanted() {
		if d.host.parent != 0 || !d.next.IsZero() {
			d.close()
		}
		return
	}
	if len(d.layers) > 0 && (d.theme != cfg.Wallpaper || d.fit != cfg.Fit || d.eco != cfg.Eco) {
		d.close()
	}
	d.checkLayers(now)
	if len(d.layers) == 0 && !now.Before(d.next) {
		d.open(now)
	}
	if len(d.layers) == 0 {
		return
	}
	interval := 26 * time.Millisecond
	if d.eco {
		interval = 54 * time.Millisecond
	}
	delta := now.Sub(d.frame)
	if delta < interval {
		return
	}
	d.frame = now
	if delta > 160*time.Millisecond {
		delta = interval
	}
	for i, layer := range d.layers {
		if !wallpaperCovered(layer.work, blockers) {
			layer.paintFrame(delta.Seconds(), pointer, pointerOK, blockers, i)
		}
	}
}

func wallpaperCovered(area rect, blockers []rect) bool {
	for _, blocker := range blockers {
		if enclosed(area, blocker) {
			return true
		}
	}
	return false
}

func (l *wallpaperLayer) paintFrame(dt float64, p point, pointerOK bool, blockers []rect, salt int) {
	mx, my := 0.0, 0.0
	if pointerOK && cfg.WallpaperCursor && l.area.contains(int(p.x), int(p.y)) {
		free := true
		for _, b := range blockers {
			if b.contains(int(p.x), int(p.y)) {
				free = false
				break
			}
		}
		if free {
			mx = (float64(p.x-l.area.left)/float64(l.area.w()))*2 - 1
			my = (float64(p.y-l.area.top)/float64(l.area.h()))*2 - 1
		}
	}
	l.motion.advance(dt, mx, my)
	g("GdiFlush")
	l.image.render(l.buf.pixels, l.motion, cfg.WallpaperMotion, cfg.WallpaperSnow, salt*37%len(backgroundFlakes))
	u("InvalidateRect", l.window, 0, 0)
}

func liveWallpaperProc(h uintptr, m uint32, w, l uintptr) uintptr {
	switch m {
	case 0x0021:
		return 3 // MA_NOACTIVATE
	case 0x0084:
		return ^uintptr(0) // HTTRANSPARENT
	case 0x0014:
		return 1
	case 0x000f:
		var paint paintStruct
		dc := u("BeginPaint", h, uintptr(unsafe.Pointer(&paint)))
		for _, layer := range liveDesktop.layers {
			if layer.window == h && dc != 0 {
				var r rect
				u("GetClientRect", h, uintptr(unsafe.Pointer(&r)))
				g("SetStretchBltMode", dc, 4)
				g("StretchBlt", dc, 0, 0, uintptr(r.w()), uintptr(r.h()), layer.buf.dc, 0, 0, uintptr(layer.buf.w), uintptr(layer.buf.h), 0xcc0020)
				break
			}
		}
		u("EndPaint", h, uintptr(unsafe.Pointer(&paint)))
		return 0
	}
	return u("DefWindowProcW", h, uintptr(m), w, l)
}
