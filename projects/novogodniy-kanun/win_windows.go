package main

import (
	"fmt"
	"syscall"
	"unsafe"
)

var (
	user   = syscall.NewLazyDLL("user32.dll")
	gdi    = syscall.NewLazyDLL("gdi32.dll")
	kernel = syscall.NewLazyDLL("kernel32.dll")
	shell  = syscall.NewLazyDLL("shell32.dll")
	dwm    = syscall.NewLazyDLL("dwmapi.dll")
	procs  = map[string]*syscall.LazyProc{}
)

//go:uintptrescapes
func call(dll *syscall.LazyDLL, name string, args ...uintptr) uintptr {
	p := procs[name]
	if p == nil {
		p = dll.NewProc(name)
		procs[name] = p
	}
	r, _, _ := p.Call(args...)
	return r
}

//go:uintptrescapes
func u(name string, args ...uintptr) uintptr { return call(user, name, args...) }

//go:uintptrescapes
func g(name string, args ...uintptr) uintptr { return call(gdi, name, args...) }

//go:uintptrescapes
func k(name string, args ...uintptr) uintptr { return call(kernel, name, args...) }
func wide(s string) *uint16                  { p, _ := syscall.UTF16PtrFromString(s); return p }
func wordLow(p uintptr) int                  { return int(uint16(p)) }
func wordHigh(p uintptr) int                 { return int(uint16(p >> 16)) }
func color(rgb uint32) uintptr               { return uintptr((rgb&255)<<16 | rgb&0xff00 | (rgb>>16)&255) }

type point struct{ x, y int32 }
type rect struct{ left, top, right, bottom int32 }

func (r rect) w() int            { return int(r.right - r.left) }
func (r rect) h() int            { return int(r.bottom - r.top) }
func bounds(x, y, w, h int) rect { return rect{int32(x), int32(y), int32(x + w), int32(y + h)} }
func (r rect) contains(x, y int) bool {
	return x >= int(r.left) && x < int(r.right) && y >= int(r.top) && y < int(r.bottom)
}

type windowClass struct {
	size, style                        uint32
	proc                               uintptr
	classExtra, windowExtra            int32
	instance, icon, cursor, background uintptr
	menu, name                         *uint16
	smallIcon                          uintptr
}
type message struct {
	window         uintptr
	message        uint32
	wparam, lparam uintptr
	time           uint32
	pt             point
	private        uint32
}
type paintStruct struct {
	dc              uintptr
	erase           int32
	area            rect
	restore, update int32
	reserved        [32]byte
}
type bitmapInfo struct {
	size                     uint32
	width, height            int32
	planes, depth            uint16
	compression, imageSize   uint32
	xppm, yppm               int32
	used, important, palette uint32
}
type surface struct {
	dc, bmp, previous uintptr
	pixels            []uint32
	w, h              int
}

func newSurface(w, h int) *surface {
	if w < 1 || h < 1 {
		return nil
	}
	s := &surface{w: w, h: h}
	s.dc = g("CreateCompatibleDC", 0)
	if s.dc == 0 {
		return nil
	}
	info := bitmapInfo{size: 40, width: int32(w), height: -int32(h), planes: 1, depth: 32}
	var start unsafe.Pointer
	s.bmp = g("CreateDIBSection", s.dc, uintptr(unsafe.Pointer(&info)), 0, uintptr(unsafe.Pointer(&start)), 0, 0)
	if s.bmp == 0 || start == nil {
		s.close()
		return nil
	}
	s.previous = g("SelectObject", s.dc, s.bmp)
	s.pixels = unsafe.Slice((*uint32)(start), w*h)
	return s
}

func (s *surface) close() {
	if s == nil {
		return
	}
	if s.previous != 0 {
		g("SelectObject", s.dc, s.previous)
	}
	if s.bmp != 0 {
		g("DeleteObject", s.bmp)
	}
	if s.dc != 0 {
		g("DeleteDC", s.dc)
	}
}

func replaceFile(from, to string) error {
	src, dst := wide(from), wide(to)
	ok, _, err := kernel.NewProc("MoveFileExW").Call(uintptr(unsafe.Pointer(src)), uintptr(unsafe.Pointer(dst)), 9)
	if ok == 0 {
		return fmt.Errorf("MoveFileEx: %w", err)
	}
	return nil
}

func makeWindow(ex uintptr, class, title string, style uintptr, x, y, w, h int) uintptr {
	return u("CreateWindowExW", ex, uintptr(unsafe.Pointer(wide(class))), uintptr(unsafe.Pointer(wide(title))), style, uintptr(x), uintptr(y), uintptr(w), uintptr(h), 0, 0, instance, 0)
}

func (s *surface) present(h uintptr, x, y int32) bool {
	pos, size, origin := point{x, y}, point{int32(s.w), int32(s.h)}, point{}
	blend := uint32(0x01ff0000)
	return u("UpdateLayeredWindow", h, 0, uintptr(unsafe.Pointer(&pos)), uintptr(unsafe.Pointer(&size)), s.dc, uintptr(unsafe.Pointer(&origin)), 0, uintptr(unsafe.Pointer(&blend)), 2) != 0
}

func topmost(window uintptr) {
	if u("IsIconic", window) != 0 {
		u("ShowWindow", window, 4)
	}
	const flags = 0x0001 | 0x0002 | 0x0010 | 0x0040
	u("SetWindowPos", window, ^uintptr(0), 0, 0, 0, 0, flags)
}

func cursorPosition() (point, bool) {
	var p point
	ok := u("GetCursorPos", uintptr(unsafe.Pointer(&p))) != 0
	return p, ok
}

func keyDown(key uintptr) bool { return u("GetAsyncKeyState", key)&0x8000 != 0 }
