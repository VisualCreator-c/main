package main

import (
	"fmt"
	"syscall"
	"time"
	"unsafe"
)

const (
	layoutWidth         = 1020
	layoutHeight        = 684
	background   uint32 = 0x0b1727
	card         uint32 = 0x142a40
	cardEdge     uint32 = 0x30516b
	titleColor   uint32 = 0xf3f8fc
	muted        uint32 = 0xafc6d8
	accent       uint32 = 0xb2f0dd
	ink          uint32 = 0x163831
)

var preview = bounds(28, 152, 480, 389)
var tabs = [...]string{"Снег", "Физика", "Экран", "Украшения", "Снеговик", "Темы", "Праздник", "Конфиги"}

const (
	snowPage = iota
	physicsPage
	coverPage
	decorPage
	petPage
	wallpaperPage
	festivalPage
	profilePage
)

var sweepNames = [...]string{"Свежий снег", "Плотный снег"}
var choices = [...]string{"Тихий", "Снегопад", "Метель"}

const (
	mainID          = 1
	tabBase         = 10
	presetBase      = 20
	rowBase         = 40
	profileRow      = 70
	profilePrevious = 74
	profileNext     = 75
	profileNew      = 76
	profileUse      = 77
	profileSave     = 78
	profileRemove   = 79
	profileFolder   = 80
	profileReload   = 81
	holidayID       = 82
	resetObjects    = 83
	clearCoverID    = 84
	soundTestID     = 85
	themeBase       = 90
	actorBase       = 110
	saluteID        = 116
	themePrevious   = 117
	themeNext       = 118
	themesPerPage   = 6
)

type control struct {
	label   string
	number  *int
	on      *bool
	options []string
}

func value(label string, n *int) control         { return control{label: label, number: n} }
func toggleOption(label string, n *bool) control { return control{label: label, on: n} }
func choose(label string, n *int, options []string) control {
	return control{label: label, number: n, options: options}
}

func currentControls(tab int) []control {
	switch tab {
	case snowPage:
		return []control{value("Плотность", &cfg.Density), value("Скорость", &cfg.Speed),
			value("Направление ветра", &cfg.Wind), value("Размер хлопьев", &cfg.Size),
			toggleOption("Крупные снежинки-кристаллы", &cfg.Crystals),
			toggleOption("Плавный режим · до 60 к/с", &cfg.HighFPS),
			toggleOption("Экономичный режим · 15 к/с", &cfg.Eco)}
	case physicsPage:
		return []control{toggleOption("Накопление от снежинок", &cfg.CollectSnow),
			toggleOption("Глубокие сугробы", &cfg.DeepSnow), value("Сколько снега остаётся от хлопьев", &cfg.FillSpeed),
			value("Размер сугробов", &cfg.Drift), value("Скорость таяния", &cfg.Melt),
			toggleOption("Снег у края рабочего стола", &cfg.Ground), toggleOption("Снег на кромке окна", &cfg.Caps),
			toggleOption("Отскок от фигурок", &cfg.FlakeBounce), value("Сила тяжести", &cfg.Gravity), value("Завихрения", &cfg.Turbulence),
			toggleOption("Снег реагирует на курсор", &cfg.Interactive), value("Сила порыва от курсора", &cfg.Push)}
	case coverPage:
		return []control{toggleOption("Запотевание экрана", &cfg.Fog), value("Густота запотевания", &cfg.FogAmount),
			value("Скорость запотевания", &cfg.FogSpeed), value("Радиус ластика", &cfg.EraserRadius),
			toggleOption("Ластик без клавиши Alt", &cfg.EasyEraser), toggleOption("Звук уборки", &cfg.SweepAudio),
			value("Громкость уборки", &cfg.SweepVolume), choose("Тембр уборки", &cfg.SweepTone, sweepNames[:]),
			toggleOption("Звуки фигурок и салюта", &cfg.SceneAudio), value("Громкость звуков сцены", &cfg.SceneVolume),
			toggleOption("Звуки звёзд и ветра", &cfg.AmbientAudio)}
	case decorPage:
		return []control{toggleOption("Показывать украшения", &cfg.Decorations), value("Масштаб фигурок", &cfg.DecorSize),
			toggleOption("Ёлка", &cfg.Tree), toggleOption("Гирлянда", &cfg.Lights),
			choose("Цвет гирлянды", &cfg.LightStyle, []string{"Под тему", "Янтарная", "Ледяная"}),
			toggleOption("Подарки", &cfg.Gifts), value("Количество конфетти", &cfg.Confetti)}
	case petPage:
		return []control{toggleOption("Снеговик", &cfg.Snowman), toggleOption("Самостоятельная ходьба", &cfg.Patrol),
			toggleOption("Ходить от края до края", &cfg.LongPatrol), value("Скорость ходьбы", &cfg.WalkSpeed),
			toggleOption("Подходит к курсору", &cfg.Curious), toggleOption("Падение после отпускания", &cfg.PetGravity),
			toggleOption("Разбирается при сильном ударе", &cfg.PetBreak), value("Прочность снеговика", &cfg.ImpactLimit)}
	case wallpaperPage:
		return []control{toggleOption("Анимация обоев", &cfg.LiveWallpaper), value("Глубина движения", &cfg.WallpaperMotion),
			toggleOption("Параллакс от курсора", &cfg.WallpaperCursor), toggleOption("Снег на разных планах", &cfg.WallpaperSnow),
			choose("Размещение обоев", &cfg.Fit, fitNames[:]), toggleOption("Цвет снега и ёлки под тему", &cfg.ThemeColors)}
	case festivalPage:
		return []control{toggleOption("Падающие звёзды", &cfg.ShootingStars),
			toggleOption("Гирлянда светится волной", &cfg.GarlandWave),
			toggleOption("Сюрпризы в подарках", &cfg.GiftSurprises),
			value("Размах салюта", &cfg.SaluteSize)}
	default:
		return nil
	}
}

type panel struct {
	dpi                             int
	back, previewBuffer             *surface
	brushes, fonts                  map[uint32]uintptr
	tab, hover, focus, drag         int
	tracking, keyboard, previewDrag bool
	pointer                         point
	cachedWallpaper, cachedFit      int
	themePage                       int
	wallpaperArt                    *wallpaperImage
	wallpaperMotion                 wallpaperMotion
	brushTracking                   brushTracker
	previewFog                      condensation
	festival                        festival
	thumbnails                      [len(winterThemes)]*surface
	basePixels, oldPixels           []uint32
	themeFade, navPosition          float64
	snow                            snowfall
	art                             decorations
	status, message                 string
	profiles                        []profile
	selected, page                  int
}

func (p *panel) loadScene() {
	p.hover, p.focus, p.drag, p.selected, p.cachedWallpaper = -1, mainID, -1, -1, -1
	p.brushes = make(map[uint32]uintptr)
	p.fonts = make(map[uint32]uintptr)
	p.art = newDecorations()
}

func (p *panel) scale(v int) int { return (v*p.dpi + 48) / 96 }
func (p *panel) close() {
	p.back.close()
	p.previewBuffer.close()
	for _, b := range p.thumbnails {
		b.close()
	}
	for _, h := range p.brushes {
		g("DeleteObject", h)
	}
	for _, h := range p.fonts {
		g("DeleteObject", h)
	}
}
func (p *panel) brush(c uint32) uintptr {
	if p.brushes[c] == 0 {
		p.brushes[c] = g("CreateSolidBrush", color(c))
	}
	return p.brushes[c]
}

type canvas struct {
	p  *panel
	dc uintptr
}

func (c canvas) scaled(r rect) rect {
	s := c.p.scale
	return rect{int32(s(int(r.left))), int32(s(int(r.top))), int32(s(int(r.right))), int32(s(int(r.bottom)))}
}
func (c canvas) fill(r rect, col uint32) {
	r = c.scaled(r)
	u("FillRect", c.dc, uintptr(unsafe.Pointer(&r)), c.p.brush(col))
}
func (c canvas) shape(r rect, radius int, col uint32, round bool) {
	r = c.scaled(r)
	brush := g("SelectObject", c.dc, c.p.brush(col))
	pen := g("SelectObject", c.dc, g("GetStockObject", 8))
	if round {
		d := uintptr(c.p.scale(radius * 2))
		g("RoundRect", c.dc, uintptr(r.left), uintptr(r.top), uintptr(r.right), uintptr(r.bottom), d, d)
	} else {
		g("Ellipse", c.dc, uintptr(r.left), uintptr(r.top), uintptr(r.right), uintptr(r.bottom))
	}
	g("SelectObject", c.dc, pen)
	g("SelectObject", c.dc, brush)
}
func (c canvas) circle(x, y, r int, col uint32) {
	c.shape(bounds(x-r, y-r, r*2+1, r*2+1), 0, col, false)
}
func (c canvas) rounded(r rect, radius int, col uint32) { c.shape(r, radius, col, true) }
func (c canvas) card(r rect, radius int, border, fill uint32) {
	c.rounded(r, radius, border)
	c.rounded(bounds(int(r.left)+1, int(r.top)+1, r.w()-2, r.h()-2), radius-1, fill)
}

func (c canvas) text(x, y, w, h, size, weight int, col uint32, s string, align uintptr) {
	key := uint32(c.p.scale(size))<<16 | uint32(weight)
	f := c.p.fonts[key]
	if f == 0 {
		f = g("CreateFontW", uintptr(-c.p.scale(size)), 0, 0, 0, uintptr(weight), 0, 0, 0, 1, 0, 0, 5, 0, uintptr(unsafe.Pointer(wide("Segoe UI"))))
		c.p.fonts[key] = f
	}
	prev := g("SelectObject", c.dc, f)
	g("SetTextColor", c.dc, color(col))
	g("SetBkMode", c.dc, 1)
	r := c.scaled(bounds(x, y, w, h))
	str := syscall.StringToUTF16(s)
	u("DrawTextW", c.dc, uintptr(unsafe.Pointer(&str[0])), uintptr(len(str)-1), uintptr(unsafe.Pointer(&r)), align|0x824)
	g("SelectObject", c.dc, prev)
}

func (c canvas) poly(col uint32, ps ...point) {
	for i := range ps {
		ps[i] = point{int32(c.p.scale(int(ps[i].x))), int32(c.p.scale(int(ps[i].y)))}
	}
	b := g("SelectObject", c.dc, c.p.brush(col))
	p := g("SelectObject", c.dc, g("GetStockObject", 8))
	g("Polygon", c.dc, uintptr(unsafe.Pointer(&ps[0])), uintptr(len(ps)))
	g("SelectObject", c.dc, p)
	g("SelectObject", c.dc, b)
}

type panelItem struct {
	id int
	r  rect
}

func mainButton() rect        { return bounds(782, 36, 210, 42) }
func tabButton(i int) rect    { return bounds(33+i*120, 99, 114, 36) }
func presetButton(i int) rect { return bounds(28+i*163, 600, 154, 37) }
func controlRow(i int) rect   { return bounds(550, 219+i*31, 420, 31) }
func sliderTrack(r rect) rect { return bounds(794, int(r.top)+15, 122, 16) }
func profileBox(i int) rect   { return bounds(550, 216+46*i, 420, 40) }
func profileActionBox(id int) rect {
	switch id {
	case profilePrevious:
		return bounds(550, 407, 60, 32)
	case profileNext:
		return bounds(910, 407, 60, 32)
	case profileNew:
		return bounds(550, 458, 205, 37)
	case profileUse:
		return bounds(764, 458, 206, 37)
	case profileSave:
		return bounds(550, 504, 205, 37)
	case profileRemove:
		return bounds(764, 504, 206, 37)
	case profileFolder:
		return bounds(550, 558, 205, 36)
	default:
		return bounds(764, 558, 206, 36)
	}
}
func actorBox(i int) rect { return bounds(550+i*85, 539, 81, 35) }
func saluteBox() rect     { return bounds(560, 494, 400, 40) }
func specialButton() rect { return bounds(550, 591, 420, 35) }
func holidayButton() rect { return bounds(550, 588, 420, 37) }
func soundTestBox() rect  { return bounds(550, 592, 206, 34) }
func clearBox() rect      { return bounds(764, 592, 206, 34) }
func themeBox(i int) rect {
	i %= themesPerPage
	return bounds(550+(i%3)*142, 416+(i/3)*64, 136, 58)
}
func themePageBox(id int) rect {
	if id == themePrevious {
		return bounds(550, 550, 54, 29)
	}
	return bounds(916, 550, 54, 29)
}
func (p *panel) themeRange() (int, int) {
	first := p.themePage * themesPerPage
	return first, min(first+themesPerPage, len(winterThemes))
}

func (p *panel) items() []panelItem {
	out := make([]panelItem, 0, 21)
	out = append(out, panelItem{mainID, mainButton()})
	for i := range tabs {
		out = append(out, panelItem{tabBase + i, tabButton(i)})
	}
	for i := range choices {
		out = append(out, panelItem{presetBase + i, presetButton(i)})
	}
	for i := range currentControls(p.tab) {
		out = append(out, panelItem{rowBase + i, controlRow(i)})
	}
	switch p.tab {
	case coverPage:
		out = append(out, panelItem{clearCoverID, clearBox()})
		if cfg.SweepAudio && cfg.SweepVolume > 0 {
			out = append(out, panelItem{soundTestID, soundTestBox()})
		}
	case decorPage:
		for i := range actorNames {
			if cfg.actorEnabled(i) {
				out = append(out, panelItem{actorBase + i, actorBox(i)})
			}
		}
		out = append(out, panelItem{resetObjects, specialButton()})
	case festivalPage:
		out = append(out, panelItem{saluteID, saluteBox()})
	case wallpaperPage:
		first, end := p.themeRange()
		for i := first; i < end; i++ {
			out = append(out, panelItem{themeBase + i, themeBox(i)})
		}
		if p.themePage > 0 {
			out = append(out, panelItem{themePrevious, themePageBox(themePrevious)})
		}
		if end < len(winterThemes) {
			out = append(out, panelItem{themeNext, themePageBox(themeNext)})
		}
		out = append(out, panelItem{holidayID, holidayButton()})
	case profilePage:
		for i := 0; i < 4 && p.page*4+i < len(p.profiles); i++ {
			out = append(out, panelItem{profileRow + i, profileBox(i)})
		}
		if p.page > 0 {
			out = append(out, panelItem{profilePrevious, profileActionBox(profilePrevious)})
		}
		if (p.page+1)*4 < len(p.profiles) {
			out = append(out, panelItem{profileNext, profileActionBox(profileNext)})
		}
		for _, a := range []int{profileNew, profileUse, profileSave, profileRemove, profileFolder, profileReload} {
			if p.enabled(a) {
				out = append(out, panelItem{a, profileActionBox(a)})
			}
		}
	}
	return out
}

func (p *panel) enabled(id int) bool {
	switch id {
	case profileUse, profileSave, profileRemove:
		return p.selected >= 0 && p.selected < len(p.profiles)
	case profileNew:
		return len(p.profiles) < profileLimit
	default:
		return true
	}
}

func (p *panel) paint(h, dc uintptr) {
	var r rect
	u("GetClientRect", h, uintptr(unsafe.Pointer(&r)))
	if p.back == nil || p.back.w != r.w() || p.back.h != r.h() {
		p.back.close()
		p.back = newSurface(r.w(), r.h())
	}
	if p.back == nil {
		u("FillRect", dc, uintptr(unsafe.Pointer(&r)), p.brush(background))
		return
	}
	c := canvas{p, p.back.dc}
	u("FillRect", c.dc, uintptr(unsafe.Pointer(&r)), p.brush(background))
	for y := 0; y < 145; y += 5 {
		c.fill(bounds(0, y, layoutWidth, 6), mix(0x29435f, background, float64(y)/145))
	}
	c.paintHolidayMark()
	c.text(100, 24, 560, 38, 32, 700, titleColor, appTitle, 0)
	c.text(101, 63, 395, 20, 14, 500, muted, "Праздничный рабочий стол", 0)
	pause := "Включить снег"
	if cfg.Active {
		pause = "Поставить на паузу"
	}
	c.button(mainButton(), mainID, pause, true, true)
	c.card(bounds(28, 94, 964, 46), 14, cardEdge, 0x102132)
	for i, name := range tabs {
		p.paintNav(c, i, name)
	}
	c.rounded(bounds(74+int(p.navPosition*120), 131, 32, 2), 1, accent)
	p.paintLive(c)
	c.card(bounds(28, 548, 480, 45), 12, cardEdge, 0x192d42)
	c.text(42, 551, 450, 19, 13, 600, titleColor, "Нажми на фигурку, чтобы вывести её вперёд", 0)
	c.text(42, 571, 450, 16, 12, 400, muted, "Перетаскивание · перемещение     Alt · ластик", 0)
	for i, name := range choices {
		v := presets[i]
		selected := v.Density == cfg.Density && v.Speed == cfg.Speed && v.Wind == cfg.Wind && v.Size == cfg.Size
		c.button(presetButton(i), presetBase+i, name, selected, true)
	}
	p.paintSettings(c)
	c.fill(bounds(28, 650, 964, 1), cardEdge)
	dot := accent
	if !cfg.Active {
		dot = muted
	}
	c.circle(33, 667, 3, dot)
	status := p.status
	if p.message != "" {
		status = p.message
	}
	if lastError != "" {
		status = lastError
	}
	c.text(45, 651, 698, 31, 13, 500, muted, status, 0x8000)
	shortcut := "Ctrl + Alt + S  ·  пауза"
	if !hotkeyReady {
		shortcut = "Горячая клавиша занята"
	}
	c.text(750, 651, 242, 31, 13, 500, muted, shortcut, 2)
	g("BitBlt", dc, 0, 0, uintptr(r.w()), uintptr(r.h()), c.dc, 0, 0, 0xcc0020)
}

func (c canvas) button(r rect, id int, label string, selected, enabled bool) {
	bg, fg, edge := uint32(0x1a2d3c), titleColor, cardEdge
	if selected {
		bg, fg, edge = accent, ink, accent
	}
	if !enabled {
		bg, fg = card, 0x768d9c
	} else if c.p.hover == id {
		bg = mix(bg, 0xe6fff7, .16)
	}
	if c.p.keyboard && c.p.focus == id {
		edge = 0xf3ffee
	}
	c.card(r, 10, edge, bg)
	c.text(int(r.left)+5, int(r.top), r.w()-10, r.h(), 14, 650, fg, label, 1|0x8000)
}

func (p *panel) paintSettings(c canvas) {
	c.card(bounds(529, 152, 463, 485), 19, cardEdge, card)
	head := [...]string{"Снегопад", "Хлопья и сугробы", "Запотевание и ластик", "Украшения", "Ходьба и падение", "Живые обои", "Праздничные эффекты", "Мои конфиги"}
	c.rounded(bounds(550, 174, 4, 19), 2, accent)
	c.text(563, 166, 405, 35, 22, 650, titleColor, head[p.tab], 0)
	c.fill(bounds(550, 207, 420, 1), cardEdge)
	for i, item := range currentControls(p.tab) {
		r := controlRow(i)
		id := rowBase + i
		x, y := int(r.left), int(r.top)
		if p.hover == id || (p.keyboard && p.focus == id) {
			edge := cardEdge
			if p.focus == id && p.keyboard {
				edge = accent
			}
			c.card(r, 7, edge, 0x203647)
		}
		c.text(x+8, y, 235, 31, 14, 500, titleColor, item.label, 0x8000)
		switch {
		case item.on != nil:
			bg, dot, k := uint32(0x364f63), muted, 10
			if *item.on {
				bg, dot, k = accent, ink, 31
			}
			c.rounded(bounds(x+368, y+8, 41, 18), 9, bg)
			c.circle(x+368+k, y+17, 5, dot)
		case len(item.options) > 0:
			c.rounded(bounds(x+245, y+4, 163, 26), 8, 0x263b4d)
			c.text(x+250, y+4, 153, 26, 13, 600, accent, item.options[*item.number]+"  ›", 1|0x8000)
		default:
			track := sliderTrack(r)
			v := *item.number
			c.rounded(bounds(int(track.left), int(track.top), track.w(), 4), 2, 0x3d5869)
			c.rounded(bounds(int(track.left), int(track.top), max(1, track.w()*v/100), 4), 2, accent)
			c.circle(int(track.left)+track.w()*v/100, int(track.top)+2, 5, accent)
			label := fmt.Sprint(v)
			if item.number == &cfg.EraserRadius {
				label = fmt.Sprintf("%d px", int(erasePixels(cfg)))
			}
			c.text(921, y, 45, 34, 12, 600, accent, label, 2)
		}
	}
	switch p.tab {
	case snowPage:
		c.text(556, 575, 400, 24, 13, 450, muted, "Ветер 50 — штиль, ниже — влево, выше — вправо.", 0)
	case physicsPage:
		c.text(556, 600, 408, 23, 13, 450, muted, "Слой растёт, когда хлопья попадают на поверхность.", 0)
	case coverPage:
		help := "Alt стирает снег и запотевание."
		if wipeHotkeyReady {
			help += "   Ctrl + Alt + X — очистка экрана."
		}
		c.text(556, 565, 408, 22, 12, 550, muted, help, 0x8000)
		c.button(soundTestBox(), soundTestID, "Послушать уборку", false, cfg.SweepAudio && cfg.SweepVolume > 0)
		c.button(clearBox(), clearCoverID, "Очистить экраны", false, true)
	case decorPage:
		c.text(556, 467, 410, 24, 14, 550, titleColor, winterScene.status(), 0x8000)
		c.text(556, 510, 410, 21, 13, 550, muted, "Поставить на передний план", 0)
		for i, label := range actorNames {
			c.button(actorBox(i), actorBase+i, label, cfg.frontActor() == i, cfg.actorEnabled(i))
		}
		c.button(specialButton(), resetObjects, "Вернуть фигурки на места", false, true)
	case petPage:
		c.text(556, 504, 410, 24, 14, 550, titleColor, "Подними и отпусти снеговика или резко ударь о низ.", 0)
		c.text(556, 532, 410, 24, 13, 450, muted, "После сильного удара он соберётся примерно за 2 с.", 0)
	case wallpaperPage:
		first, end := p.themeRange()
		for i := first; i < end; i++ {
			p.paintTheme(c, i)
		}
		c.button(themePageBox(themePrevious), themePrevious, "‹", false, p.themePage > 0)
		c.button(themePageBox(themeNext), themeNext, "›", false, end < len(winterThemes))
		pages := (len(winterThemes) + themesPerPage - 1) / themesPerPage
		c.text(608, 550, 302, 29, 13, 500, muted, fmt.Sprintf("%d / %d", p.themePage+1, pages), 1)
		label := "Включить «Новый год»"
		if holidayOn {
			label = "Вернуть прежние обои"
		}
		c.button(holidayButton(), holidayID, label, !holidayOn, true)
	case festivalPage:
		p.paintFestival(c)
	case profilePage:
		p.paintProfiles(c)
	}
}

func (p *panel) paintProfiles(c canvas) {
	if len(p.profiles) == 0 {
		c.text(557, 238, 408, 30, 17, 600, titleColor, "Сохрани свою первую сцену", 0)
		c.text(557, 274, 408, 28, 14, 450, muted, "Положение фигурок тоже попадёт в конфиг.", 0)
	}
	for i := 0; i < 4 && p.page*4+i < len(p.profiles); i++ {
		n := p.page*4 + i
		c.button(profileBox(i), profileRow+i, p.profiles[n].Name, p.selected == n, true)
	}
	if len(p.profiles) > 4 {
		c.button(profileActionBox(profilePrevious), profilePrevious, "‹", false, p.page > 0)
		c.button(profileActionBox(profileNext), profileNext, "›", false, (p.page+1)*4 < len(p.profiles))
		c.text(624, 407, 272, 32, 13, 500, muted, fmt.Sprintf("Страница %d из %d", p.page+1, (len(p.profiles)+3)/4), 1)
	}
	labels := []string{"Создать конфиг", "Применить", "Перезаписать", "Удалить", "Открыть папку", "Обновить список"}
	for i, label := range labels {
		id := [...]int{profileNew, profileUse, profileSave, profileRemove, profileFolder, profileReload}[i]
		c.button(profileActionBox(id), id, label, id == profileNew, p.enabled(id))
	}
}

type trackMouse struct {
	size, flags uint32
	hwnd        uintptr
	hoverTime   uint32
}

func (p *panel) mouse(pos uintptr, click bool) {
	p.pointer = point{int32(int(int16(wordLow(pos))) * 96 / max(1, p.dpi)), int32(int(int16(wordHigh(pos))) * 96 / max(1, p.dpi))}
	x, y := int(p.pointer.x), int(p.pointer.y)
	if !p.tracking {
		t := trackMouse{size: 24, flags: 2, hwnd: mainWindow}
		p.tracking = u("TrackMouseEvent", uintptr(unsafe.Pointer(&t))) != 0
	}
	if p.drag >= 0 {
		p.moveSlider(p.drag, x)
		return
	}
	hit := -1
	for _, item := range p.items() {
		if item.r.contains(x, y) {
			hit = item.id
			break
		}
	}
	if hit != p.hover {
		p.hover = hit
		invalidate()
	}
	if !click {
		return
	}
	p.keyboard = false
	if hit < 0 && preview.contains(x, y) {
		p.previewPress(x, y)
		return
	}
	if hit < 0 {
		return
	}
	p.focus = hit
	items := currentControls(p.tab)
	if hit >= rowBase && hit < rowBase+len(items) && items[hit-rowBase].number != nil && len(items[hit-rowBase].options) == 0 {
		p.drag = hit - rowBase
		u("SetCapture", mainWindow)
		p.moveSlider(p.drag, x)
	} else {
		p.activate(hit)
	}
}
func (p *panel) moveSlider(i, x int) {
	r := sliderTrack(controlRow(i))
	*currentControls(p.tab)[i].number = clamp((x-int(r.left))*100/r.w(), 0, 100)
	invalidate()
}

func (p *panel) release() {
	dragged, previewDrag := p.drag >= 0, p.previewDrag
	p.drag, p.previewDrag = -1, false
	if previewDrag {
		p.art.move(p.scenePoint(int(p.pointer.x), int(p.pointer.y)))
		p.art.release()
		p.commitPreview()
	}
	if dragged {
		changed(false)
	}
}

func (p *panel) activate(id int) {
	p.message = ""
	items := currentControls(p.tab)
	switch {
	case id == mainID:
		toggle()
	case id >= tabBase && id < tabBase+len(tabs):
		p.tab = id - tabBase
		if p.tab == wallpaperPage {
			p.themePage = cfg.Wallpaper / themesPerPage
		}
		if p.tab == profilePage {
			selected := ""
			if p.enabled(profileUse) {
				selected = p.profiles[p.selected].id
			}
			p.reloadProfiles(selected)
		}
	case id >= presetBase && id < presetBase+len(presets):
		v := presets[id-presetBase]
		cfg.Density, cfg.Speed, cfg.Wind, cfg.Size = v.Density, v.Speed, v.Wind, v.Size
		changed(false)
	case id >= rowBase && id < rowBase+len(items):
		item := items[id-rowBase]
		before := cfg
		if item.on != nil {
			*item.on = !*item.on
			if item.on == &cfg.HighFPS && cfg.HighFPS {
				cfg.Eco = false
			}
			if item.on == &cfg.Eco && cfg.Eco {
				cfg.HighFPS = false
			}
		} else if len(item.options) > 0 {
			*item.number = (*item.number + 1) % len(item.options)
		} else {
			break
		}
		next := cfg
		cfg = before
		changeSettings(next)
	case id == resetObjects:
		cfg.Objects = [5]int{}
		cfg.Positions = [5]placement{}
		cfg.ActorOrder = defaultActorOrder
		p.art = newDecorations()
		winterScene.art = newDecorations()
		changed(false)
	case id >= actorBase && id < actorBase+actorCount:
		if cfg.bringForward(id - actorBase) {
			changed(false)
		}
		winterScene.raise(true)
	case id == saluteID:
		launchSalute()
	case id == clearCoverID:
		clearSnow()
	case id == soundTestID:
		cleaningSound.preview(time.Now())
	case id >= themeBase && id < themeBase+len(winterThemes):
		next := cfg
		next.Wallpaper = id - themeBase
		changeSettings(next)
	case id == themePrevious || id == themeNext:
		if id == themePrevious && p.themePage > 0 {
			p.themePage--
		} else if id == themeNext && (p.themePage+1)*themesPerPage < len(winterThemes) {
			p.themePage++
		}
		p.focus = themeBase + p.themePage*themesPerPage
	case id == holidayID:
		toggleHoliday()
	case id >= profileRow && id < profilePrevious:
		p.selected = p.page*4 + id - profileRow
	case id == profilePrevious:
		p.page--
		p.selected = -1
	case id == profileNext:
		p.page++
		p.selected = -1
	case id == profileReload:
		p.reloadProfiles("")
		p.message = "Список обновлён"
	case id >= profileNew && id <= profileFolder:
		p.profileAction(id)
	}
	invalidate()
}

func (p *panel) key(key int) bool {
	switch key {
	case 9:
		p.keyboard = true
		jump := 1
		if u("GetKeyState", 16)&0x8000 != 0 {
			jump = -1
		}
		items := p.items()
		i := -1
		for n, item := range items {
			if item.id == p.focus {
				i = n
				break
			}
		}
		if i < 0 && jump < 0 {
			i = 0
		}
		p.focus = items[(i+jump+len(items))%len(items)].id
		invalidate()
	case 13, 32:
		p.keyboard = true
		for _, item := range p.items() {
			if item.id == p.focus {
				p.activate(p.focus)
				break
			}
		}
	case 35, 36, 37, 38, 39, 40:
		items := currentControls(p.tab)
		i := p.focus - rowBase
		if i < 0 || i >= len(items) || items[i].number == nil || len(items[i].options) != 0 {
			return false
		}
		n := items[i].number
		p.keyboard = true
		switch key {
		case 35:
			*n = 100
		case 36:
			*n = 0
		case 37, 40:
			*n = max(0, *n-5)
		case 38, 39:
			*n = min(100, *n+5)
		}
		changed(false)
	default:
		return false
	}
	return true
}
