package main

import (
	"math"
	"slices"
	"testing"
)

func TestSelectedDecorationKeepsPriority(t *testing.T) {
	s := defaults
	s.PetGravity, s.Patrol = false, false
	s.Positions[petActor] = placement{X: 510, Y: 710, Set: true}
	s.Positions[treeActor] = s.Positions[petActor]
	d := newDecorations()
	d.apply(s, 1300, 860)
	v := d.pos[petActor]
	if d.pick(vector{v.x, v.y - 53}) != treeActor {
		t.Fatal("tree should initially be drawn in front at overlap")
	}
	d.press(petActor, vector{v.x, v.y - 42})
	d.move(vector{v.x + 13, v.y - 42})
	d.release()
	if d.config.frontActor() != petActor || !d.dirty {
		t.Fatal("drag failed to raise pet")
	}
	d.tick(.083, vector{}, false, false, false)
	if d.pick(vector{v.x + 13, v.y - 39}) != petActor {
		t.Fatal("pet did not stay in front")
	}
	d.press(treeActor, v)
	d.release()
	if d.config.frontActor() != treeActor {
		t.Fatal("selecting tree should now raise tree")
	}
}

func TestLayerSettingsMigration(t *testing.T) {
	bad := [actorCount]int{3, 3, 2, 5, 4}
	if normalizeActorOrder(bad) != defaultActorOrder {
		t.Fatal("invalid order accepted")
	}
	s := defaults
	if !s.bringForward(petActor) || s.ActorOrder[actorCount-1] != petActor {
		t.Fatal("valid order cannot be changed")
	}
	s.normalize()
	if s.frontActor() != petActor {
		t.Fatal("saving after selection must preserve the order")
	}
}

func TestSweepIsContinuousAcrossAudioBuffers(t *testing.T) {
	const tone = 0
	const volume = .62
	whole := make([]int16, sweepRate)
	blocks := make([]int16, len(whole))
	var a, b sweepVoice
	a.render(whole, volume, tone)
	for i := 0; i < len(blocks); i += 441 {
		b.render(blocks[i:i+441], volume, tone)
	}
	if !slices.Equal(whole, blocks) {
		t.Fatal("sound changed at a buffer boundary")
	}
	var minEnergy, maxEnergy float64
	minEnergy = math.Inf(1)
	for offset := 4410; offset < len(blocks); offset += 441 {
		var e float64
		for _, v := range blocks[offset : offset+441] {
			x := float64(v)
			e += x * x
		}
		e /= 441
		minEnergy, maxEnergy = min(minEnergy, e), max(maxEnergy, e)
	}
	if minEnergy < 200_000 || maxEnergy > minEnergy*4.8 {
		t.Fatal("audio has excessive gaps or bursts", minEnergy, maxEnergy)
	}
	tail := make([]int16, sweepRate/2)
	b.render(tail, 0, tone)
	for _, v := range tail[len(tail)-441:] {
		if v > 1 || v < -1 {
			t.Fatal("audio failed to fade to silence")
		}
	}
	if sweepGain(100, true, false, true, .025, .24) <= 0 || sweepGain(100, true, false, true, .21, .24) != 0 ||
		sweepGain(100, true, false, false, 0, .24) != 0 || sweepGain(0, true, true, true, 0, 1) != 0 {
		t.Fatal("incorrect brush gate")
	}
}

func TestFestivalRocketsAndStars(t *testing.T) {
	var f festival
	f.launch(1300, 760, 83)
	if len(f.rockets) < 3 {
		t.Fatal("no rockets")
	}
	burst, star := false, false
	for range 520 {
		f.tick(.025, 1300, 760, true, 83)
		burst = burst || len(f.sparks) > 0
		star = star || f.star.remaining > 0
	}
	if !burst || !star || len(f.rockets) != 0 || len(f.sparks) != 0 {
		t.Fatal("holiday effects did not start and finish", burst, star, len(f.rockets), len(f.sparks))
	}
	f.tick(.01, 1300, 760, false, 83)
	if f.star.remaining != 0 {
		t.Fatal("shooting stars did not switch off")
	}
}

func TestSweptSnowflakeCollisionUsesFirstSurface(t *testing.T) {
	edges := [actorCount]ledge{{left: 22, right: 29, y: 20}, {left: 5, right: 9, y: 5}}
	got, ok := firstCollision(edges, 0, 0, 36, 30)
	if !ok || got != 5 {
		t.Fatal("wrong first intersected surface", got, ok)
	}
	if _, ok := firstCollision(edges, 0, 30, 36, 0); ok {
		t.Fatal("an ascending flake should not rebound")
	}
}

func TestSpringStiffnessIndependentOfFrameRate(t *testing.T) {
	a, b, va, vb := 0.0, 0.0, 4.0, 4.0
	for range 15 {
		springStep(&a, &va, 1, 12, .47, 1.0/30)
	}
	for range 30 {
		springStep(&b, &vb, 1, 12, .47, 1.0/60)
	}
	if math.Abs(a-b) > 1e-10 || math.Abs(va-vb) > 1e-10 {
		t.Fatal("different response at 30 and 60 fps")
	}
}

func TestDecorationsLeaveNoCastShadow(t *testing.T) {
	d := newDecorations()
	d.apply(defaults, 1200, 800)
	const w, h, foot = 310, 345, 295
	for i := 0; i < actorCount; i++ {
		pixels := make([]uint32, w*h)
		d.paintActor(sprite{pixels, w, h, 1}, i, w/2, foot)
		if !hasVisiblePixels(pixels[:foot*w]) {
			t.Fatalf("nothing drawn for actor %d", i)
		}
		if hasVisiblePixels(pixels[(foot+3)*w:]) {
			t.Fatalf("feet cast a shadow for actor %d", i)
		}
	}
}

func TestHeldSnowmanShattersBeforeButtonRelease(t *testing.T) {
	s := defaults
	s.Patrol = false
	d := newDecorations()
	d.apply(s, 1140, 730)
	p := d.pos[0]
	d.press(0, p)
	d.dragTo(vector{p.x, p.y - 278}, .033)
	d.dragTo(vector{p.x + 17, 722}, .033)
	if !d.motion.broken || d.held >= 0 {
		t.Fatal("hard held impact should shatter before mouse up")
	}
	v := d.motion.pieces[1].vel
	if v.y >= 0 || d.pos[0].y != 722 {
		t.Fatal("held impact failed to scatter from floor", v)
	}
	for range 160 {
		d.tick(.02, vector{}, false, true, false)
	}
	if d.motion.broken || d.held >= 0 {
		t.Fatal("released pieces failed to rebuild while mouse was held")
	}
}

func TestHeldGentleTouchAndSmallDropStayIntact(t *testing.T) {
	s := defaults
	s.Patrol = false
	d := newDecorations()
	d.apply(s, 1140, 730)
	p := d.pos[0]
	d.press(0, p)
	d.dragTo(vector{p.x, p.y - 90}, .03)
	for y := p.y - 85; y <= 730; y += 5 {
		d.dragTo(vector{p.x, y}, .05)
	}
	if d.motion.broken || d.held != 0 {
		t.Fatal("gentle motion must keep the figure in hand")
	}
	d.dragTo(vector{p.x, 662}, .04)
	d.release()
	sawLanding := false
	for range 90 {
		d.tick(.02, vector{}, false, false, false)
		if d.motion.broken || d.shiver != 0 {
			t.Fatal("small fall must not break or trigger a wind shiver")
		}
		if d.landing > 0 && d.compression > 0 {
			sawLanding = true
		}
	}
	if !sawLanding || d.landing != 0 || d.pos[0].y != 722 {
		t.Fatal("no soft landing and recovery")
	}
}

func TestSceneSoundVarietyAndSoftEdges(t *testing.T) {
	var previous []int16
	for i := sceneSound(0); i < soundCount; i++ {
		clip := synthSceneSound(i, 0)
		if len(clip) < 5000 || clip[0] != 0 || math.Abs(float64(clip[len(clip)-1])) > 25 {
			t.Fatal("invalid envelope for effect", i)
		}
		if slices.Equal(previous, clip) {
			t.Fatal("independent scene effects have the same sound", i)
		}
		var power float64
		for _, s := range clip {
			x := float64(s)
			power += x * x
			if math.Abs(x) > 14500 {
				t.Fatal("effect may clip", i)
			}
		}
		if power/float64(len(clip)) < 10_000 {
			t.Fatal("effect is silent", i)
		}
		previous = clip
	}
}
