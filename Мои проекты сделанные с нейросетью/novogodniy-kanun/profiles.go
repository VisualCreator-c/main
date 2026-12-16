package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

const profileLimit = 48
const profileBytes = 16 * 1024

type profile struct {
	Version  int
	Name     string
	Settings settings
	id       string
}

func profileDir() (string, error) {
	path, err := configPath()
	return filepath.Join(filepath.Dir(path), "profiles"), err
}

func validProfileID(id string) bool {
	if len(id) != 24 {
		return false
	}
	_, err := hex.DecodeString(id)
	return err == nil
}

func cleanProfileName(name string) (string, error) {
	name = strings.TrimSpace(name)
	if n := utf8.RuneCountInString(name); n < 1 || n > 32 {
		return "", errors.New("название должно содержать от 1 до 32 символов")
	}
	for _, r := range name {
		if unicode.IsControl(r) {
			return "", errors.New("убери управляющие символы из названия")
		}
	}
	return name, nil
}

func listProfiles(dir string) ([]profile, error) {
	files, err := os.ReadDir(dir)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var result []profile
	var skipped int
	for _, entry := range files {
		id := strings.TrimSuffix(entry.Name(), ".json")
		if id == entry.Name() || !validProfileID(id) || !entry.Type().IsRegular() {
			continue
		}
		info, err := entry.Info()
		if err != nil || info.Size() > profileBytes {
			skipped++
			continue
		}
		data, err := os.ReadFile(filepath.Join(dir, entry.Name()))
		if err != nil || len(data) > profileBytes {
			skipped++
			continue
		}
		p := profile{Settings: defaults, id: id}
		if err := json.Unmarshal(data, &p); err != nil || p.Version != 1 {
			skipped++
			continue
		}
		p.Name, err = cleanProfileName(p.Name)
		if err != nil {
			skipped++
			continue
		}
		p.Settings.normalize()
		result = append(result, p)
	}
	slices.SortFunc(result, func(a, b profile) int {
		if c := strings.Compare(strings.ToLower(a.Name), strings.ToLower(b.Name)); c != 0 {
			return c
		}
		return strings.Compare(a.id, b.id)
	})
	if skipped > 0 {
		return result, fmt.Errorf("Файлы конфигов с ошибкой: %d", skipped)
	}
	return result, nil
}

func newProfile(dir, name string, s settings, existing []profile) (profile, error) {
	if len(existing) >= profileLimit {
		return profile{}, fmt.Errorf("достигнут предел в %d конфигов", profileLimit)
	}
	name, err := cleanProfileName(name)
	if err != nil {
		return profile{}, err
	}
	for _, item := range existing {
		if strings.EqualFold(item.Name, name) {
			return profile{}, errors.New("конфиг с таким названием уже есть")
		}
	}
	var id [12]byte
	if _, err := rand.Read(id[:]); err != nil {
		return profile{}, err
	}
	p := profile{Version: 1, Name: name, Settings: s, id: hex.EncodeToString(id[:])}
	return p, saveProfile(dir, p)
}

func saveProfile(dir string, p profile) error {
	if !validProfileID(p.id) {
		return errors.New("некорректный идентификатор конфига")
	}
	if err := os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	p.Settings.normalize()
	return writeJSON(filepath.Join(dir, p.id+".json"), p)
}

func removeProfile(dir string, p profile) error {
	if !validProfileID(p.id) {
		return errors.New("некорректный идентификатор конфига")
	}
	return os.Remove(filepath.Join(dir, p.id+".json"))
}
