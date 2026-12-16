package main

import (
	"encoding/json"
	"os"
	"slices"
	"testing"
)

func TestWallpaperImagesAnimate(t *testing.T) {
	names := [...]string{"new-year", "aurora", "village", "forest", "dawn", "park", "tram", "harbor", "cabin", "bridge"}
	if len(names) != len(winterThemes) {
		t.Fatal("wallpaper catalog and theme palettes disagree")
	}
	for scene, name := range names {
		t.Run(name, func(t *testing.T) {
			data, err := os.ReadFile("assets/" + name + ".jpg")
			if err != nil {
				t.Fatal(err)
			}
			for fit := 0; fit < 3; fit++ {
				const w, h = 320, 196
				image, err := makeWallpaperImage(data, w, h, fit, scene)
				if err != nil {
					t.Fatal(err)
				}
				still, live, moved, snow := make([]uint32, w*h), make([]uint32, w*h), make([]uint32, w*h), make([]uint32, w*h)
				image.still(still)
				phase := wallpaperMotion{t: 15.7}
				image.render(live, phase, 100, false, 0)
				if slices.Equal(still, live) {
					t.Fatalf("fit %d: no animated image motion", fit)
				}
				phase.mx, phase.my = 1, -1
				image.render(moved, phase, 100, false, 0)
				if slices.Equal(live, moved) {
					t.Fatalf("fit %d: image didn't respond to pointer", fit)
				}
				image.render(snow, phase, 100, true, 0)
				if slices.Equal(moved, snow) {
					t.Fatalf("fit %d: no snow layer", fit)
				}
				for _, pixel := range snow {
					if pixel>>24 != 255 {
						t.Fatalf("fit %d: transparent edge in wallpaper", fit)
					}
				}
			}
		})
	}
}

func TestLiveWallpaperSettingsMigration(t *testing.T) {
	cfg := defaults
	if err := json.Unmarshal([]byte(`{"Wallpaper":5,"Fit":1}`), &cfg); err != nil {
		t.Fatal(err)
	}
	cfg.normalize()
	if cfg.Wallpaper != 5 || cfg.Fit != 1 || !cfg.LiveWallpaper || !cfg.WallpaperCursor || !cfg.WallpaperSnow {
		t.Fatalf("old theme or live-wallpaper defaults not retained: %+v", cfg)
	}
	if err := json.Unmarshal([]byte(`{"Wallpaper":9,"WallpaperMotion":126,"LiveWallpaper":false,"WallpaperSnow":false}`), &cfg); err != nil {
		t.Fatal(err)
	}
	cfg.normalize()
	if cfg.Wallpaper != 9 || cfg.WallpaperMotion != 100 || cfg.LiveWallpaper || cfg.WallpaperSnow {
		t.Fatalf("new theme and controls not retained: %+v", cfg)
	}
}
