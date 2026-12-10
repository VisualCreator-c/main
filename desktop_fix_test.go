package main

import (
	"testing"
)

func TestOnlyRealOpenWindowsCoverDecorations(t *testing.T) {
	tests := []struct {
		name     string
		window   desktopWindow
		obscures bool
	}{
		{"inactive full-monitor helper from shell", desktopWindow{class: "Windows.UI.Core.CoreWindow", visible: true, explorer: true, extended: windowNoActivate | windowLayered}, false},
		{"named full-monitor helper with per-pixel alpha", desktopWindow{class: "WallpaperSurface", visible: true, titled: true, extended: windowNoActivate | windowLayered}, false},
		{"task manager or editor", desktopWindow{class: "Notepad", visible: true, titled: true, style: windowCaption}, true},
		{"Explorer folder behind another window", desktopWindow{class: "CabinetWClass", visible: true, titled: true, explorer: true}, true},
		{"foreground borderless game", desktopWindow{class: "Game", visible: true, active: true}, true},
		{"popup belonging to the foreground app", desktopWindow{class: "#32770", visible: true, activeOwner: true}, true},
		{"pinned visible taskbar", desktopWindow{class: "Shell_TrayWnd", visible: true, extended: windowTool | windowNoActivate}, true},
		{"actual desktop surface", desktopWindow{class: "WorkerW", visible: true, active: true, titled: true}, false},
		{"unused invisible video surface", desktopWindow{class: "Video", visible: true, active: true, transparent: true}, false},
		{"window on a different virtual desktop", desktopWindow{class: "Notepad", visible: true, cloaked: true, titled: true}, false},
		{"window minimized by Show Desktop", desktopWindow{class: "Notepad", visible: true, minimized: true, titled: true}, false},
		{"Sever snow layer", desktopWindow{class: "Sever.Overlay", visible: true, active: true}, false},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if got := tt.window.obscuresDesktop(); got != tt.obscures {
				t.Fatalf("obscures: got %t, want %t", got, tt.obscures)
			}
		})
	}
}

func TestHelperCannotHideTheDecorationsBehindAnOpenWindow(t *testing.T) {
	helper := desktopWindow{class: "XamlExplorerHostIslandWindow", visible: true, explorer: true, titled: true}
	app := desktopWindow{class: "Notepad", visible: true, titled: true}
	image := make([]uint32, 8*8)
	for i := range image {
		image[i] = 0xffa0b0c0
	}
	if helper.obscuresDesktop() {
		maskPixels(image, 8, 8, 0, 0, 8, 8)
	}
	if app.obscuresDesktop() {
		maskPixels(image, 8, 8, 0, 0, 4, 8)
	}
	if hasVisiblePixels(image) == false || image[4] == 0 || image[3] != 0 {
		t.Fatal("rectangular helper erased the exposed part of the desktop")
	}
}
