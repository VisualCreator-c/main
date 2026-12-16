package main

import (
	"math"
	"math/rand"
	"slices"
)

const actorCount = 5
const (
	petActor  = 0
	treeActor = 1
	giftActor = 2
)

type sparkle struct {
	x, y, dx, dy, life float64
	color              uint32
}

type decorations struct {
	config                                                                  settings
	zones                                                                   []sceneZone
	pos, home                                                               [actorCount]vector
	clock                                                                   float64
	pointer                                                                 vector
	hover, held                                                             int
	pressAt, holdAt, dragVelocity                                           vector
	drag                                                                    bool
	dirty                                                                   bool
	face, eye, eyeY, vel, hop, hopSpeed, blink, blinkClock                  float64
	happy, curious, shiver, rest, walkTimer, walkTarget                     float64
	treeSway, treeSpeed                                                     float64
	open                                                                    [3]bool
	lid                                                                     [3]float64
	sparks                                                                  [actorCount][]sparkle
	snowball                                                                sparkle
	nextThrow                                                               float64
	motion                                                                  petMotion
	routeDirection                                                          float64
	routeWait, curiousCooldown                                              float64
	lidSpeed, rewardAge                                                     [3]float64
	rewardKind                                                              [3]int
	gait, lean, leanSpeed, scarf, scarfSpeed, compression, compressionSpeed float64
	lastDragAim                                                             vector
	heldLift, lastDragStep                                                  float64
	touchingFloor                                                           bool
	landing, landingLean                                                    float64
	events                                                                  []soundEvent
}

func newDecorations() decorations {
	return decorations{config: defaults, held: -1, hover: -1, face: 1, blinkClock: 1.8, rest: 1.4, routeDirection: -1}
}

func (d *decorations) apply(s settings, w, h float64) {
	d.applyZones(s, []sceneZone{{w: w, h: h}})
}

func (d *decorations) applyZones(s settings, zones []sceneZone) {
	resized := !slices.Equal(d.zones, zones)
	if resized {
		d.zones = slices.Clone(zones)
	}
	for i := range d.pos {
		if resized || d.config.Positions[i] != s.Positions[i] || d.config.Objects[i] != s.Objects[i] {
			d.home[i] = d.homeFor(i, s)
			d.pos[i] = d.home[i]
			if i == petActor {
				d.motion = petMotion{}
			}
		}
	}
	d.config = s
	if d.held >= 0 && !d.enabled(d.held) {
		d.cancelDrag()
	}
}

func (d *decorations) enabled(i int) bool {
	return d.config.actorEnabled(i)
}

func (d *decorations) cancelDrag() {
	if d.held >= 0 {
		d.pos[d.held] = d.holdAt
	}
	d.held, d.hover = -1, -1
	d.drag = false
}

func (d *decorations) hit(p vector) int {
	for k := actorCount - 1; k >= 0; k-- {
		i := d.config.ActorOrder[k]
		if !d.enabled(i) {
			continue
		}
		base := d.pos[i]
		x, y := math.Abs(base.x-p.x), base.y-p.y
		switch i {
		case petActor:
			y -= d.hop
			if x < 46 && y >= -5 && y <= 137 {
				return i
			}
		case treeActor:
			half := min(87, max(12, (206-y)*.57))
			if x <= half && y >= -10 && y <= 209 {
				return i
			}
		default:
			b := giftArt[i-giftActor]
			if x <= b.w/2+8 && y >= -2 && y <= b.h+43 {
				return i
			}
		}
	}
	return -1
}

func (d *decorations) press(i int, p vector) {
	if len(d.zones) == 0 || !d.enabled(i) || d.held >= 0 || (i == petActor && d.motion.broken) {
		return
	}
	if d.config.bringForward(i) {
		d.dirty = true
	}
	d.held, d.hover = i, i
	d.emitSound(i, soundLift)
	d.pressAt, d.holdAt = p, d.pos[i]
	d.drag = false
	d.dragVelocity = vector{}
	d.lastDragAim = d.holdAt
	d.heldLift, d.lastDragStep = 0, 1.0/30
	d.touchingFloor = false
	if i == petActor {
		d.motion = petMotion{}
		d.vel, d.hop, d.hopSpeed = 0, 0, 0
		d.happy = .75
	}
	if i == treeActor {
		d.treeSpeed += .8
	}
}

func (d *decorations) move(p vector) { d.dragTo(p, 0) }

func (d *decorations) dragTo(p vector, dt float64) {
	if d.held < 0 {
		return
	}
	dx, dy := p.x-d.pressAt.x, p.y-d.pressAt.y
	d.drag = d.drag || dx*dx+dy*dy > 20
	if !d.drag {
		return
	}
	i := d.held
	before := d.pos[i]
	aim := vector{d.holdAt.x + dx, d.holdAt.y + dy}
	zone := d.zoneFor(aim)
	after := d.clampOn(i, aim, zone)
	sampleDt := dt
	if sampleDt <= 0 {
		sampleDt = d.lastDragStep
	} else {
		d.lastDragStep = sampleDt
	}
	sampleDt = max(.006, min(.10, sampleDt))
	pointerVX, pointerVY := (aim.x-d.lastDragAim.x)/sampleDt, (aim.y-d.lastDragAim.y)/sampleDt
	d.lastDragAim = aim
	if dt > 0 {
		f := min(1, dt*18)
		d.dragVelocity.x += (max(-370, min(370, pointerVX)) - d.dragVelocity.x) * f
		d.dragVelocity.y += (max(-440, min(440, pointerVY)) - d.dragVelocity.y) * f
	}
	d.pos[i] = after
	if i == petActor {
		d.heldFloorImpact(before, aim, zone, pointerVX, pointerVY)
	}
}

func (d *decorations) release() {
	if d.held < 0 {
		return
	}
	i := d.held
	d.held = -1
	if d.drag {
		d.drag = false
		if i == petActor {
			d.rest = 1.6
			d.happy = 1.2
			d.dropPet()
		} else {
			d.savePosition(i, d.pos[i])
		}
		return
	}
	switch i {
	case petActor:
		d.hop, d.hopSpeed, d.happy, d.rest = 1, 185, 2.7, 2.0
		d.emitSound(i, soundJump)
		d.burst(petActor, -106, 9, [4]uint32{0xffa2b9, 0xf8c6e5, 0xd9f8ff, 0xf6fbff})
	case treeActor:
		d.config.Lights = !d.config.Lights
		d.emitSound(i, soundLights)
		d.dirty = true
		d.treeSpeed += 3.1
		d.burst(treeActor, -158, 15, d.palette())
	default:
		n := i - giftActor
		if d.open[n] {
			d.open[n] = false
			d.emitSound(i, soundGiftClose)
		} else {
			d.openGift(i)
		}
	}
}

func (d *decorations) secondary(i int, p vector) {
	if !d.enabled(i) {
		return
	}
	if d.config.bringForward(i) {
		d.dirty = true
	}
	switch i {
	case petActor:
		if d.nextThrow > 0 || d.motion.falling || d.motion.broken {
			return
		}
		x, y := p.x-d.pos[i].x, p.y-(d.pos[i].y-60)
		if math.Abs(x) < 25 {
			x = d.face * 97
		}
		x = math.Copysign(max(50, math.Abs(x)), x)
		d.face = math.Copysign(1, x)
		d.happy, d.rest, d.nextThrow = 1.5, 1.9, .7
		d.emitSound(i, soundThrow)
		d.snowball = sparkle{d.face * 31, -61, math.Copysign(165, x), max(-190, min(-84, y*2.4)), 1.00, 0xe8fbff}
	case treeActor:
		d.config.LightStyle = (d.config.LightStyle + 1) % 3
		d.emitSound(i, soundLights)
		d.config.Lights = true
		d.dirty = true
		d.treeSpeed -= 2.3
		d.burst(treeActor, -148, 13, d.palette())
	default:
		d.openGift(i)
	}
}

func (d *decorations) tick(dt float64, p vector, pointerOK, held, gust bool) {
	dt = min(.10, max(0, dt))
	d.clock += dt
	d.pointer, d.hover = p, -1
	if pointerOK {
		d.hover = d.hit(p)
	}
	if d.held >= 0 {
		if held {
			if pointerOK {
				d.dragTo(p, dt)
			}
		} else {
			d.release()
		}
	}
	d.updatePet(dt, p, pointerOK, gust)
	d.landing = max(0, d.landing-dt)
	d.gait = math.Mod(d.gait+math.Abs(d.vel)*dt*.175, 2*math.Pi)
	lean := d.vel*.058 + d.landingLean*min(1, d.landing/.43)
	if d.held == petActor {
		lean = d.dragVelocity.x * .035
	}
	if d.motion.falling {
		lean = d.motion.velocity.x * .032
	}
	springStep(&d.lean, &d.leanSpeed, max(-11, min(11, lean)), 12, .59, dt)
	scarf := float64(d.config.Wind-50)*.12 + d.vel*.10
	if d.shiver > 0 {
		scarf += 7 * math.Sin(d.clock*18)
	}
	springStep(&d.scarf, &d.scarfSpeed, scarf, 11, .44, dt)
	springStep(&d.compression, &d.compressionSpeed, 0, 20, .46, dt)
	for i := range d.open {
		target := 0.0
		if d.open[i] {
			target = 1
		}
		springStep(&d.lid[i], &d.lidSpeed[i], target, 13.7, .66, dt)
		d.rewardAge[i] = max(0, d.rewardAge[i]-dt)
	}
	treeTarget := float64(d.config.Wind-50) * .004
	if d.held == treeActor {
		treeTarget -= d.dragVelocity.x * .0021
	}
	if gust && pointerOK {
		p := d.pos[treeActor]
		if math.Hypot(p.x-d.pointer.x, p.y-90-d.pointer.y) < 105 {
			treeTarget += math.Copysign(.58, p.x-d.pointer.x)
		}
	}
	springStep(&d.treeSway, &d.treeSpeed, treeTarget, 5.8, .43, dt)
	for i := range d.sparks {
		keep := d.sparks[i][:0]
		if len(d.sparks[i]) == 0 {
			continue
		}
		base := d.pos[i]
		zone := d.zoneFor(base)
		floor := zone.y + zone.h - base.y - 2
		for _, s := range d.sparks[i] {
			s.life -= dt
			if s.life <= 0 {
				continue
			}
			s.x += s.dx * dt
			s.y += s.dy*dt + .5*165*dt*dt
			s.dx *= math.Exp(-1.1 * dt)
			s.dy += 165 * dt
			if s.y > floor && s.dy > 0 {
				s.y = floor
				s.dy *= -.31
				s.dx *= .64
			}
			keep = append(keep, s)
		}
		d.sparks[i] = keep
	}
	if d.snowball.life > 0 {
		b := &d.snowball
		b.x += b.dx * dt
		b.y += b.dy * dt
		b.dy += 330 * dt
		b.life -= dt
		if b.y > 0 || b.life <= 0 {
			d.scatter(0, b.x, b.y, 13, [4]uint32{0xf7fbff, 0xcaeafa, 0xe4ecff, 0xc1dcec})
			b.life = 0
		}
	}
}

func (d *decorations) updatePet(dt float64, p vector, ok, gust bool) {
	if !d.enabled(petActor) {
		return
	}
	v := &d.pos[petActor]
	dx, dy := p.x-v.x, p.y-(v.y-68)
	d.happy = max(0, d.happy-dt)
	d.rest = max(0, d.rest-dt)
	d.shiver = max(0, d.shiver-dt)
	d.nextThrow = max(0, d.nextThrow-dt)
	d.blinkClock -= dt
	if d.blinkClock <= 0 {
		d.blink = .13
		d.blinkClock = 2.1 + rand.Float64()*3.5
	}
	d.blink = max(0, d.blink-dt)
	near := ok && dx*dx+dy*dy < 215*215
	if near {
		d.eye += (max(-3, min(3, dx*.07)) - d.eye) * min(1, dt*9)
		d.eyeY += (max(-2, min(2, dy*.035)) - d.eyeY) * min(1, dt*8)
		if math.Abs(dx) > 19 {
			d.face = math.Copysign(1, dx)
		}
		if gust && math.Abs(dx) < 104 && math.Abs(dy) < 105 {
			d.shiver = .8
		}
	} else {
		d.eye *= math.Exp(-6 * dt)
		d.eyeY *= math.Exp(-6 * dt)
	}
	if d.simulatePet(dt) {
		return
	}
	d.routeWait = max(0, d.routeWait-dt)
	d.curiousCooldown = max(0, d.curiousCooldown-dt)
	target := v.x
	zone := d.zoneFor(*v)
	left, right := zone.x+48, zone.x+zone.w-48
	var walking bool
	if d.held != petActor && d.rest == 0 && d.config.Patrol && d.shiver == 0 && d.routeWait == 0 {
		walking = true
		if d.config.LongPatrol {
			if d.routeDirection < 0 {
				target = left
			} else {
				target = right
			}
			if math.Abs(v.x-target) < 4 {
				d.routeDirection *= -1
				d.routeWait = .62 + rand.Float64()*.70
				target = v.x
			}
		} else {
			d.walkTimer -= dt
			if d.walkTimer <= 0 {
				d.walkTimer = 2.8 + rand.Float64()*5
				d.walkTarget = d.home[0].x + (rand.Float64()*2-1)*79
			}
			target = max(d.home[0].x-135, min(d.home[0].x+135, d.walkTarget))
		}
	}
	if walking && near && d.config.Curious && math.Abs(dx) > 31 {
		if d.curiousCooldown == 0 {
			d.curious, d.curiousCooldown = 1.45, 7.3
		}
		if d.curious > 0 {
			target = v.x + dx*.46
		}
	}
	target = inFrame(target-zone.x, 45, 45, zone.w) + zone.x
	d.curious = max(0, d.curious-dt)
	pace := float64(d.config.WalkSpeed) * 1.17
	wanted := max(-pace, min(pace, (target-v.x)*3.1))
	d.vel += (wanted - d.vel) * min(1, dt*4.5)
	if d.held != petActor {
		v.x += d.vel * dt
		*v = d.clampOn(0, *v, zone)
	}
	if !near && math.Abs(d.vel) > 3 {
		d.face = math.Copysign(1, d.vel)
	}
	if d.hop > 0 || d.hopSpeed > 0 {
		d.hop += d.hopSpeed*dt - 250*dt*dt
		d.hopSpeed -= 500 * dt
		if d.hop <= 0 {
			d.compressionSpeed += min(104, math.Abs(d.hopSpeed)*.39)
			if d.landing == 0 {
				d.emitSound(0, soundLanding)
			}
			d.hop, d.hopSpeed = 0, 0
			d.burst(0, 0, 12, [4]uint32{0xcee4ed, 0xeaf9f6, 0xeeeef9, 0xb8cde7})
		}
	}
}

func (d *decorations) palette() [4]uint32 {
	switch d.config.LightStyle {
	case 1:
		return [4]uint32{0xffa35e, 0xffd58d, 0xffe9b9, 0xffbd75}
	case 2:
		return [4]uint32{0x7dd7f3, 0xbba6ff, 0x9debf6, 0xf3eeff}
	default:
		return d.config.theme().lights
	}
}

func (d *decorations) burst(i int, y float64, count int, palette [4]uint32) {
	d.scatter(i, 0, y, count, palette)
}

func (d *decorations) scatter(i int, x, y float64, count int, palette [4]uint32) {
	for n := 0; n < min(count, 84-len(d.sparks[i])); n++ {
		d.sparks[i] = append(d.sparks[i], sparkle{x + (rand.Float64()-.5)*10, y, rand.Float64()*154 - 77, -20 - rand.Float64()*108, .50 + rand.Float64()*.71, palette[n%len(palette)]})
	}
}

func (d *decorations) snowObstacles(scale float64, offset vector) [actorCount]ledge {
	var edges [actorCount]ledge
	for i, p := range d.pos {
		if !d.enabled(i) {
			continue
		}
		height := float64([...]int{124, 124, 40, 34, 45}[i])
		half := float64([...]int{13, 42, 22, 20, 24}[i])
		if i == 0 {
			if d.motion.broken {
				continue
			}
			height += d.hop
		}
		if i >= giftActor && d.lid[i-giftActor] > .55 {
			continue
		}
		edges[i] = ledge{left: int(offset.x + (p.x-half)*scale), right: int(offset.x + (p.x+half)*scale), y: int(offset.y + (p.y-height)*scale)}
	}
	return edges
}

func (d *decorations) openGift(i int) {
	d.emitSound(i, soundGiftOpen)
	n := i - giftActor
	d.open[n] = true
	d.burst(i, -32, d.config.Confetti/2+1, d.palette())
	if d.config.GiftSurprises {
		d.rewardKind[n] = (n + rand.Intn(4)) % 4
		d.rewardAge[n] = 1.82
	}
}

func (d *decorations) emitSound(actor int, kind sceneSound) {
	if len(d.events) < 16 {
		d.events = append(d.events, soundEvent{from: actor, kind: kind})
	}
}
