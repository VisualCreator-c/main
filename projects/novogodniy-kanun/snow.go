package main

import (
	"encoding/json"
	"os"
	"path/filepath"
)

type settings struct {
	Density, Speed, Wind, Size                           int
	Active, Caps, All, Eco, Interactive, Decorations     bool
	Gravity, Turbulence, Push, Drift, Melt               int
	Ground, Crystals, HighFPS                            bool
	Snowman, Tree, Gifts, Lights, Patrol                 bool
	WalkSpeed, DecorSize, Confetti, LightStyle           int
	Wallpaper, Fit, WallpaperMotion                      int
	LiveWallpaper, WallpaperCursor, WallpaperSnow        bool
	Objects                                              [5]int // Legacy horizontal offsets for pre-4 configs.
	Positions                                            [5]placement
	EasyEraser, Curious, SweepAudio                      bool
	FillSpeed, EraserRadius, SweepVolume, SweepTone      int
	CollectSnow, DeepSnow, Fog, ThemeColors, FlakeBounce bool
	PetGravity, PetBreak, LongPatrol                     bool
	FogAmount, FogSpeed, ImpactLimit                     int
	ActorOrder                                           [actorCount]int
	ShootingStars, GiftSurprises, GarlandWave            bool
	SaluteSize                                           int
	SceneAudio, AmbientAudio                             bool
	SceneVolume                                          int
}

type placement struct {
	X, Y    int
	Set     bool
	Display string
}

var defaults = settings{
	Density: 54, Speed: 43, Wind: 56, Size: 52, Active: true, Caps: true, All: true,
	Interactive: true, Decorations: true, Gravity: 47, Turbulence: 41, Push: 55, Drift: 62, Melt: 19,
	Ground: true, Crystals: true, Snowman: true, Tree: true, Gifts: true, Lights: true, Patrol: true,
	WalkSpeed: 46, DecorSize: 50, Confetti: 57, Wallpaper: 1,
	LiveWallpaper: true, WallpaperMotion: 62, WallpaperCursor: true, WallpaperSnow: true,
	FillSpeed: 51, EraserRadius: 35, Curious: true, SweepAudio: true, SweepVolume: 52,
	CollectSnow: true, ThemeColors: true, FlakeBounce: true, FogAmount: 47, FogSpeed: 48,
	PetGravity: true, PetBreak: true, LongPatrol: true, ImpactLimit: 43,
	ActorOrder: defaultActorOrder, GiftSurprises: true, SaluteSize: 58, SceneAudio: true, SceneVolume: 51,
}

var presets = [...]settings{
	snowPreset(25, 27, 43, 36),
	defaults,
	snowPreset(86, 80, 80, 72),
}

func snowPreset(density, speed, wind, size int) settings {
	s := defaults
	s.Density, s.Speed, s.Wind, s.Size = density, speed, wind, size
	return s
}

func (s *settings) normalize() {
	s.All = true
	s.ActorOrder = normalizeActorOrder(s.ActorOrder)
	if s.Eco {
		s.HighFPS = false
	}
	values := [...]*int{&s.Density, &s.Speed, &s.Wind, &s.Size, &s.Gravity, &s.Turbulence, &s.Push, &s.Drift, &s.Melt, &s.WalkSpeed, &s.DecorSize, &s.Confetti, &s.FillSpeed, &s.EraserRadius, &s.SweepVolume, &s.FogAmount, &s.FogSpeed, &s.ImpactLimit, &s.SaluteSize, &s.SceneVolume, &s.WallpaperMotion}
	for _, p := range values {
		*p = clamp(*p, 0, 100)
	}
	s.Wallpaper = clamp(s.Wallpaper, 0, len(winterThemes)-1)
	s.Fit = clamp(s.Fit, 0, 2)
	s.LightStyle = clamp(s.LightStyle, 0, 2)
	s.SweepTone = clamp(s.SweepTone, 0, 1)
	for i := range s.Objects {
		s.Objects[i] = clamp(s.Objects[i], -800, 800)
		s.Positions[i].X = clamp(s.Positions[i].X, 0, 1000)
		s.Positions[i].Y = clamp(s.Positions[i].Y, 0, 1000)
	}
}

func configPath() (string, error) {
	root, err := os.UserConfigDir()
	return filepath.Join(root, "Sever", "settings.json"), err
}

func loadSettings() (settings, error) {
	s := presets[1]
	path, err := configPath()
	if err != nil {
		return s, err
	}
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return s, nil
	}
	if err != nil {
		return s, err
	}
	if err = json.Unmarshal(data, &s); err != nil {
		return presets[1], err
	}
	s.normalize()
	return s, nil
}

func saveSettings(s settings) error {
	path, err := configPath()
	if err != nil {
		return err
	}
	if err = os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return err
	}
	return writeJSON(path, s)
}

func writeJSON(path string, v any) error {
	data, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), "settings-*.tmp")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.Write(data)
	closeErr := tmp.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return replaceFile(tmp.Name(), path)
}

func clamp(v, low, high int) int { return min(high, max(low, v)) }

func mix(a, b uint32, f float64) uint32 {
	var c uint32
	for _, shift := range [...]uint{0, 8, 16} {
		x, y := float64((a>>shift)&255), float64((b>>shift)&255)
		c |= uint32(x+(y-x)*f) << shift
	}
	return c
}
