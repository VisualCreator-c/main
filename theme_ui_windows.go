package main

import (
	"bytes"
	"image/jpeg"
)

func (p *panel) paintNav(c canvas, i int, name string) {
	r := tabButton(i)
	id := tabBase + i
	focused := p.focus == id && p.keyboard
	fill := uint32(0x102132)
	fg := muted
	if p.tab == i {
		fill, fg = 0x234255, titleColor
	}
	if p.hover == id {
		fill = mix(fill, accent, .13)
		fg = titleColor
	}
	if focused {
		c.card(r, 10, accent, fill)
	} else {
		c.rounded(r, 10, fill)
	}
	c.text(int(r.left), int(r.top), r.w(), r.h()-2, 14, 600, fg, name, 1)
}

func (p *panel) themeSurface(i int) *surface {
	if p.thumbnails[i] != nil {
		return p.thumbnails[i]
	}
	const w, h = 130, 34
	s := newSurface(w, h)
	if s == nil {
		return nil
	}
	img, err := jpeg.Decode(bytes.NewReader(backgrounds[i]))
	if err != nil {
		s.close()
		return nil
	}
	b := img.Bounds()
	usedH := min(b.Dy(), max(1, b.Dx()*h/w))
	for y := 0; y < h; y++ {
		iy := b.Min.Y + (b.Dy()-usedH)/2 + y*usedH/h
		for x := 0; x < w; x++ {
			r, g, bv, _ := img.At(b.Min.X+x*b.Dx()/w, iy).RGBA()
			s.pixels[y*w+x] = 0xff000000 | (r>>8)<<16 | (g>>8)<<8 | bv>>8
		}
	}
	p.thumbnails[i] = s
	return s
}

func (p *panel) paintTheme(c canvas, i int) {
	r := themeBox(i)
	x, y := int(r.left), int(r.top)
	edge, fill, fg := cardEdge, uint32(0x192e42), muted
	if cfg.Wallpaper == i || p.hover == themeBase+i || (p.keyboard && p.focus == themeBase+i) {
		edge = accent
		fg = titleColor
	}
	if cfg.Wallpaper == i {
		fill = 0x234758
		fg = accent
	}
	c.card(r, 10, edge, fill)
	if t := p.themeSurface(i); t != nil {
		image := c.scaled(bounds(x+3, y+3, 130, 34))
		g("StretchBlt", c.dc, uintptr(image.left), uintptr(image.top), uintptr(image.w()), uintptr(image.h()), t.dc, 0, 0, uintptr(t.w), uintptr(t.h), 0xcc0020)
	}
	c.text(x+4, y+36, 128, 20, 12, 600, fg, backgroundNames[i], 1|0x8000)
}

func (c canvas) paintHolidayMark() {
	c.card(bounds(28, 28, 55, 55), 17, 0x5f867f, 0x1b3e50)
	c.rounded(bounds(53, 67, 7, 8), 2, 0xb78864)
	c.poly(accent, point{55, 40}, point{69, 58}, point{63, 58}, point{72, 69}, point{39, 69}, point{48, 58}, point{42, 58})
	gold := uint32(0xffd394)
	c.poly(gold, point{56, 32}, point{58, 36}, point{63, 37}, point{58, 39}, point{56, 43}, point{54, 39}, point{49, 37}, point{54, 36})
	c.circle(54, 56, 2, gold)
	c.circle(61, 62, 2, gold)
	c.circle(48, 64, 2, gold)
}

func (p *panel) paintFestival(c canvas) {
	c.card(bounds(550, 366, 420, 230), 17, 0x41667f, 0x1b354e)
	c.text(568, 386, 360, 28, 18, 650, titleColor, "Салют на рабочем столе", 0)
	c.text(568, 427, 380, 23, 13, 450, muted, "Ракеты видно на открытых участках рабочего стола.", 0)
	c.text(568, 451, 380, 22, 13, 450, muted, "Салют также можно запустить из меню у часов.", 0)
	c.button(saluteBox(), saluteID, "Запустить салют", true, true)
}
