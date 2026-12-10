package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

type fakeWallpaper struct {
	journal              string
	original, restored   wallpaperBackup
	applyErr, restoreErr error
	applies, restores    int
}

func (w *fakeWallpaper) snapshot() (wallpaperBackup, error) { return w.original, nil }
func (w *fakeWallpaper) applyHoliday(path string) error {
	w.applies++
	if _, err := os.Stat(w.journal); err != nil {
		return err
	}
	if _, err := os.Stat(path); err != nil {
		return err
	}
	return w.applyErr
}
func (w *fakeWallpaper) restore(v wallpaperBackup) error {
	w.restores++
	w.restored = v
	return w.restoreErr
}

func TestWallpaperJournalAndRetry(t *testing.T) {
	base := t.TempDir()
	journal, image := filepath.Join(base, "backup.json"), filepath.Join(base, "wallpaper.jpg")
	w := &fakeWallpaper{journal: journal, original: wallpaperBackup{
		Version: 1, Position: 4, Color: 0x223344, Status: 3, Options: 1, Interval: 60_000,
		Monitors:  []wallpaperMonitor{{"monitor1", "winter.png"}, {"monitor2", "summer.png"}},
		Slideshow: []string{"folder-with-images"},
	}}
	on, err := beginHoliday(journal, image, []byte("wallpaper"), w)
	if err != nil || !on || w.applies != 1 {
		t.Fatalf("enable: %t %v", on, err)
	}
	if on, err = beginHoliday(journal, image, []byte("second"), w); !on || err == nil || w.applies != 1 {
		t.Fatalf("pending journal overwritten: %t %v", on, err)
	}
	w.restoreErr = errors.New("Windows temporarily unavailable")
	if err = finishHoliday(journal, w); err == nil {
		t.Fatal("expected restore failure")
	}
	if _, err = os.Stat(journal); err != nil {
		t.Fatal("lost original backup", err)
	}
	w.restoreErr = nil
	if err = finishHoliday(journal, w); err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(w.original, w.restored) {
		t.Fatal("changed original settings")
	}
	if _, err = os.Stat(journal); !os.IsNotExist(err) {
		t.Fatal("journal remains after restore", err)
	}
}

func TestWallpaperRollback(t *testing.T) {
	base := t.TempDir()
	journal, image := filepath.Join(base, "backup.json"), filepath.Join(base, "wallpaper.jpg")
	w := &fakeWallpaper{journal: journal, original: wallpaperBackup{
		Version: 1, Monitors: []wallpaperMonitor{{"monitor", "old.png"}},
	}, applyErr: errors.New("fullscreen policy")}
	on, err := beginHoliday(journal, image, []byte("wallpaper"), w)
	if on || err == nil || w.restores != 1 || !reflect.DeepEqual(w.original, w.restored) {
		t.Fatalf("failed apply did not roll back cleanly: %t %v", on, err)
	}
	w.restoreErr = errors.New("temporary restore failure")
	on, err = beginHoliday(journal, image, []byte("wallpaper"), w)
	if !on || err == nil {
		t.Fatal("failed rollback must stay recoverable")
	}
	w.restoreErr = nil
	if err = finishHoliday(journal, w); err != nil {
		t.Fatal(err)
	}
}

func TestSnowBreezePushesNearbyFlakes(t *testing.T) {
	start := []flake{{x: 110, y: 100}, {x: 400, y: 400}}
	calm := snowfall{flakes: append([]flake(nil), start...)}
	windy := snowfall{flakes: append([]flake(nil), start...)}
	regular := calm.step(.09, 500, 500, 2, presets[1], snowBreeze{})
	affected := windy.step(.09, 500, 500, 2, presets[1], snowBreeze{100, 100, 100, 1000, true})
	if affected[0].x <= regular[0].x || affected[1] != regular[1] {
		t.Fatal("incorrect cursor influence", affected, regular)
	}
}

func TestClickAndGifts(t *testing.T) {
	d := newDecorations()
	d.apply(defaults, 1200, 800)
	p := d.pos[petActor]
	d.press(petActor, vector{p.x, p.y - 79})
	d.release()
	if d.hopSpeed <= 0 || d.happy <= 0 {
		t.Fatal("pet should jump and smile")
	}
	d.tick(.08, vector{p.x + 42, p.y - 67}, true, false, false)
	if d.hop < 9 || d.eye <= 0 {
		t.Fatal("pet should be airborne and looking to the right")
	}
	d.secondary(petActor, vector{p.x + 80, p.y - 25})
	if d.snowball.life <= 0 {
		t.Fatal("pet did not throw its snowball")
	}
	d.press(treeActor, d.pos[treeActor])
	d.release()
	if d.config.Lights {
		t.Fatal("tree lights should switch off")
	}
	d.secondary(treeActor, d.pos[treeActor])
	if !d.config.Lights || d.config.LightStyle != 1 {
		t.Fatal("palette shortcut did not work")
	}
	d.press(giftActor, d.pos[giftActor])
	d.release()
	d.tick(.10, vector{}, false, false, false)
	if !d.open[0] || d.lid[0] <= 0 || d.lid[0] >= 1 || len(d.sparks[giftActor]) != defaults.Confetti/2+1 {
		t.Fatal("gift did not animate opening")
	}
}
func TestSnowCollisionsAndDrifts(t *testing.T) {
	cfg := defaults
	cfg.Wind = 50
	cfg.Melt = 0
	cfg.Turbulence = 0
	cfg.Speed = 95
	s := snowfall{flakes: []flake{{x: 90, y: 111, depth: .8}}}
	s.obstacles[0] = ledge{left: 70, right: 110, y: 113}
	s.stepOn(.05, 240, 250, 1, cfg, snowBreeze{}, [2]ledge{})
	if s.flakes[0].pushY >= 0 || s.flakes[0].y >= 113 {
		t.Fatal("flake failed to bounce", s.flakes[0])
	}
	s.flakes[0] = flake{x: 90, y: 208, depth: .8}
	edges := [2]ledge{{left: 0, right: 240, y: 213}}
	s.stepOn(.08, 240, 250, 1, cfg, snowBreeze{}, edges)
	initial := s.banks[0].level(92)
	if initial < .5 {
		t.Fatal("snow did not accumulate", initial)
	}
	s.stepOn(.095, 240, 250, 0, cfg, snowBreeze{x: 92, y: 211, radius: 76, strength: 2500, active: true}, edges)
	if s.banks[0].level(92) >= initial || len(s.spray) == 0 {
		t.Fatal("gust failed to disturb snow")
	}
	s.stepOn(.016, 240, 250, 1, cfg, snowBreeze{}, [2]ledge{{left: 0, right: 240, y: 213, owner: 7}})
	if s.banks[0].level(92) > 0 {
		t.Fatal("old drift copied to new ledge")
	}
}

func TestDragActorsInTwoDimensions(t *testing.T) {
	d := newDecorations()
	config := defaults
	config.PetGravity = false
	d.apply(config, 1400, 900)
	for _, actor := range []int{treeActor, petActor, giftActor} {
		at := d.pos[actor]
		d.press(actor, at)
		d.move(vector{at.x - 300, at.y - 300})
		d.release()
		if d.pos[actor].x != at.x-300 || d.pos[actor].y != at.y-300 || !d.config.Positions[actor].Set {
			t.Fatal("movement in two dimensions was not saved", actor, d.pos[actor], d.config.Positions[actor])
		}
	}
	if !d.config.Lights || d.open[0] {
		t.Fatal("drag should not toggle objects")
	}
	p := d.config.Positions[treeActor]
	d.apply(d.config, 1480, 990)
	b := d.pos[treeActor]
	if b.x != float64(p.X)*1.48 || b.y != float64(p.Y)*.99 {
		t.Fatal("position did not scale", b, p)
	}
}
func TestProfileLifecycle(t *testing.T) {
	dir := t.TempDir()
	s := defaults
	s.Objects[2] = -360
	s.Positions[0] = placement{X: 420, Y: 220, Set: true, Display: "left"}
	s.Wallpaper = 2
	p, err := newProfile(dir, "  Моя зима  ", s, nil)
	if err != nil {
		t.Fatal(err)
	}
	loaded, err := listProfiles(dir)
	if err != nil || len(loaded) != 1 || loaded[0].Name != "Моя зима" || loaded[0].Settings != s {
		t.Fatal(loaded, err)
	}
	if _, err = newProfile(dir, "моя зима", s, loaded); err == nil {
		t.Fatal("duplicate name accepted")
	}
	p.Settings.Density = 174
	if err = saveProfile(dir, p); err != nil {
		t.Fatal(err)
	}
	loaded, err = listProfiles(dir)
	if err != nil || len(loaded) != 1 || loaded[0].Settings.Density != 100 || loaded[0].Settings.Objects[2] != -360 {
		t.Fatal(loaded, err)
	}
	if err = removeProfile(dir, p); err != nil {
		t.Fatal(err)
	}
	loaded, err = listProfiles(dir)
	if len(loaded) != 0 || err != nil {
		t.Fatal(loaded, err)
	}
}

func TestOldSettingsKeepNewDefaults(t *testing.T) {
	dir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", dir)
	t.Setenv("APPDATA", dir)
	path, err := configPath()
	if err != nil {
		t.Fatal(err)
	}
	if err = os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(path, []byte(`{"Density":18,"Interactive":false,"Caps":false}`), 0600); err != nil {
		t.Fatal(err)
	}
	s, err := loadSettings()
	if err != nil || s.Density != 18 || s.Interactive || s.Caps || !s.Snowman || s.Push != defaults.Push || s.Wallpaper != defaults.Wallpaper {
		t.Fatal("migration lost state or defaults", s, err)
	}
}

func TestDeepSnowOnlyCollectsFromFlakes(t *testing.T) {
	cfg := defaults
	cfg.DeepSnow = true
	cfg.Melt = 0
	cfg.Wind = 50
	edges := [2]ledge{{left: 0, right: 600, y: 360}}
	var s snowfall
	for range 1600 {
		s.stepOn(.05, 600, 390, 0, cfg, snowBreeze{}, edges)
	}
	if h := s.banks[0].level(120); h != 0 {
		t.Fatal("snow grew without flakes", h)
	}
	s.flakes = []flake{{x: 120, y: 359, depth: .9}}
	s.stepOn(.05, 600, 390, 1, cfg, snowBreeze{}, edges)
	got := s.banks[0].level(120)
	if got < .9 {
		t.Fatal("snow did not settle from an actual flake", got)
	}
	s.eraser = eraseStroke{vector{90, 358}, vector{150, 358}, 23, true}
	s.stepOn(.04, 600, 390, 0, cfg, snowBreeze{}, edges)
	if s.banks[0].level(120) > .01 || s.cleaned <= 0 {
		t.Fatal("eraser did not clear settled snow")
	}
	cfg.CollectSnow = false
	s.stepOn(.04, 600, 390, 1, cfg, snowBreeze{}, edges)
	if len(s.banks[0].height) != 0 {
		t.Fatal("settling did not switch off")
	}
}

func TestFogCanBeWipedAndTurnedOff(t *testing.T) {
	cfg := defaults
	cfg.Fog = true
	cfg.FogAmount = 90
	var c condensation
	const w, h = 360, 270
	for range 200 {
		c.tick(.05, w, h, cfg, eraseStroke{})
	}
	buf := make([]uint32, w*h)
	c.draw(buf, 0xd7eef5, false)
	at := 126*w + 180
	before := buf[at] >> 24
	if before < 45 || before >= 245 {
		t.Fatal("fog should be visible and translucent", before)
	}
	c.tick(.04, w, h, cfg, eraseStroke{from: vector{90, 126}, to: vector{234, 126}, radius: 44, active: true})
	c.draw(buf, 0xd7eef5, false)
	if buf[at]>>24 > 10 {
		t.Fatal("wiped glass did not clear")
	}
	for range 180 {
		c.tick(.05, w, h, cfg, eraseStroke{})
	}
	c.draw(buf, 0xd7eef5, false)
	if buf[at]>>24 < before-8 {
		t.Fatal("fog didn't return")
	}
	cfg.Fog = false
	c.tick(.04, w, h, cfg, eraseStroke{})
	c.draw(buf, 0xd7eef5, false)
	if hasVisiblePixels(buf) {
		t.Fatal("fog was visible after disabling it")
	}
}

func TestPetWalksAcrossEntireMonitor(t *testing.T) {
	d := newDecorations()
	cfg := defaults
	cfg.WalkSpeed = 100
	const w, h = 1460, 870
	d.apply(cfg, w, h)
	lo, hi := d.pos[0].x, d.pos[0].x
	for range 1800 {
		d.tick(.04, vector{}, false, false, false)
		lo, hi = min(lo, d.pos[0].x), max(hi, d.pos[0].x)
	}
	if lo > 54 || hi < w-54 {
		t.Fatal("path didn't reach both edges", lo, hi)
	}
}

func TestTallDropBreaksAndThenReassembles(t *testing.T) {
	d := newDecorations()
	cfg := defaults
	cfg.Patrol = false
	d.apply(cfg, 1300, 920)
	p := d.pos[0]
	d.press(0, p)
	d.dragTo(vector{p.x - 105, p.y - 430}, .1)
	d.release()
	if !d.motion.falling || d.pos[0].y >= p.y {
		t.Fatal("released above ground without a fall")
	}
	broken := false
	const dt = .02
	for n := 0; n < 210; n++ {
		d.tick(dt, vector{}, false, false, false)
		broken = broken || d.motion.broken
	}
	if !broken || d.motion.broken || d.motion.falling || d.pos[0].y != 912 {
		t.Fatal("fragment/rebuild sequence failed", broken, d.motion, d.pos[0])
	}
	cfg = d.config
	cfg.PetBreak = false
	d.apply(cfg, 1300, 920)
	p = d.pos[0]
	d.press(0, p)
	d.move(vector{p.x, p.y - 390})
	d.release()
	for range 130 {
		d.tick(.02, vector{}, false, false, false)
		if d.motion.broken {
			t.Fatal("disabled breakage must be respected")
		}
	}
}

func TestDragMigratesBetweenMonitors(t *testing.T) {
	d := newDecorations()
	cfg := defaults
	cfg.PetGravity = false
	zones := []sceneZone{{name: "main", w: 1380, h: 820}, {name: "left", x: -1210, y: 155, w: 1200, h: 760}}
	d.applyZones(cfg, zones)
	p := d.pos[treeActor]
	d.press(treeActor, p)
	d.move(vector{-800, 440})
	d.release()
	v := d.config.Positions[treeActor]
	if v.Display != "left" || !v.Set || d.pos[treeActor].x >= 0 {
		t.Fatal("tree did not move to the left monitor", v)
	}
	other := newDecorations()
	other.applyZones(d.config, zones)
	if diff := other.pos[treeActor].x - d.pos[treeActor].x; diff > 2 || diff < -2 {
		t.Fatal("monitor position did not round-trip")
	}
}

func TestWindowMaskMakesOnlyCoveredPixelsInvisible(t *testing.T) {
	pixels := make([]uint32, 8*8)
	for i := range pixels {
		pixels[i] = 0xff9edfff
	}
	maskPixels(pixels, 8, 8, -3, -2, 4, 8)
	if pixels[7*8+3] != 0 || pixels[7*8+4] == 0 || !hasVisiblePixels(pixels) {
		t.Fatal("partial window clipping failed")
	}
	maskPixels(pixels, 8, 8, 4, 0, 10, 8)
	if hasVisiblePixels(pixels) {
		t.Fatal("two overlapping windows should hide the object")
	}
}
