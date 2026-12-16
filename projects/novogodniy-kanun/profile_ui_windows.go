package main

import (
	"os"
	"path/filepath"
	"syscall"
	"unsafe"
)

type nameBox struct {
	window, edit uintptr
}

var naming nameBox

func (p *panel) reloadProfiles(selectID string) {
	dir, err := profileDir()
	if err == nil {
		p.profiles, err = listProfiles(dir)
	}
	if err != nil {
		lastError = err.Error()
	}
	p.selected = -1
	for i, item := range p.profiles {
		if item.id == selectID {
			p.selected = i
			p.page = i / 4
			break
		}
	}
	p.page = clamp(p.page, 0, max(0, (len(p.profiles)-1)/4))
}

func profileDialog() {
	if naming.window != 0 {
		return
	}
	var r rect
	u("GetWindowRect", mainWindow, uintptr(unsafe.Pointer(&r)))
	width, height := max(326, ui.scale(382)), max(144, ui.scale(162))
	x, y := int(r.left)+(r.w()-width)/2, int(r.top)+(r.h()-height)/2
	title := wide("Новый конфиг")
	naming.window = u("CreateWindowExW", 0x81, uintptr(unsafe.Pointer(wide("Sever.ProfileName"))), uintptr(unsafe.Pointer(title)), 0x00c80000,
		uintptr(x), uintptr(y), uintptr(width), uintptr(height), mainWindow, 0, instance, 0)
	if naming.window == 0 {
		errorMessage("Не удалось открыть редактор названия.")
		return
	}
	var client rect
	u("GetClientRect", naming.window, uintptr(unsafe.Pointer(&client)))
	font := g("GetStockObject", 17)
	child := func(class, label string, style, id uintptr, x, y, w, h int) uintptr {
		hwnd := u("CreateWindowExW", 0, uintptr(unsafe.Pointer(wide(class))), uintptr(unsafe.Pointer(wide(label))), 0x50000000|style,
			uintptr(x), uintptr(y), uintptr(w), uintptr(h), naming.window, id, instance, 0)
		u("SendMessageW", hwnd, 0x30, font, 1)
		return hwnd
	}
	m := 12
	child("STATIC", "Название конфига", 0, 0, m, 10, client.w()-m*2, 20)
	naming.edit = child("EDIT", "", 0x00810080, 101, m, 31, client.w()-m*2, 28)
	u("SendMessageW", naming.edit, 0x00c5, 64, 0)
	y = client.h() - 38
	child("BUTTON", "Сохранить", 0x10001, 1, client.w()-218, y, 98, 27)
	child("BUTTON", "Отмена", 0x10000, 2, client.w()-110, y, 98, 27)
	u("EnableWindow", mainWindow, 0)
	u("ShowWindow", naming.window, 5)
	u("SetFocus", naming.edit)
}

func nameKeys(msg *message) bool {
	if naming.window == 0 || msg.message != 0x0100 ||
		(msg.window != naming.window && u("IsChild", naming.window, msg.window) == 0) {
		return false
	}
	switch msg.wparam {
	case 13:
		if msg.window != naming.edit && msg.window != naming.window {
			return false
		}
		submitProfileName()
		return true
	case 27:
		closeNameBox()
		return true
	case 9:
		return u("IsDialogMessageW", naming.window, uintptr(unsafe.Pointer(msg))) != 0
	}
	return false
}

func profileProc(h uintptr, m uint32, w, l uintptr) uintptr {
	switch m {
	case 0x0010:
		closeNameBox()
		return 0
	case 0x0111:
		switch wordLow(w) {
		case 1:
			submitProfileName()
			return 0
		case 2:
			closeNameBox()
			return 0
		}
	case 0x0014:
		var r rect
		u("GetClientRect", h, uintptr(unsafe.Pointer(&r)))
		u("FillRect", w, uintptr(unsafe.Pointer(&r)), u("GetSysColorBrush", 15))
		return 1
	}
	return u("DefWindowProcW", h, uintptr(m), w, l)
}

func closeNameBox() {
	if naming.window == 0 {
		return
	}
	h := naming.window
	naming = nameBox{}
	u("EnableWindow", mainWindow, 1)
	u("DestroyWindow", h)
	u("SetActiveWindow", mainWindow)
	invalidate()
}

func submitProfileName() {
	var text [96]uint16
	u("GetWindowTextW", naming.edit, uintptr(unsafe.Pointer(&text[0])), uintptr(len(text)))
	dir, err := profileDir()
	var item profile
	if err == nil {
		item, err = newProfile(dir, syscall.UTF16ToString(text[:]), cfg, ui.profiles)
	}
	if err != nil {
		showProfileError(naming.window, err)
		return
	}
	ui.reloadProfiles(item.id)
	closeNameBox()
	lastError = ""
}

func showProfileError(h uintptr, err error) {
	u("MessageBoxW", h, uintptr(unsafe.Pointer(wide(err.Error()))), uintptr(unsafe.Pointer(wide("Конфиги · "+appTitle))), 0x30)
}

func (p *panel) profileAction(action int) {
	dir, err := profileDir()
	if err != nil {
		showProfileError(mainWindow, err)
		return
	}
	if action == profileFolder {
		if err = os.MkdirAll(dir, 0700); err != nil {
			showProfileError(mainWindow, err)
			return
		}
		win := call(shell, "ShellExecuteW", mainWindow, uintptr(unsafe.Pointer(wide("open"))), uintptr(unsafe.Pointer(wide(filepath.Clean(dir)))), 0, 0, 1)
		if win <= 32 {
			errorMessage("Не удалось открыть папку конфигов.")
		}
		return
	}
	if action == profileNew {
		profileDialog()
		return
	}
	if p.selected < 0 || p.selected >= len(p.profiles) {
		return
	}
	item := p.profiles[p.selected]
	switch action {
	case profileUse:
		if changeSettings(item.Settings) {
			p.message = "Применён «" + item.Name + "»"
		}
	case profileSave:
		item.Settings = cfg
		err = saveProfile(dir, item)
		if err == nil {
			p.reloadProfiles(item.id)
			p.message = "Конфиг обновлён"
		}
	case profileRemove:
		answer := u("MessageBoxW", mainWindow, uintptr(unsafe.Pointer(wide("Удалить конфиг «"+item.Name+"»?"))), uintptr(unsafe.Pointer(wide("Конфиги · "+appTitle))), 0x124)
		if answer == 6 {
			err = removeProfile(dir, item)
			if err == nil {
				p.reloadProfiles("")
				p.message = "Конфиг удалён"
			}
		}
	}
	if err != nil {
		showProfileError(mainWindow, err)
	}
	invalidate()
}
