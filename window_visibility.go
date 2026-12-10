package main

const (
	windowChild      = 0x40000000
	windowCaption    = 0x00c00000
	windowSystemMenu = 0x00080000

	windowTool       = 0x00000080
	windowApp        = 0x00040000
	windowLayered    = 0x00080000
	windowNoActivate = 0x08000000
)

type desktopWindow struct {
	class                                    string
	style, extended                          uint32
	titled, active, activeOwner, explorer    bool
	transparent, visible, minimized, cloaked bool
}

func isDesktopSurface(class string) bool {
	switch class {
	case "Progman", "WorkerW", "SHELLDLL_DefView", "SysListView32":
		return true
	}
	return false
}

func (w desktopWindow) obscuresDesktop() bool {
	if !w.visible || w.minimized || w.cloaked || w.transparent || w.style&windowChild != 0 || isDesktopSurface(w.class) {
		return false
	}
	switch w.class {
	case "Sever.Overlay", "Sever.Decorations", "tooltips_class32":
		return false
	case "Shell_TrayWnd", "Shell_SecondaryTrayWnd":
		return true
	}
	if w.active || w.activeOwner {
		return true
	}
	if w.extended&windowApp != 0 {
		return true
	}
	// Background rendering hosts may have a screen-sized frame but no opaque content.
	if w.extended&(windowNoActivate|windowTool) != 0 && !w.titled {
		return false
	}
	if w.extended&(windowNoActivate|windowLayered) == windowNoActivate|windowLayered &&
		w.style&(windowCaption|windowSystemMenu) == 0 {
		return false
	}
	switch w.class {
	case "DesktopWindowXamlSource", "XamlExplorerHostIslandWindow", "Windows.UI.Composition.DesktopWindowContentBridge":
		return false
	}
	if w.explorer {
		switch w.class {
		case "CabinetWClass", "ExploreWClass":
			return true
		case "Windows.UI.Core.CoreWindow":
			return false
		}
	}
	return w.titled || w.style&windowCaption == windowCaption || w.style&windowSystemMenu != 0
}
