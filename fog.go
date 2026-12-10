package main

import "math"

const fogStep = 18

type condensation struct {
	w, h, cols, rows int
	fill, pattern    []float64
}

func (c *condensation) init(w, h int) {
	if c.w == w && c.h == h && len(c.fill) > 0 {
		return
	}
	c.w, c.h = w, h
	c.cols, c.rows = (w+fogStep-1)/fogStep+1, (h+fogStep-1)/fogStep+1
	c.fill = make([]float64, c.cols*c.rows)
	c.pattern = make([]float64, len(c.fill))
	for y := 0; y < c.rows; y++ {
		for x := 0; x < c.cols; x++ {
			u, v := float64(x)/float64(c.cols-1), float64(y)/float64(c.rows-1)
			edge := math.Pow(math.Abs(u-.5)*2, 1.8)*.27 + math.Pow(math.Abs(v-.5)*2, 2.1)*.21
			cloud := .44 + .13*math.Cos(u*9+math.Sin(v*7)) + .15*math.Sin(u*14+v*22) + .06*math.Cos(u*27-v*13)
			c.pattern[y*c.cols+x] = max(.20, min(1, cloud+edge))
		}
	}
}

func (c *condensation) reset() { clear(c.fill) }

func (c *condensation) tick(dt float64, w, h int, s settings, brush eraseStroke) {
	if !s.Fog || s.FogAmount == 0 || w < 1 || h < 1 {
		c.reset()
		return
	}
	c.init(w, h)
	rate := .15 + float64(s.FogSpeed)*.014
	weight := 1 - math.Exp(-max(0, min(.1, dt))*rate)
	strength := .80 * float64(s.FogAmount) / 100
	for i, texture := range c.pattern {
		c.fill[i] += (texture*strength - c.fill[i]) * weight
	}
	if !brush.active {
		return
	}
	r := brush.radius
	minX := clamp(int((min(brush.from.x, brush.to.x)-r)/fogStep), 0, c.cols-1)
	maxX := clamp(int((max(brush.from.x, brush.to.x)+r)/fogStep)+1, 0, c.cols-1)
	minY := clamp(int((min(brush.from.y, brush.to.y)-r)/fogStep), 0, c.rows-1)
	maxY := clamp(int((max(brush.from.y, brush.to.y)+r)/fogStep)+1, 0, c.rows-1)
	for y := minY; y <= maxY; y++ {
		for x := minX; x <= maxX; x++ {
			if distance := brush.distanceSquared(float64(x*fogStep), float64(y*fogStep)); distance < r*r {
				soft := min(1, (1-math.Sqrt(distance)/r)*4)
				c.fill[y*c.cols+x] *= 1 - soft
			}
		}
	}
}

func (c *condensation) draw(dst []uint32, tint uint32, blend bool) {
	if len(c.fill) == 0 {
		return
	}
	for y := 0; y < c.h; y++ {
		gy, fy := y/fogStep, float64(y%fogStep)/fogStep
		top, bottom := gy*c.cols, (gy+1)*c.cols
		for x := 0; x < c.w; x += fogStep {
			gx := x / fogStep
			left := c.fill[top+gx] + (c.fill[bottom+gx]-c.fill[top+gx])*fy
			right := c.fill[top+gx+1] + (c.fill[bottom+gx+1]-c.fill[top+gx+1])*fy
			a, step := 255*left, 255*(right-left)/fogStep
			start := y*c.w + x
			for i := start; i < start+min(fogStep, c.w-x); i++ {
				opacity := uint32(a)
				if blend {
					dst[i] = over(dst[i], tint, opacity)
				} else {
					dst[i] = premultiply(tint, opacity)
				}
				a += step
			}
		}
	}
}

func premultiply(color, a uint32) uint32 {
	return a<<24 | ((color>>16)&255)*a/255<<16 | ((color>>8)&255)*a/255<<8 | (color&255)*a/255
}

func over(old, color, a uint32) uint32 {
	if a == 0 {
		return old
	}
	if old == 0 || a == 255 {
		return premultiply(color, a)
	}
	r, g, b := (color>>16)&255, (color>>8)&255, color&255
	inv := 255 - a
	return (a+(old>>24)*inv/255)<<24 | (r*a+((old>>16)&255)*inv)/255<<16 | (g*a+((old>>8)&255)*inv)/255<<8 | (b*a+(old&255)*inv)/255
}
