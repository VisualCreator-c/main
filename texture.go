package main

import (
	"bytes"
	"embed"
	"image"
	"image/png"
	"math"
)

//go:embed assets/decorations/*.png
var decorationImages embed.FS

type decorTexture struct {
	pixels []uint32
	w, h   int
}

var treeTexture = readDecoration("tree.png")
var snowTexture = readDecoration("snowball.png")
var giftTextures = [3]decorTexture{readDecoration("gift1.png"), readDecoration("gift2.png"), readDecoration("gift3.png")}

func readDecoration(name string) decorTexture {
	raw, err := decorationImages.ReadFile("assets/decorations/" + name)
	if err != nil {
		panic(err)
	}
	src, err := png.Decode(bytes.NewReader(raw))
	if err != nil {
		panic(err)
	}
	return premultipliedTexture(src, src.Bounds())
}

func premultipliedTexture(img image.Image, b image.Rectangle) decorTexture {
	tex := decorTexture{pixels: make([]uint32, b.Dx()*b.Dy()), w: b.Dx(), h: b.Dy()}
	for y := 0; y < tex.h; y++ {
		for x := 0; x < tex.w; x++ {
			r, g, bv, a := img.At(b.Min.X+x, b.Min.Y+y).RGBA()
			tex.pixels[y*tex.w+x] = (a>>8)<<24 | (r>>8)<<16 | (g>>8)<<8 | bv>>8
		}
	}
	return tex
}

func mergePixel(dst, src uint32) uint32 {
	a := src >> 24
	if a == 0 {
		return dst
	}
	if a == 255 || dst == 0 {
		return src
	}
	i := 255 - a
	return (a+(dst>>24)*i/255)<<24 |
		(((src>>16)&255)+((dst>>16)&255)*i/255)<<16 |
		(((src>>8)&255)+((dst>>8)&255)*i/255)<<8 |
		((src & 255) + (dst&255)*i/255)
}

func (t decorTexture) rows(first, last int) decorTexture {
	return decorTexture{t.pixels[first*t.w : last*t.w], t.w, last - first}
}

func alphaAverage(a, b, c, d uint32) uint32 {
	const rb uint32 = 0x00ff00ff
	return (((a&rb)+(b&rb)+(c&rb)+(d&rb))>>2)&rb |
		((((a>>8)&rb)+((b>>8)&rb)+((c>>8)&rb)+((d>>8)&rb))<<6)&0xff00ff00
}

func (t decorTexture) sample(u, v float64, soft bool) uint32 {
	x, y := u*float64(t.w)-.5, v*float64(t.h)-.5
	if !soft {
		return t.pixels[int(v*float64(t.h))*t.w+int(u*float64(t.w))]
	}
	x0, y0 := clamp(int(math.Floor(x)), 0, t.w-1), clamp(int(math.Floor(y)), 0, t.h-1)
	x1, y1 := min(t.w-1, x0+1), min(t.h-1, y0+1)
	return alphaAverage(t.pixels[y0*t.w+x0], t.pixels[y0*t.w+x1], t.pixels[y1*t.w+x0], t.pixels[y1*t.w+x1])
}

func (s sprite) photo(t decorTexture, x, y, w, h, turn, wind float64) {
	if w <= 0 || h <= 0 {
		return
	}
	x, y, w, h, wind = x*s.scale, y*s.scale, w*s.scale, h*s.scale, wind*s.scale
	sin, cos := math.Sincos(turn)
	hw, hh := w/2, h/2
	xr := math.Abs(cos)*hw + math.Abs(sin)*hh + math.Abs(wind) + 1
	yr := math.Abs(sin)*hw + math.Abs(cos)*hh + 1
	minX, maxX := max(0, int(math.Floor(x-xr))), min(s.w, int(math.Ceil(x+xr)))
	minY, maxY := max(0, int(math.Floor(y-yr))), min(s.h, int(math.Ceil(y+yr)))
	soft := w < float64(t.w)*.63
	for py := minY; py < maxY; py++ {
		dy := float64(py) + .5 - y
		branch := 1 - min(1, max(0, dy/h+.5))
		sway := wind * branch * branch
		for px := minX; px < maxX; px++ {
			dx := float64(px) + .5 - x - sway
			u, v := (cos*dx+sin*dy)/w+.5, (-sin*dx+cos*dy)/h+.5
			if u < 0 || u >= 1 || v < 0 || v >= 1 {
				continue
			}
			ink := t.sample(u, v, soft)
			i := py*s.w + px
			s.pixels[i] = mergePixel(s.pixels[i], ink)
		}
	}
}
