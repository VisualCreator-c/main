package main

import (
	"syscall"
	"unsafe"
)

type desktopOcclusion struct {
	foreground, foregroundOwner, desktop, shell uintptr
	explorerProcess                             uint32
	aboveDesktop                                map[uintptr]struct{}
	desktopInFront                              bool
	blockers                                    []rect
}

var occlusion desktopOcclusion
var collectOccluders = callback(func(h, _ uintptr) uintptr {
	occlusion.collect(h)
	return 1
})

func nativeWindowClass(h uintptr) string {
	var buffer [96]uint16
	u("GetClassNameW", h, uintptr(unsafe.Pointer(&buffer[0])), uintptr(len(buffer)))
	return syscall.UTF16ToString(buffer[:])
}

func windowsOverDesktop() []rect {
	c := &occlusion
	c.blockers = c.blockers[:0]
	c.foreground = u("GetForegroundWindow")
	c.foregroundOwner = u("GetAncestor", c.foreground, 3)
	c.desktop, c.shell = u("GetDesktopWindow"), u("GetShellWindow")
	c.explorerProcess = 0
	if c.shell != 0 {
		u("GetWindowThreadProcessId", c.shell, uintptr(unsafe.Pointer(&c.explorerProcess)))
	}
	// When Explorer has raised the actual desktop, windows below it cannot
	// cover it even if their WS_VISIBLE flag is still set.
	clear(c.aboveDesktop)
	c.desktopInFront = false
	if c.foreground != 0 && (c.foreground == c.shell || isDesktopSurface(nativeWindowClass(c.foreground))) {
		if c.aboveDesktop == nil {
			c.aboveDesktop = make(map[uintptr]struct{})
		}
		h := u("GetAncestor", c.foreground, 2)
		if h == 0 {
			h = c.foreground
		}
		for i := 0; i < 512; i++ {
			h = u("GetWindow", h, 3) // GW_HWNDPREV walks toward the front.
			if h == 0 {
				c.desktopInFront = true
				break
			}
			if _, seen := c.aboveDesktop[h]; seen {
				clear(c.aboveDesktop)
				break
			}
			c.aboveDesktop[h] = struct{}{}
			if i == 511 {
				clear(c.aboveDesktop)
			}
		}
	}
	u("EnumWindows", collectOccluders, 0)
	return c.blockers
}

func (c *desktopOcclusion) collect(h uintptr) {
	if h == c.shell || h == c.desktop || u("IsWindowVisible", h) == 0 || u("IsIconic", h) != 0 {
		return
	}
	if c.desktopInFront {
		if _, inFront := c.aboveDesktop[h]; !inFront {
			return
		}
	}
	class := nativeWindowClass(h)
	if isDesktopSurface(class) || class == "Sever.Decorations" || class == "Sever.Overlay" {
		return
	}
	var cloak, pid uint32
	call(dwm, "DwmGetWindowAttribute", h, 14, uintptr(unsafe.Pointer(&cloak)), 4)
	if cloak != 0 {
		return
	}
	u("GetWindowThreadProcessId", h, uintptr(unsafe.Pointer(&pid)))
	style := uint32(u("GetWindowLongPtrW", h, ^uintptr(15)))    // GWL_STYLE
	extended := uint32(u("GetWindowLongPtrW", h, ^uintptr(19))) // GWL_EXSTYLE
	owner := u("GetAncestor", h, 3)
	transparent := false
	if extended&windowLayered != 0 {
		var alpha byte
		var flags uint32
		if u("GetLayeredWindowAttributes", h, 0, uintptr(unsafe.Pointer(&alpha)), uintptr(unsafe.Pointer(&flags))) != 0 &&
			flags&2 != 0 && alpha == 0 {
			transparent = true
		}
	}
	info := desktopWindow{
		class: class, style: style, extended: extended,
		titled: u("GetWindowTextLengthW", h) > 0, active: h == c.foreground,
		activeOwner: owner != 0 && owner == c.foregroundOwner,
		explorer:    pid != 0 && pid == c.explorerProcess, visible: true, transparent: transparent,
	}
	if !info.obscuresDesktop() {
		return
	}
	var r rect
	if call(dwm, "DwmGetWindowAttribute", h, 9, uintptr(unsafe.Pointer(&r)), 16) != 0 || r.w() <= 0 || r.h() <= 0 {
		if u("GetWindowRect", h, uintptr(unsafe.Pointer(&r))) == 0 {
			return
		}
	}
	if r.w() > 0 && r.h() > 0 {
		c.blockers = append(c.blockers, r)
	}
}

func enclosed(r, by rect) bool {
	return r.left >= by.left && r.right <= by.right && r.top >= by.top && r.bottom <= by.bottom
}

func (b *surface) excludeCovered(x, y int32, blockers []rect) bool {
	for _, r := range blockers {
		maskPixels(b.pixels, b.w, b.h, int(r.left-x), int(r.top-y), int(r.right-x), int(r.bottom-y))
	}
	return hasVisiblePixels(b.pixels)
}
