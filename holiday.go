package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

type wallpaperMonitor struct{ ID, Image string }
type wallpaperBackup struct {
	Version                                    int
	Position, Color, Status, Options, Interval uint32
	Monitors                                   []wallpaperMonitor
	Slideshow                                  []string
	Solid                                      bool
}

type wallpaperBackend interface {
	snapshot() (wallpaperBackup, error)
	applyHoliday(string) error
	restore(wallpaperBackup) error
}

// Store the original state before performing either of the shell mutations.
// Keep a failed rollback's backup so an explicit action or the next launch can retry.
func beginHoliday(journal, image string, wallpaper []byte, backend wallpaperBackend) (bool, error) {
	if _, err := os.Stat(journal); err == nil {
		return true, errors.New("сначала восстанови обои из предыдущего сеанса")
	} else if !os.IsNotExist(err) {
		return false, err
	}
	backup, err := backend.snapshot()
	if err != nil {
		return false, err
	}
	if err = os.MkdirAll(filepath.Dir(journal), 0700); err != nil {
		return false, err
	}
	if err = os.WriteFile(image, wallpaper, 0600); err != nil {
		return false, err
	}
	if err = writeJSON(journal, backup); err != nil {
		return false, err
	}
	err = backend.applyHoliday(image)
	if err == nil {
		return true, nil
	}
	if rollback := backend.restore(backup); rollback != nil {
		return true, errors.Join(err, fmt.Errorf("восстановление фона: %w", rollback))
	}
	if cleanup := os.Remove(journal); cleanup != nil {
		return true, errors.Join(err, cleanup)
	}
	return false, err
}

func finishHoliday(journal string, backend wallpaperBackend) error {
	data, err := os.ReadFile(journal)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	var backup wallpaperBackup
	if err = json.Unmarshal(data, &backup); err != nil {
		return fmt.Errorf("резервная копия обоев повреждена: %w", err)
	}
	if backup.Version != 1 || len(backup.Monitors) == 0 || backup.Position > 5 {
		return errors.New("резервная копия обоев повреждена")
	}
	if err = backend.restore(backup); err != nil {
		return err
	}
	return os.Remove(journal)
}
