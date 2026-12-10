package main

func maskPixels(pixels []uint32, w, h, left, top, right, bottom int) {
	left, right = max(0, left), min(w, right)
	top, bottom = max(0, top), min(h, bottom)
	if left >= right || top >= bottom {
		return
	}
	for y := top; y < bottom; y++ {
		clear(pixels[y*w+left : y*w+right])
	}
}

func hasVisiblePixels(pixels []uint32) bool {
	for _, p := range pixels {
		if p>>24 != 0 {
			return true
		}
	}
	return false
}
