package main

import (
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

const appTitle = "Новогодний канун"

var callback = syscall.NewCallback
var instance, mainWindow, appIcon uintptr
var cfg settings
var ui panel
var trayReady, hotkeyReady, wipeHotkeyReady bool
var desktopBrush brushTracker
var taskbarCreated uint32
var frameTime time.Time
var saluteUntil time.Time
var windBefore bool
var lastError string

const trayEvent = 0x8001
const showPanel = 0x8002

func main() {
	runtime.LockOSThread()
	dpi := user.NewProc("SetProcessDpiAwarenessContext")
	if dpi.Find() == nil {
		dpi.Call(^uintptr(3))
	} else {
		u("SetProcessDPIAware")
	}
	mutexName := wide("Local\\Sever.DesktopSnow.v1")
	handle, _, mutexErr := kernel.NewProc("CreateMutexW").Call(0, 0, uintptr(unsafe.Pointer(mutexName)))
	if handle != 0 {
		defer k("CloseHandle", handle)
		if mutexErr == syscall.ERROR_ALREADY_EXISTS {
			h := u("FindWindowW", uintptr(unsafe.Pointer(wide("Sever.Panel"))), 0)
			if h != 0 {
				u("PostMessageW", h, showPanel, 0, 0)
			}
			return
		}
	}
	var err error
	cfg, err = loadSettings()
	if err != nil {
		lastError = "Не удалось прочитать настройки"
	}
	instance = k("GetModuleHandleW", 0)
	appIcon = u("LoadImageW", instance, 1, 1, 32, 32, 0)
	if appIcon == 0 {
		appIcon = u("LoadIconW", 0, 32512)
	}
	if !register("Sever.Panel", callback(windowProc)) || !register("Sever.Overlay", callback(overlayProc)) ||
		!register("Sever.Decorations", callback(sceneProc)) || !register("Sever.ProfileName", callback(profileProc)) ||
		!register(liveWallpaperClass, callback(liveWallpaperProc)) {
		errorMessage("Не удалось зарегистрировать окна приложения.")
		return
	}
	mainWindow = makeWindow(0, "Sever.Panel", appTitle, 0x00ca0000, 0x80000000, 0x80000000, 930, 672)
	if mainWindow == 0 {
		errorMessage("Не удалось создать окно настроек.")
		return
	}
	dark := uint32(1)
	call(dwm, "DwmSetWindowAttribute", mainWindow, 20, uintptr(unsafe.Pointer(&dark)), 4)
	ui.loadScene()
	resizePanel(mainWindow, nil)
	if err := restoreHoliday(); err != nil {
		lastError = "Обои прошлого сеанса ждут восстановления"
	}
	taskbarCreated = uint32(u("RegisterWindowMessageW", uintptr(unsafe.Pointer(wide("TaskbarCreated")))))
	trayReady = trayIcon(0)
	hotkeyReady = u("RegisterHotKey", mainWindow, 1, 0x4003, 0x53) != 0
	wipeHotkeyReady = u("RegisterHotKey", mainWindow, 2, 0x4003, 0x58) != 0
	resetDisplays()
	updateDecorations()
	u("ShowWindow", mainWindow, 5)
	updateTimer()
	if !trayReady {
		lastError = "Значок трея недоступен. Крестик закрывает приложение."
	}
	var msg message
	for {
		r := int32(u("GetMessageW", uintptr(unsafe.Pointer(&msg)), 0, 0, 0))
		if r <= 0 {
			break
		}
		if nameKeys(&msg) {
			continue
		}
		u("TranslateMessage", uintptr(unsafe.Pointer(&msg)))
		u("DispatchMessageW", uintptr(unsafe.Pointer(&msg)))
	}
}

func errorMessage(text string) {
	u("MessageBoxW", 0, uintptr(unsafe.Pointer(wide(text))), uintptr(unsafe.Pointer(wide(appTitle))), 0x10)
}

func register(name string, proc uintptr) bool {
	wc := windowClass{name: wide(name), proc: proc, instance: instance, icon: appIcon, smallIcon: appIcon, cursor: u("LoadCursorW", 0, 32512)}
	wc.size = uint32(unsafe.Sizeof(wc))
	return u("RegisterClassExW", uintptr(unsafe.Pointer(&wc))) != 0
}

func dpiFor(h uintptr) int {
	p := user.NewProc("GetDpiForWindow")
	if p.Find() == nil {
		d, _, _ := p.Call(h)
		if d != 0 {
			return int(d)
		}
	}
	return 96
}

func resizePanel(h uintptr, suggested *rect) {
	nativeDPI := dpiFor(h)
	ui.dpi = nativeDPI
	monitor := u("MonitorFromWindow", h, 2)
	if suggested != nil {
		monitor = u("MonitorFromRect", uintptr(unsafe.Pointer(suggested)), 2)
	}
	mi := monitorInfo{size: 40}
	hasMonitor := u("GetMonitorInfoW", monitor, uintptr(unsafe.Pointer(&mi))) != 0
	if hasMonitor {
		ui.dpi = max(50, min(nativeDPI, (mi.work.w()-24)*96/layoutWidth, (mi.work.h()-65)*96/layoutHeight))
	}
	r := bounds(0, 0, ui.scale(layoutWidth), ui.scale(layoutHeight))
	adjust := user.NewProc("AdjustWindowRectExForDpi")
	if adjust.Find() == nil {
		adjust.Call(uintptr(unsafe.Pointer(&r)), 0xca0000, 0, 0, uintptr(nativeDPI))
	} else {
		u("AdjustWindowRectEx", uintptr(unsafe.Pointer(&r)), 0xca0000, 0, 0)
	}
	x, y, flags := 0, 0, uintptr(0x16)
	if suggested != nil {
		x, y, flags = int(suggested.left), int(suggested.top), 0x14
	} else {
		if hasMonitor {
			x, y, flags = int(mi.work.left)+(mi.work.w()-r.w())/2, int(mi.work.top)+(mi.work.h()-r.h())/2, 0x14
		}
	}
	u("SetWindowPos", h, 0, uintptr(x), uintptr(y), uintptr(r.w()), uintptr(r.h()), flags)
}

type notifyIcon struct {
	size             uint32
	window           uintptr
	id, flags, msg   uint32
	icon             uintptr
	tip              [128]uint16
	state, stateMask uint32
	info             [256]uint16
	version          uint32
	title            [64]uint16
	infoFlags        uint32
	guid             [16]byte
	balloonIcon      uintptr
}

func trayIcon(action uintptr) bool {
	n := notifyIcon{window: mainWindow, id: 1, flags: 7, msg: trayEvent, icon: appIcon}
	n.size = uint32(unsafe.Sizeof(n))
	copy(n.tip[:], syscall.StringToUTF16(appTitle+" · снег на рабочем столе"))
	return call(shell, "Shell_NotifyIconW", action, uintptr(unsafe.Pointer(&n))) != 0
}

func trayMenu() {
	menu := u("CreatePopupMenu")
	if menu == 0 {
		return
	}
	defer u("DestroyMenu", menu)
	action := "Включить снег"
	if cfg.Active {
		action = "Поставить на паузу"
	}
	u("AppendMenuW", menu, 0, 1, uintptr(unsafe.Pointer(wide("Открыть настройки"))))
	u("AppendMenuW", menu, 0, 2, uintptr(unsafe.Pointer(wide(action))))
	u("AppendMenuW", menu, 0, 5, uintptr(unsafe.Pointer(wide("Очистить экран"))))
	u("AppendMenuW", menu, 0, 6, uintptr(unsafe.Pointer(wide("Запустить салют"))))
	holidayAction := "Новый год · включить"
	if holidayOn {
		holidayAction = "Новый год · вернуть обои"
	}
	u("AppendMenuW", menu, 0, 4, uintptr(unsafe.Pointer(wide(holidayAction))))
	u("AppendMenuW", menu, 0x800, 0, 0)
	u("AppendMenuW", menu, 0, 3, uintptr(unsafe.Pointer(wide("Выход"))))
	var p point
	u("GetCursorPos", uintptr(unsafe.Pointer(&p)))
	u("SetForegroundWindow", mainWindow)
	choice := u("TrackPopupMenu", menu, 0x102, uintptr(p.x), uintptr(p.y), 0, mainWindow, 0)
	u("PostMessageW", mainWindow, 0, 0, 0)
	switch choice {
	case 1:
		show()
	case 2:
		toggle()
	case 3:
		requestExit()
	case 4:
		toggleHoliday()
	case 5:
		clearSnow()
	case 6:
		launchSalute()
	}
}

func show() {
	u("ShowWindow", mainWindow, 9)
	updateTimer()
	u("SetForegroundWindow", mainWindow)
	invalidate()
}

func invalidate() { u("InvalidateRect", mainWindow, 0, 0) }
func toggle()     { cfg.Active = !cfg.Active; changed(true) }

func updateDecorations() {
	if sceneSize != cfg.DecorSize {
		winterScene.close()
		sceneSize = cfg.DecorSize
	}
	if cfg.Decorations {
		if !winterScene.ready {
			winterScene.open()
		}
	} else if winterScene.ready {
		winterScene.close()
	}
}

func changed(displays bool) {
	if displays && (len(overlays) == 0 || !desktopEffectsOn()) {
		resetDisplays()
	}
	updateDecorations()
	updateTimer()
	if err := saveSettings(cfg); err != nil {
		lastError = "Не удалось сохранить настройки"
	} else {
		lastError = ""
	}
	invalidate()
}

func updateTimer() {
	interval := uintptr(33)
	if cfg.Eco {
		interval = 66
	} else if cfg.HighFPS {
		interval = 16
	}
	if !desktopEffectsOn() && !cfg.Decorations && !animatedWallpaperWanted() && (u("IsWindowVisible", mainWindow) == 0 || u("IsIconic", mainWindow) != 0) {
		u("KillTimer", mainWindow, 1)
		return
	}
	u("SetTimer", mainWindow, 1, interval, 0)
}

func overlayProc(h uintptr, m uint32, w, l uintptr) uintptr {
	if m == 0x84 {
		return ^uintptr(0)
	}
	if m == 0x21 {
		return 3
	}
	return u("DefWindowProcW", h, uintptr(m), w, l)
}

func windowProc(h uintptr, m uint32, w, l uintptr) uintptr {
	if taskbarCreated != 0 && m == taskbarCreated {
		trayReady = trayIcon(0)
		liveDesktop.close()
		updateTimer()
		return 0
	}
	switch m {
	case 0x0002:
		if trayReady {
			trayIcon(2)
		}
		u("UnregisterHotKey", h, 1)
		u("UnregisterHotKey", h, 2)
		cleaningSound.stop()
		u("KillTimer", h, 1)
		cfg.Active = false
		resetDisplays()
		winterScene.close()
		liveDesktop.close()
		ui.close()
		u("PostQuitMessage", 0)
		return 0
	case 0x0010:
		if !trayReady {
			requestExit()
		} else {
			u("ShowWindow", h, 0)
			updateTimer()
		}
		return 0
	case 0x0014:
		return 1
	case 0x000F:
		var ps paintStruct
		dc := u("BeginPaint", h, uintptr(unsafe.Pointer(&ps)))
		if dc != 0 && ui.dpi > 0 {
			ui.paint(h, dc)
		}
		u("EndPaint", h, uintptr(unsafe.Pointer(&ps)))
		return 0
	case 0x007E:
		liveDesktop.close()
		resetDisplays()
		winterScene.close()
		updateDecorations()
		return 0
	case 0x02E0:
		resizePanel(h, (*rect)(unsafe.Pointer(l)))
		invalidate()
		return 0
	case trayEvent:
		if l == 0x0202 || l == 0x0203 {
			show()
		}
		if l == 0x0205 || l == 0x007B {
			trayMenu()
		}
		return 0
	case showPanel:
		show()
		return 0
	case 0x0312:
		if w == 2 {
			clearSnow()
		} else if w == 1 {
			toggle()
		}
		return 0
	case 0x0113:
		now := time.Now()
		dt := min(0.1, now.Sub(frameTime).Seconds())
		frameTime = now
		cursor, ok := cursorPosition()
		erase := cfg.EasyEraser || keyDown(18)
		gust := cfg.Interactive && keyDown(16) && !erase
		if gust && !windBefore && (desktopEffectsOn() || cfg.Decorations) {
			cleaningSound.effect(soundWind, now)
		}
		windBefore = gust
		brush := desktopBrush.stroke(vector{float64(cursor.x), float64(cursor.y)}, erase && (cfg.Active || cfg.Fog) && ok, erasePixels(cfg))
		var blockers []rect
		if cfg.Decorations || cfg.ShootingStars || now.Before(saluteUntil) || len(liveDesktop.layers) > 0 {
			blockers = windowsOverDesktop()
		}
		liveDesktop.tick(now, cursor, ok, blockers)
		winterScene.frame(dt, cursor, ok, gust, blockers)
		if len(overlays) > 0 && !desktopEffectsOn() {
			resetDisplays()
			updateTimer()
		}
		snowStackChanged = false
		status, cleared := desktopFrame(dt, cursor, ok, gust, brush, blockers)
		if !desktopBrush.moved {
			cleared = 0
		}
		winterScene.raise(snowStackChanged)
		ui.status = status
		moving := desktopBrush.moved
		if u("IsWindowVisible", h) != 0 && u("IsIconic", h) == 0 {
			cleared = max(cleared, ui.advance(dt, erase, gust))
			moving = moving || ui.brushTracking.moved
			invalidate()
		} else if !now.Before(saluteUntil) {
			ui.festival.rockets = nil
			ui.festival.sparks = nil
		}
		cleaningSound.update(cleared, moving, now)
		return 0
	case 0x0200:
		ui.mouse(l, false)
		return 0
	case 0x0201:
		u("SetFocus", h)
		ui.mouse(l, true)
		return 0
	case 0x0205:
		x := int(int16(wordLow(l))) * 96 / max(1, ui.dpi)
		y := int(int16(wordHigh(l))) * 96 / max(1, ui.dpi)
		ui.previewSecondary(x, y)
		return 0
	case 0x0202, 0x0215:
		if m == 0x0202 && (ui.previewDrag || ui.drag >= 0) {
			ui.mouse(l, false)
		}
		ui.release()
		if m == 0x0202 && u("GetCapture") == h {
			u("ReleaseCapture")
		}
		return 0
	case 0x02A3:
		ui.hover = -1
		ui.tracking = false
		invalidate()
		return 0
	case 0x0100:
		if ui.key(int(w)) {
			return 0
		}
	}
	return u("DefWindowProcW", h, uintptr(m), w, l)
}

var sceneSize int = -1

func changeSettings(next settings) bool {
	if holidayBusy {
		return false
	}
	holidayBusy = true
	defer func() { holidayBusy = false }()
	next.normalize()
	before := cfg
	cfg = next
	if err := refreshHoliday(before); err != nil {
		cfg = before
		lastError = "Не удалось применить обои"
		errorMessage("Не удалось изменить обои.\n\n" + err.Error())
		invalidate()
		return false
	}
	changed(before.Active != cfg.Active || before.Fog != cfg.Fog || before.ShootingStars != cfg.ShootingStars)
	return true
}

func clearSnow() {
	ui.previewFog.reset()
	ui.snow.banks = [2]snowbank{}
	ui.snow.spray = nil
	for _, o := range overlays {
		o.fog.reset()
		o.snow.banks = [2]snowbank{}
		o.snow.spray = nil
		o.fogAge = 1
	}
	ui.message = ""
	invalidate()
}

func desktopEffectsOn() bool {
	return cfg.Active || cfg.Fog || cfg.ShootingStars || time.Now().Before(saluteUntil)
}

func launchSalute() {
	now := time.Now()
	cleaningSound.effect(soundSaluteRise, now)
	saluteUntil = now.Add(6 * time.Second)
	if len(overlays) == 0 {
		resetDisplays()
	}
	for _, o := range overlays {
		o.festival.launch(o.area.w(), o.area.h(), cfg.SaluteSize)
	}
	ui.festival.launch(preview.w(), preview.h(), cfg.SaluteSize)
	updateTimer()
	invalidate()
}
