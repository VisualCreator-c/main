package main

import "math"

// Time-exact damped spring. Drop, capture and present at different frame rates
// without the response changing stiffness or becoming unstable.
func springStep(value, speed *float64, target, w, damping, dt float64) {
	if dt <= 0 {
		return
	}
	decay := damping * w
	frequency := w * math.Sqrt(1-damping*damping)
	delta := *value - target
	q := (*speed + delta*decay) / frequency
	s, c := math.Sincos(frequency * dt)
	e := math.Exp(-decay * dt)
	position := delta*c + q*s
	*speed = e * (frequency*(q*c-delta*s) - decay*position)
	*value = target + e*position
}
