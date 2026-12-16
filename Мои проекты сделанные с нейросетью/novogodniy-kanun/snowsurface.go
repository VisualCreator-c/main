package main

import "math"

// The simulated bank supplies the silhouette. Two scales of ice grain and a
// light-facing contour give depth without changing how much snow is present.
func (b snowbank) paint(theme winterTheme, plot func(x, y int, tint uint32, alpha int)) {
	for x := b.edge.left; x < b.edge.right; x++ {
		h := b.level(x)
		if h < .13 {
			continue
		}
		slope := (b.level(x+3) - b.level(x-3)) / 6
		ripple := (.22*math.Sin(float64(x)*.17) + .19*math.Sin(float64(x)*.67)) * min(1, h*.72)
		ceil := max(0, h+ripple)
		steps := min(b.edge.y+1, int(math.Ceil(ceil)))
		lit := min(1, max(0, .63+slope*.34))
		base := mix(theme.shade, theme.snow, .51+.24*lit)
		bright := mix(theme.snow, 0xffffff, .16+.23*lit)
		for y := 0; y < steps; y++ {
			gy := b.edge.y - y
			depth := ceil - float64(y)
			rim := 1 / (1 + .17*max(0, depth-1))
			key := iceGrain(x, gy)
			fine := float64((key>>25)&31) / 31
			mid := float64((iceGrain(x/4, gy/3)>>25)&31) / 31
			col := mix(base, bright, min(1, .16+rim*.70+fine*.08+mid*.044))
			if key&0x1ff == 0 && depth > 1.3 {
				col = mix(col, 0xffffff, .60)
			}
			opacity := int(247 * min(1, max(0, depth+.10)))
			if y == 0 && h > 2 {
				opacity = 235
			}
			if opacity > 0 {
				plot(x, gy, col, opacity)
			}
		}
	}
}

func iceGrain(x, y int) uint32 {
	v := uint32(x)*0x9e3779b1 + uint32(y)*0x85ebca77
	v = (v ^ (v >> 16)) * 0x21f0aaad
	return v ^ (v >> 15)
}
