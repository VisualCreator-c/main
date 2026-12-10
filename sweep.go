package main

import "math"

const sweepRate = 44100

// Mixer state continues across every submitted audio buffer.
type sweepVoice struct {
	random                       uint32
	level, density               float64
	slow, middle, fast, last     float64
	grain, grainDecay, nextGrain float64
}

func (s *sweepVoice) noise() float64 {
	if s.random == 0 {
		s.random = 0x96bd04bf
	}
	s.random ^= s.random << 13
	s.random ^= s.random >> 17
	s.random ^= s.random << 5
	return float64(s.random)*(2.0/4294967295.0) - 1
}

func (s *sweepVoice) render(out []int16, gain float64, tone int) {
	const attack = .00090
	const release = .00038
	for i := range out {
		slew := attack
		if gain < s.level {
			slew = release
		}
		s.level += (gain - s.level) * slew
		s.density += (float64(tone) - s.density) * .00052
		r := s.noise()
		s.slow += .027 * (r - s.slow)
		s.middle += .138 * (r - s.middle)
		s.fast += .36 * (r - s.fast)
		s.nextGrain--
		if s.nextGrain <= 0 {
			// Powder breaks in a dense cluster of tiny grains, kept under
			// the continuous body of the scrape so it has no audible repeats.
			s.nextGrain = 81 + 84*(1+s.noise()) + 48*s.density
			s.grain += .22 + .27*(1+s.noise())
			s.grainDecay = .986 + .0047*s.density
		}
		s.grain *= s.grainDecay
		body := s.middle - s.slow
		friction := s.fast - s.middle
		signal := body*(.51+.19*s.density+.31*s.grain) + friction*(.21-.035*s.density+.59*s.grain)
		s.last += .46 * (signal - s.last)
		v := s.last * 2.25
		out[i] = int16(s.level * (v / (1 + 1.9*math.Abs(v))) * 32767)
	}
}

// While the user is moving, short gaps between contacts blend into one stroke.
func sweepGain(volume int, enabled, preview, moving bool, sinceContact float64, amount float64) float64 {
	if !enabled || volume <= 0 {
		return 0
	}
	v := float64(clamp(volume, 0, 100)) / 100
	if preview {
		return .91 * v
	}
	if !moving || sinceContact < 0 || sinceContact >= .19 {
		return 0
	}
	hold := 1 - min(1, max(0, (sinceContact-.062)/.128))
	force := min(1, .76+.09*math.Log1p(max(0, amount)))
	return v * hold * force
}
