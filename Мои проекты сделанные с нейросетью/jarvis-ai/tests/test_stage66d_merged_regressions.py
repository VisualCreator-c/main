"""Regression tests introduced by the Stage 6.6D merged stability build."""
from __future__ import annotations
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from jarvisai.ui_automation.windows import _WinScreen
from jarvisai.fileops import safe


class NativeMouseSafetyTests(unittest.TestCase):
    def test_click_restores_pointer_after_success(self):
        positions = []
        events = []
        old = (17, 31)
        api = types.ModuleType("win32api")
        api.GetCursorPos = lambda: old
        api.SetCursorPos = lambda point: positions.append(point)
        api.mouse_event = lambda *args: events.append(args[0])
        con = types.ModuleType("win32con")
        con.MOUSEEVENTF_LEFTDOWN = 2
        con.MOUSEEVENTF_LEFTUP = 4
        with patch.dict(sys.modules, {"win32api": api, "win32con": con}), \
             patch("jarvisai.ui_automation.windows.time.sleep"):
            _WinScreen().click(101, 202)
        self.assertEqual(positions, [(101, 202), old])
        self.assertEqual(events, [2, 4])

    def test_click_restores_pointer_if_mouse_event_fails(self):
        positions = []
        old = (17, 31)
        api = types.ModuleType("win32api")
        api.GetCursorPos = lambda: old
        api.SetCursorPos = lambda point: positions.append(point)
        api.mouse_event = lambda *args: (_ for _ in ()).throw(OSError("device failure"))
        con = types.ModuleType("win32con")
        con.MOUSEEVENTF_LEFTDOWN = 2
        con.MOUSEEVENTF_LEFTUP = 4
        with patch.dict(sys.modules, {"win32api": api, "win32con": con}), \
             patch("jarvisai.ui_automation.windows.time.sleep"):
            with self.assertRaises(OSError):
                _WinScreen().click(101, 202)
        self.assertEqual(positions, [(101, 202), old])


class JunctionSafetyTests(unittest.TestCase):
    def test_folder_copy_rejects_junctions(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            (source / "junction").mkdir(parents=True)
            (source / "junction" / "secret.txt").write_text("secret")
            destination = Path(tmp) / "destination"
            destination.mkdir()
            original = Path.is_junction
            def fake_junction(path):
                return path.name == "junction" or original(path)
            with patch.object(Path, "is_junction", fake_junction):
                with self.assertRaises(safe.FileOpError) as captured:
                    safe.transfer(source, destination)
            self.assertEqual(captured.exception.code, "unsafe_path")
            self.assertFalse((destination / "source").exists())
