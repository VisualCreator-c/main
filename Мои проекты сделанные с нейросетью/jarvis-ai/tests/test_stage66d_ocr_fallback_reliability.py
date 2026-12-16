"""Cross-platform tests for the Windows OCR UI-state fallback (mocked OS)."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jarvisai.vision import visible_text as vision


class OcrEngineDiscoveryTests(unittest.TestCase):
    def test_default_windows_program_files_install_is_detected_without_path(self):
        with TemporaryDirectory() as folder:
            exe = Path(folder) / 'Tesseract-OCR' / 'tesseract.exe'
            exe.parent.mkdir()
            exe.touch()
            with patch.object(vision.sys, 'platform', 'win32'), \
                 patch.dict(os.environ, {'ProgramFiles': folder}, clear=True), \
                 patch.object(vision.shutil, 'which', return_value=None):
                self.assertEqual(vision._engine(), str(exe))

    def test_portable_explicit_engine_override(self):
        with TemporaryDirectory() as folder:
            exe = Path(folder) / 'custom-ocr.exe'
            exe.touch()
            with patch.dict(os.environ, {'JARVIS_OCR_EXE': str(exe)}):
                self.assertEqual(vision._engine(), str(exe))

    def test_missing_language_is_reported(self):
        with patch.object(vision, '_engine', return_value='tesseract'), \
             patch.object(vision, '_installed_languages', return_value=()):
            self.assertEqual(vision.ocr_status()['reason'], 'language_data_missing')

    def test_ascii_status_works_with_english_data_only(self):
        with patch.object(vision, '_engine', return_value='tesseract'), \
             patch.object(vision, '_installed_languages', return_value=('eng',)), \
             patch.object(vision.subprocess, 'run', return_value=SimpleNamespace(
                 returncode=0, stdout=b'block_num\tpar_num\tline_num\ttext\tconf\n1\t1\t1\tCONNECTED\t81\n',
                 stderr=b'')) as invoke:
            self.assertEqual(vision._read_text(b'fake-png'), ['CONNECTED'])
            self.assertIn('eng', invoke.call_args.args[0])
            self.assertNotIn('rus+eng', invoke.call_args.args[0])


class OcrStateTests(unittest.TestCase):
    def test_connected_and_disconnected_not_confused(self):
        self.assertTrue(vision._contains_status(['VPN CONNECTED 00:00:12'], 'CONNECTED'))
        self.assertFalse(vision._contains_status(['VPN DISCONNECTED'], 'CONNECTED'))
        self.assertFalse(vision._contains_status(['VPN NOT CONNECTED'], 'CONNECTED'))
        self.assertIsNone(vision._contains_status(['Servers', 'Johannesburg'], 'CONNECTED'))
        self.assertTrue(vision._contains_status(['ОТКЛЮЧЕНО'], 'отключено'))

    def test_unknown_not_misread_as_absence(self):
        self.assertIsNone(vision._contains_status([], 'CONNECTED'))
        self.assertIsNone(vision._contains_status(['Settings', 'Test ping'], 'Connected'))
        self.assertTrue(vision._contains_status(['Status Connected'], 'Connected'))

    def test_capture_window_tries_upscaled_image_for_tiny_text(self):
        gui = ModuleType('win32gui')
        gui.GetForegroundWindow = lambda: 123
        gui.GetAncestor = lambda hwnd, kind: hwnd
        gui.IsIconic = lambda hwnd: False
        gui.GetWindowRect = lambda hwnd: (10, 20, 810, 520)
        screenshot = SimpleNamespace(rgb=b'RGB', size=(800, 500))
        context = Mock()
        context.__enter__ = Mock(return_value=SimpleNamespace(grab=lambda rect: screenshot))
        context.__exit__ = Mock(return_value=False)
        mss_module = ModuleType('mss')
        mss_module.mss = lambda: context
        mss_tools_module = ModuleType('mss.tools')
        mss_tools_module.to_png = lambda rgb, size: b'original-png'
        with patch.dict(sys.modules, {'win32gui': gui, 'mss': mss_module,
                                      'mss.tools': mss_tools_module}), \
             patch.object(vision.sys, 'platform', 'win32'), \
             patch.object(vision, '_engine', return_value='tesseract'), \
             patch.object(vision, '_installed_languages', return_value=('eng',)), \
             patch.object(vision, '_upscale_rgb', return_value=b'upscaled-png'), \
             patch.object(vision, '_read_text', side_effect=[['Servers', 'Johannesburg'], ['CONNECTED']]) as recognize:
            self.assertTrue(vision.query_visible_text(123, 'CONNECTED'))
            self.assertEqual(recognize.call_count, 2)
            self.assertEqual(recognize.call_args.kwargs['languages'], ('eng',))

    def test_foreign_window_never_scanned(self):
        gui = ModuleType('win32gui')
        gui.GetForegroundWindow = lambda: 999
        gui.GetAncestor = lambda hwnd, kind: hwnd
        mss_module = ModuleType('mss')
        mss_module.mss = Mock()
        mss_tools_module = ModuleType('mss.tools')
        mss_tools_module.to_png = Mock()
        with patch.dict(sys.modules, {'win32gui': gui, 'mss': mss_module,
                                      'mss.tools': mss_tools_module}), \
             patch.object(vision.sys, 'platform', 'win32'), \
             patch.object(vision, '_engine', return_value='tesseract'):
            self.assertIsNone(vision.query_visible_text(123, 'CONNECTED'))
            mss_module.mss.assert_not_called()

    def test_uia_returns_actionable_ocr_status_instead_of_false(self):
        from jarvisai.ui_automation.windows import WindowsUIAutomation
        with patch.object(vision, 'ocr_status', return_value={'reason': 'not_installed'}):
            self.assertIn('setup_ocr_windows.ps1', WindowsUIAutomation._ocr_issue())
        with patch.object(vision, 'ocr_status', return_value={'reason': 'ok'}):
            self.assertIn('не перекрыто', WindowsUIAutomation._ocr_issue())


if __name__ == '__main__':
    unittest.main()
