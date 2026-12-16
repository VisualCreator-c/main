package main

import "math"

const petPull = 970.0
const petRebuildAfter = 1.73
const petRebuildDuration = .67

type snowPiece struct {
	at, vel, rest vector
	spin, angle   float64
}

var packedOffsets = [5]vector{{0, -28}, {0, -64}, {0, -94}, {0, -124}, {14, -88}}
var pieceRadius = [5]float64{28, 24, 22, 11, 5}

type petMotion struct {
	zone            sceneZone
	falling, broken bool
	velocity        vector
	height, age     float64
	pieces          [5]snowPiece
}

func fallLimit(s settings) float64 { return 100 + float64(s.ImpactLimit)*1.55 }

func (d *decorations) dropPet() {
	v := d.pos[0]
	z := d.zoneFor(v)
	floor := z.y + z.h - 8
	if !d.config.PetGravity || floor-v.y < 3 {
		d.savePosition(0, v)
		return
	}
	xv := max(-185, min(185, d.dragVelocity.x))
	yv := max(-175, min(315, d.dragVelocity.y))
	d.motion = petMotion{zone: z, falling: true, height: floor - v.y, velocity: vector{xv, yv}}
	// Save a stable landing place even if the app closes while the pet is in the air.
	d.savePosition(0, vector{v.x, floor})
}

func (d *decorations) simulatePet(dt float64) bool {
	m := &d.motion
	if !m.falling && !m.broken {
		return false
	}
	d.vel = 0
	if m.falling {
		v := &d.pos[0]
		floor := m.zone.y + m.zone.h - 8
		v.x = m.zone.x + inFrame(v.x-m.zone.x+m.velocity.x*dt, 45, 45, m.zone.w)
		v.y += m.velocity.y*dt + .5*petPull*dt*dt
		m.velocity.y += petPull * dt
		m.velocity.x *= math.Exp(-1.5 * dt)
		ceiling := m.zone.y + 142
		if v.y < ceiling && m.velocity.y < 0 {
			v.y = ceiling
			m.velocity.y = 0
		}
		if v.y < floor {
			return true
		}
		v.y = floor
		impact := m.velocity
		hard := d.config.PetBreak && m.height >= fallLimit(d.config) && impact.y > 420
		zone := m.zone
		m.falling = false
		d.savePosition(0, *v)
		if hard {
			d.breakPet(zone, impact)
		} else {
			d.softLanding(impact, true)
		}
		return true
	}
	previous := m.age
	m.age += dt
	if m.age < petRebuildAfter {
		for i := range m.pieces {
			d.advancePiece(&m.pieces[i], m.zone, pieceRadius[i], dt)
		}
		return true
	}
	// Arrive at the end of the roll before starting the staggered rebuild.
	if previous < petRebuildAfter {
		for i := range m.pieces {
			d.advancePiece(&m.pieces[i], m.zone, pieceRadius[i], petRebuildAfter-previous)
			m.pieces[i].rest = m.pieces[i].at
		}
	}

	k := min(1, (m.age-petRebuildAfter)/petRebuildDuration)
	for i := range m.pieces {
		t := min(1, max(0, (k-.035*float64(i))/(1-.035*float64(i))))
		ease := t * t * (3 - 2*t)
		p := &m.pieces[i]
		end := packedOffsets[i]
		p.at = vector{p.rest.x + (end.x-p.rest.x)*ease, p.rest.y + (end.y-p.rest.y)*ease - math.Sin(t*math.Pi)*(21+float64(i)*2.3)}
	}
	if k >= 1 {
		m.broken = false
		d.emitSound(0, soundRebuild)
		d.happy, d.rest = 1.3, 1.6
		d.burst(0, -58, 14, [4]uint32{0xf4fbff, 0xc1efff, 0xdce8ff, 0xe1fbf1})
	}
	return true
}

func (d *decorations) advancePiece(p *snowPiece, zone sceneZone, r, dt float64) {
	const gravity = 680.0
	v := d.pos[0]
	p.at.x += p.vel.x * dt
	p.at.y += p.vel.y*dt + .5*gravity*dt*dt
	p.vel.y += gravity * dt
	p.angle += p.spin * dt
	lo, hi := zone.x-v.x+r, zone.x+zone.w-v.x-r
	if p.at.x < lo || p.at.x > hi {
		p.at.x = max(lo, min(hi, p.at.x))
		p.vel.x *= -.36
	}
	if p.at.y >= -r && p.vel.y > 0 {
		p.at.y = -r
		if p.vel.y > 55 {
			p.vel.y *= -.34
		} else {
			p.vel.y = 0
		}
		p.vel.x *= math.Exp(-4.0 * dt)
		p.spin *= math.Exp(-5.5 * dt)
	} else {
		p.vel.x *= math.Exp(-.64 * dt)
	}
}

func (d *decorations) heldFloorImpact(before, aim vector, zone sceneZone, vx, vy float64) {
	floor := zone.y + zone.h - 8
	if d.zoneFor(before) != zone {
		d.heldLift = 0
		d.touchingFloor = aim.y >= floor
		return
	}
	lift := floor - d.pos[0].y
	if lift > 4 {
		d.heldLift = max(d.heldLift, lift)
		d.touchingFloor = false
		return
	}
	if aim.y < floor || d.touchingFloor || before.y >= floor-1 || vy <= 0 {
		return
	}
	d.touchingFloor = true
	enoughHeight := d.heldLift >= max(32, fallLimit(d.config)*.31)
	enoughSpeed := vy >= 335+1.50*float64(d.config.ImpactLimit)
	if d.config.PetBreak && enoughHeight && enoughSpeed {
		d.held = -1
		d.drag = false
		d.savePosition(0, d.pos[0])
		d.breakPet(zone, vector{vx, vy})
		return
	}
	if vy > 110 {
		d.softLanding(vector{vx, vy}, false)
	}
}

func (d *decorations) breakPet(zone sceneZone, impact vector) {
	d.emitSound(0, soundBreak)
	speed := min(1.28, max(.78, impact.y/760))
	d.motion = petMotion{zone: zone, broken: true}
	for i, off := range packedOffsets {
		vx := [...]float64{-83, 113, -137, 155, 184}[i] + max(-205, min(205, impact.x))*.42
		vy := [...]float64{-188, -244, -286, -322, -239}[i] * speed
		d.motion.pieces[i] = snowPiece{at: off, vel: vector{vx, vy}, spin: vx * .032}
	}
	d.vel, d.hop, d.hopSpeed, d.happy, d.landing = 0, 0, 0, 0, 0
	d.burst(0, -3, 20, [4]uint32{0xe0f2ff, 0xffffff, 0xc7e6ef, 0xb7d7e2})
}

func (d *decorations) softLanding(impact vector, bounce bool) {
	d.emitSound(0, soundLanding)
	d.landing = .78
	d.landingLean = max(-9, min(9, impact.x*.053))
	d.rest, d.happy = 1.10, 0
	d.compression = max(d.compression, min(6, 1+impact.y*.010))
	d.compressionSpeed += min(94, impact.y*.23)
	if bounce {
		d.hop, d.hopSpeed = .5, min(72, impact.y*.15)
	}
	d.burst(0, -2, min(13, 4+int(impact.y/60)), [4]uint32{0xe0f2ff, 0xffffff, 0xc7e6ef, 0xb7d7e2})
}
