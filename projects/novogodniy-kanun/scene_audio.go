package main

import (
	"math"
	"math/rand"
)

type sceneSound uint8

const (
	soundJump sceneSound = iota
	soundLanding
	soundBreak
	soundRebuild
	soundThrow
	soundLights
	soundGiftOpen
	soundGiftClose
	soundLift
	soundSaluteRise
	soundSaluteBurst
	soundStar
	soundWind
	soundCount
)

type soundEvent struct {
	from int
	kind sceneSound
}

type soundSpec struct {
	time, body, noise, decay float64
	notes                    [3]float64
}

var soundSpecs = [soundCount]soundSpec{
	{.18, 155, .30, 13, [3]float64{392}},                   // jump
	{.20, 108, .71, 16, [3]float64{}},                      // landing
	{.42, 88, .89, 10, [3]float64{}},                       // fragments
	{.52, 0, .05, 7.4, [3]float64{415.3, 554.4, 659.3}},    // reforms
	{.28, 112, .86, 8.9, [3]float64{}},                     // snowball
	{.32, 0, .04, 10, [3]float64{587.3, 880}},              // lights
	{.50, 75, .21, 10, [3]float64{523.25, 659.25, 783.99}}, // open
	{.16, 154, .42, 17, [3]float64{}},                      // close
	{.16, 124, .23, 15, [3]float64{}},                      // lift
	{.42, 104, .29, 6.8, [3]float64{349.2, 466.2}},         // launch
	{.54, 75, .85, 8.1, [3]float64{}},                      // burst
	{.42, 0, .15, 7.8, [3]float64{698.5, 523.25}},          // star
	{.48, 66, .84, 4.5, [3]float64{}},                      // wind
}

func synthSceneSound(kind sceneSound, variant int) []int16 {
	spec := soundSpecs[kind]
	rng := rand.New(rand.NewSource(19031 + int64(kind)*1597 + int64(variant)*621))
	n := int(math.Round(spec.time * sweepRate))
	out := make([]int16, n)
	detune := .952 + rng.Float64()*.096
	lo, band, fast := 0.0, 0.0, 0.0
	for i := range out {
		t := float64(i) / sweepRate
		x := rng.Float64()*2 - 1
		lo += .019 * (x - lo)
		band += .135 * (x - band)
		fast += .29 * (x - fast)
		flow := .54 + .46*math.Exp(-math.Pow((t-.075)/.08, 2))
		if kind == soundBreak || kind == soundSaluteBurst {
			flow = .22 + .78*math.Pow(math.Abs(math.Sin(t*171)+.48*math.Sin(t*119))/1.48, 2.6)
		}
		noise := ((band-lo)*.47 + (fast-band)*.18) * spec.noise * flow
		body := 0.0
		if spec.body > 0 {
			body = .18 * math.Sin(2*math.Pi*spec.body*detune*(t-.37*t*t)) * math.Exp(-19*t)
		}
		value := (noise + body) * math.Exp(-t*spec.decay)
		for j, note := range spec.notes {
			u := t - float64(j)*.057
			if note == 0 || u < 0 {
				continue
			}
			p := u * note * detune * 2 * math.Pi
			tone := (math.Sin(p) + .14*math.Sin(p*2.006) + .05*math.Sin(p*3.01)) * min(1, u/.012)
			value += tone * .096 * math.Exp(-u*spec.decay) * math.Exp(-float64(j)*.21)
		}
		value *= min(1, t/.010) * min(1, (spec.time-t)/.060)
		out[i] = int16(max(-.44, min(.44, value)) * 32767)
	}
	return out
}
