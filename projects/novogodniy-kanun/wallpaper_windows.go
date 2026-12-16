package main

import (
	_ "embed"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"syscall"
	"unsafe"
)

//go:embed assets/new-year.jpg
var winterWallpaper []byte

//go:embed assets/aurora.jpg
var auroraWallpaper []byte

//go:embed assets/village.jpg
var villageWallpaper []byte

//go:embed assets/forest.jpg
var forestWallpaper []byte

//go:embed assets/dawn.jpg
var dawnWallpaper []byte

//go:embed assets/park.jpg
var parkWallpaper []byte

//go:embed assets/tram.jpg
var tramWallpaper []byte

//go:embed assets/harbor.jpg
var harborWallpaper []byte

//go:embed assets/cabin.jpg
var cabinWallpaper []byte

//go:embed assets/bridge.jpg
var bridgeWallpaper []byte

var backgrounds = [len(winterThemes)][]byte{
	winterWallpaper, auroraWallpaper, villageWallpaper, forestWallpaper, dawnWallpaper,
	parkWallpaper, tramWallpaper, harborWallpaper, cabinWallpaper, bridgeWallpaper,
}
var backgroundNames = [len(winterThemes)]string{
	"Лунная долина", "Северное сияние", "Праздничная деревня", "Заснеженный бор", "Морозный рассвет",
	"Зимний парк", "Зимний трамвай", "Гавань с маяком", "Лесной домик", "Мост на рассвете",
}
var fitNames = [...]string{"Заполнить", "По размеру", "Растянуть"}
var fits = [...]uintptr{4, 3, 2}

var ole = syscall.NewLazyDLL("ole32.dll")
var desktopWallpaperClass = guid{0xc2cf3110, 0x460e, 0x4fc1, [8]byte{0xb9, 0xd0, 0x8a, 0x1c, 0x0c, 0x9c, 0xc4, 0xbd}}
var desktopWallpaperIID = guid{0xb92b56a9, 0x8b55, 0x4e14, [8]byte{0x9a, 0x89, 0x01, 0x99, 0xbb, 0xb6, 0xf9, 0x3b}}

type guid struct {
	a    uint32
	b, c uint16
	d    [8]byte
}
type comObject struct{ vtable *[24]uintptr }

const (
	wallSetImage            = 3
	wallGetImage            = 4
	wallGetMonitor          = 5
	wallGetMonitorCount     = 6
	wallSetColor            = 8
	wallGetColor            = 9
	wallSetPosition         = 10
	wallGetPosition         = 11
	wallSetSlideshow        = 12
	wallGetSlideshow        = 13
	wallSetSlideshowOptions = 14
	wallGetSlideshowOptions = 15
	wallGetStatus           = 17

	slideshowConfigured = 2
)

var holidayOn bool

func hresult(r uintptr) error {
	if int32(r) < 0 {
		return fmt.Errorf("HRESULT 0x%08X", uint32(r))
	}
	return nil
}

//go:uintptrescapes
func (obj *comObject) invoke(index int, args ...uintptr) uintptr {
	r, _, _ := syscall.SyscallN(obj.vtable[index], append([]uintptr{uintptr(unsafe.Pointer(obj))}, args...)...)
	return r
}

//go:uintptrescapes
func (obj *comObject) hr(index int, args ...uintptr) error {
	return hresult(obj.invoke(index, args...))
}

func (obj *comObject) release() { obj.invoke(2) }

func withWallpaper(action func(*comObject) error) error {
	if err := hresult(call(ole, "CoInitializeEx", 0, 2)); err != nil {
		return err
	}
	defer call(ole, "CoUninitialize")
	var w *comObject
	if err := hresult(call(ole, "CoCreateInstance", uintptr(unsafe.Pointer(&desktopWallpaperClass)), 0, 0x17, uintptr(unsafe.Pointer(&desktopWallpaperIID)), uintptr(unsafe.Pointer(&w)))); err != nil {
		return err
	}
	if w == nil {
		return errors.New("Windows не предоставила доступ к обоям")
	}
	defer w.release()
	return action(w)
}

func takeUTF16(p *uint16) string {
	if p == nil {
		return ""
	}
	defer call(ole, "CoTaskMemFree", uintptr(unsafe.Pointer(p)))
	n := 0
	for *(*uint16)(unsafe.Add(unsafe.Pointer(p), 2*n)) != 0 {
		n++
	}
	return syscall.UTF16ToString(unsafe.Slice(p, n))
}

func (w *comObject) monitors() ([]wallpaperMonitor, error) {
	var count uint32
	if err := w.hr(wallGetMonitorCount, uintptr(unsafe.Pointer(&count))); err != nil {
		return nil, err
	}
	if count < 1 || count > 128 {
		return nil, errors.New("не удалось определить мониторы")
	}
	result := make([]wallpaperMonitor, 0, count)
	for i := uint32(0); i < count; i++ {
		var id, path *uint16
		if err := w.hr(wallGetMonitor, uintptr(i), uintptr(unsafe.Pointer(&id))); err != nil {
			return nil, err
		}
		monitor := takeUTF16(id)
		if monitor == "" {
			return nil, errors.New("Windows вернула пустой идентификатор монитора")
		}
		if err := w.hr(wallGetImage, uintptr(unsafe.Pointer(wide(monitor))), uintptr(unsafe.Pointer(&path))); err != nil {
			return nil, err
		}
		result = append(result, wallpaperMonitor{monitor, takeUTF16(path)})
	}
	return result, nil
}

func (w *comObject) slideshowPaths() ([]string, error) {
	var array *comObject
	if err := w.hr(wallGetSlideshow, uintptr(unsafe.Pointer(&array))); err != nil {
		return nil, err
	}
	if array == nil {
		return nil, errors.New("Windows не предоставила список слайд-шоу")
	}
	defer array.release()
	var count uint32
	if err := array.hr(7, uintptr(unsafe.Pointer(&count))); err != nil {
		return nil, err
	}
	if count == 0 || count > 4096 {
		return nil, errors.New("не удалось сохранить список слайд-шоу")
	}
	paths := make([]string, 0, count)
	for i := uint32(0); i < count; i++ {
		var item *comObject
		if err := array.hr(8, uintptr(i), uintptr(unsafe.Pointer(&item))); err != nil {
			return nil, err
		}
		if item == nil {
			return nil, errors.New("Windows вернула пустой элемент слайд-шоу")
		}
		var p *uint16
		err := item.hr(5, 0x80028000, uintptr(unsafe.Pointer(&p)))
		item.release()
		if err != nil {
			return nil, err
		}
		name := takeUTF16(p)
		if name == "" {
			return nil, errors.New("элемент слайд-шоу не имеет пути")
		}
		paths = append(paths, name)
	}
	return paths, nil
}

func slideshowItems(paths []string) (*comObject, error) {
	if len(paths) == 0 {
		return nil, errors.New("в резервной копии нет файлов слайд-шоу")
	}
	pidls := make([]unsafe.Pointer, len(paths))
	defer func() {
		for _, p := range pidls {
			if p != nil {
				call(ole, "CoTaskMemFree", uintptr(p))
			}
		}
	}()
	for i, p := range paths {
		if err := hresult(call(shell, "SHParseDisplayName", uintptr(unsafe.Pointer(wide(p))), 0, uintptr(unsafe.Pointer(&pidls[i])), 0, 0)); err != nil {
			return nil, err
		}
	}
	var result *comObject
	if err := hresult(call(shell, "SHCreateShellItemArrayFromIDLists", uintptr(len(pidls)), uintptr(unsafe.Pointer(&pidls[0])), uintptr(unsafe.Pointer(&result)))); err != nil {
		return nil, err
	}
	if result == nil {
		return nil, errors.New("Windows не восстановила список слайд-шоу")
	}
	return result, nil
}

func currentBackgroundType() (uint32, error) {
	var key syscall.Handle
	err := syscall.RegOpenKeyEx(syscall.HKEY_CURRENT_USER, wide(`Software\Microsoft\Windows\CurrentVersion\Explorer\Wallpapers`), 0, syscall.KEY_QUERY_VALUE, &key)
	if errors.Is(err, syscall.ERROR_FILE_NOT_FOUND) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	defer syscall.RegCloseKey(key)
	var kind, mode uint32
	size := uint32(4)
	err = syscall.RegQueryValueEx(key, wide("BackgroundType"), nil, &kind, (*byte)(unsafe.Pointer(&mode)), &size)
	if errors.Is(err, syscall.ERROR_FILE_NOT_FOUND) {
		return 0, nil
	}
	if err != nil {
		return 0, err
	}
	if kind != syscall.REG_DWORD || size != 4 {
		return 0, errors.New("не удалось распознать тип фона Windows")
	}
	return mode, nil
}

func (w *comObject) snapshot() (wallpaperBackup, error) {
	b := wallpaperBackup{Version: 1}
	mode, err := currentBackgroundType()
	if err != nil {
		return b, err
	}
	if mode >= 3 {
		return b, errors.New("сейчас включён «Windows: интересное». Чтобы временно менять обои, выбери «Фото», «Сплошной цвет» или «Слайд-шоу» в разделе «Персонализация → Фон»")
	}
	if err := w.hr(wallGetPosition, uintptr(unsafe.Pointer(&b.Position))); err != nil {
		return b, err
	}
	if err := w.hr(wallGetColor, uintptr(unsafe.Pointer(&b.Color))); err != nil {
		return b, err
	}
	if err := w.hr(wallGetStatus, uintptr(unsafe.Pointer(&b.Status))); err != nil {
		return b, err
	}
	b.Monitors, err = w.monitors()
	if err != nil {
		return b, err
	}
	if b.Status&slideshowConfigured != 0 || mode == 2 {
		b.Slideshow, err = w.slideshowPaths()
		if err != nil {
			return b, err
		}
		err = w.hr(wallGetSlideshowOptions, uintptr(unsafe.Pointer(&b.Options)), uintptr(unsafe.Pointer(&b.Interval)))
		if err != nil {
			return b, err
		}
		items, err := slideshowItems(b.Slideshow)
		if err != nil {
			return b, err
		}
		items.release()
	} else {
		b.Solid = mode == 1
		for _, m := range b.Monitors {
			if b.Solid || m.Image == "" {
				continue
			}
			f, err := os.Stat(m.Image)
			if err != nil || f.IsDir() {
				return b, fmt.Errorf("исходная фотография недоступна: %s", m.Image)
			}
		}
	}
	return b, nil
}

func (w *comObject) restore(b wallpaperBackup) error {
	if b.Version != 1 || len(b.Monitors) == 0 || b.Position > 5 {
		return errors.New("резервная копия обоев повреждена")
	}
	if len(b.Slideshow) > 0 {
		items, err := slideshowItems(b.Slideshow)
		if err != nil {
			return err
		}
		defer items.release()
		if err := w.hr(wallSetSlideshow, uintptr(unsafe.Pointer(items))); err != nil {
			return err
		}
		if err := w.hr(wallSetSlideshowOptions, uintptr(b.Options), uintptr(b.Interval)); err != nil {
			return err
		}
	} else {
		clearWallpaper := b.Solid
		if !clearWallpaper {
			for _, m := range b.Monitors {
				clearWallpaper = clearWallpaper || m.Image == ""
			}
		}
		if clearWallpaper && u("SystemParametersInfoW", 20, 0, uintptr(unsafe.Pointer(wide(""))), 3) == 0 {
			return errors.New("Windows не вернула сплошной фон")
		}
		if !b.Solid {
			first := b.Monitors[0].Image
			same := first != ""
			for _, m := range b.Monitors {
				same = same && m.Image == first
			}
			if same {
				if err := w.hr(wallSetImage, 0, uintptr(unsafe.Pointer(wide(first)))); err != nil {
					return err
				}
			} else {
				for _, m := range b.Monitors {
					if m.Image == "" {
						continue
					}
					if err := w.hr(wallSetImage, uintptr(unsafe.Pointer(wide(m.ID))), uintptr(unsafe.Pointer(wide(m.Image)))); err != nil {
						return err
					}
				}
			}
		}
	}
	if err := w.hr(wallSetColor, uintptr(b.Color)); err != nil {
		return err
	}
	if err := w.hr(wallSetPosition, uintptr(b.Position)); err != nil {
		return err
	}
	return nil
}

func holidayPaths() (string, string, error) {
	path, err := configPath()
	dir := filepath.Dir(path)
	return filepath.Join(dir, "wallpaper-backup.json"), filepath.Join(dir, fmt.Sprintf("sever-5-wall-%d.jpg", cfg.Wallpaper)), err
}

func restoreHoliday() error {
	liveDesktop.close()
	journal, _, err := holidayPaths()
	if err != nil {
		return err
	}
	if _, err = os.Stat(journal); os.IsNotExist(err) {
		holidayOn = false
		return nil
	}
	holidayOn = true
	if err != nil {
		return err
	}
	return withWallpaper(func(w *comObject) error {
		if err := finishHoliday(journal, w); err != nil {
			return err
		}
		holidayOn = false
		return nil
	})
}

func startHoliday() error {
	journal, image, err := holidayPaths()
	if err != nil {
		return err
	}
	return withWallpaper(func(w *comObject) error {
		active, err := beginHoliday(journal, image, backgrounds[cfg.Wallpaper], w)
		holidayOn = active
		return err
	})
}

func (w *comObject) applyHoliday(path string) error {
	if err := w.hr(wallSetImage, 0, uintptr(unsafe.Pointer(wide(path)))); err != nil {
		return err
	}
	return w.hr(wallSetPosition, fits[cfg.Fit])
}

var holidayBusy bool

func toggleHoliday() {
	if holidayBusy {
		return
	}
	holidayBusy = true
	defer func() { holidayBusy = false }()
	action := startHoliday
	if holidayOn {
		action = restoreHoliday
	}
	if err := action(); err != nil {
		lastError = "Ошибка смены обоев"
		errorMessage("Не удалось переключить режим «Новый год».\n\n" + err.Error())
	} else {
		lastError = ""
	}
	updateTimer()
	invalidate()
}

func requestExit() {
	if holidayBusy {
		return
	}
	holidayBusy = true
	defer func() { holidayBusy = false }()
	if holidayOn {
		if err := restoreHoliday(); err != nil {
			errorMessage("Не удалось вернуть исходные обои. Резервная копия сохранена.\n\n" + err.Error())
			// Still allow exiting. The next launch retries from the journal.
		}
	}
	u("DestroyWindow", mainWindow)
}

// The existing journal stays valid while switching between seasonal images.
func refreshHoliday(old settings) error {
	if !holidayOn || (old.Wallpaper == cfg.Wallpaper && old.Fit == cfg.Fit) {
		return nil
	}
	journal, image, err := holidayPaths()
	if err != nil {
		return err
	}
	if _, err = os.Stat(journal); err != nil {
		return err
	}
	if err = os.WriteFile(image, backgrounds[cfg.Wallpaper], 0600); err != nil {
		return err
	}
	return withWallpaper(func(w *comObject) error {
		if err := w.applyHoliday(image); err != nil {
			restorePath := filepath.Join(filepath.Dir(image), fmt.Sprintf("sever-5-wall-%d.jpg", old.Wallpaper))
			if _, e := os.Stat(restorePath); e == nil {
				return errors.Join(err, w.hr(wallSetImage, 0, uintptr(unsafe.Pointer(wide(restorePath)))), w.hr(wallSetPosition, fits[old.Fit]))
			}
			return err
		}
		return nil
	})
}
