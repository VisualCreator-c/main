"""Regression cases for the real Happ CONNECTED/near-miss failure (mocked Windows)."""
from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jarvisai.vision import visible_text as vision
from jarvisai.vision.tristate import Tri


class TextStatusPriorityTests(unittest.TestCase):
    def observe(self, text_reads, *, strict=False):
        """Return OCR result while faking two distinct window captures."""
        gui = ModuleType('win32gui')
        gui.GetForegroundWindow = lambda: 123
        gui.GetAncestor = lambda hwnd, kind: hwnd
        gui.IsIconic = lambda hwnd: False
        gui.GetWindowRect = lambda hwnd: (10, 20, 810, 520)

        capture_numbers = []
        def grab(rect):
            capture_numbers.append(len(capture_numbers) + 1)
            return SimpleNamespace(rgb=b'RGB', size=(800, 500))
        context = Mock()
        context.__enter__ = Mock(return_value=SimpleNamespace(grab=grab))
        context.__exit__ = Mock(return_value=False)
        mss_module = ModuleType('mss')
        mss_module.mss = lambda: context
        mss_tools_module = ModuleType('mss.tools')
        mss_tools_module.to_png = lambda rgb, size: b'original'

        def reading():
            for lines in text_reads:
                item = vision.OcrLines(lines)
                item.strong_words = 4
                item.total_words = 4
                yield item
            # Region fallback may request additional reads after the full-window
            # attempts. Model an unsuccessful OCR pass rather than exhausting
            # the mock (which otherwise raises StopIteration).
            while True:
                yield vision.OcrLines()

        with patch.dict(sys.modules, {'win32gui': gui, 'mss': mss_module,
                                      'mss.tools': mss_tools_module}), \
             patch.object(vision.sys, 'platform', 'win32'), \
             patch.object(vision, '_engine', return_value='tesseract'), \
             patch.object(vision, '_installed_languages', return_value=('eng',)), \
             patch.object(vision, '_upscale_rgb', return_value=b'upscaled'), \
             patch.object(vision, '_invert_rgb', return_value=b'inverted'), \
             patch.object(vision, '_read_text', side_effect=reading()) as ocr, \
             patch.object(vision, '_ensure_dpi_awareness'), \
             patch.object(vision.time if hasattr(vision, 'time') else sys.modules['time'], 'sleep'), \
             patch.dict(vision.os.environ, {'JARVIS_OCR_ABSENCE': 'strict' if strict else ''}):
            outcome = vision.observe_visible_text(123, 'CONNECTED')
        return outcome, len(capture_numbers), ocr.call_count

    def test_exact_positive_outweighs_near_miss_in_same_capture(self):
        state, captures, reads = self.observe([
            ['Servers', 'CONNECTEO'], ['CONNECTED'], ['Test ping'],
        ])
        self.assertEqual(state.state, Tri.TRUE)
        self.assertEqual(state.reason, 'positive')
        self.assertEqual((captures, reads), (1, 3))

    def test_near_miss_first_capture_does_not_prevent_exact_second_capture(self):
        state, captures, reads = self.observe([
            ['CONNECTEO'], ['Test ping'], ['Servers'],
            ['CONNECTED'], ['Servers'], ['Test ping'],
        ])
        self.assertEqual(state.state, Tri.TRUE)
        self.assertEqual((captures, reads), (2, 6))

    def test_near_miss_alone_stays_unknown_even_when_other_words_are_readable(self):
        state, captures, _ = self.observe([
            ['CONNECTEO', 'Servers'], ['Test ping'], ['Amsterdam'],
            ['CONNECTEO', 'Servers'], ['Test ping'], ['Amsterdam'],
        ])
        self.assertEqual(state.state, Tri.UNKNOWN)
        self.assertEqual(state.reason, 'near_miss')
        self.assertEqual(captures, 2)

    def test_opposite_plus_near_miss_stays_unknown_not_false(self):
        state, captures, _ = self.observe([
            ['DISCONNECTED'], ['CONNECTEO'], ['Servers'],
            ['DISCONNECTED'], ['CONNECTEO'], ['Servers'],
        ])
        self.assertEqual(state.state, Tri.UNKNOWN)
        self.assertEqual(state.reason, 'near_miss')
        self.assertEqual(captures, 2)

    def test_exact_opposite_without_near_miss_is_false(self):
        state, captures, _ = self.observe([
            ['DISCONNECTED'], ['Servers'], ['Test ping'],
        ])
        self.assertEqual(state.state, Tri.FALSE)
        self.assertEqual(state.reason, 'opposite_state')
        self.assertEqual(captures, 1)

    def test_exact_contradiction_stays_unknown(self):
        state, _, _ = self.observe([
            ['CONNECTED'], ['DISCONNECTED'], ['Test ping'],
        ])
        self.assertEqual(state.state, Tri.UNKNOWN)
        self.assertEqual(state.reason, 'conflicting_evidence')

    def test_regional_crops_are_generic_overlapping_halves(self):
        """Actual region generator crops image bytes rather than fixed screen points."""
        import numpy as np
        tools = ModuleType('mss.tools')
        tools.to_png = lambda pixels, size: (size, len(pixels))
        core = ModuleType('mss')
        with patch.dict(sys.modules, {'mss': core, 'mss.tools': tools}):
            regions = list(vision._regional_pngs(bytes(800 * 500 * 3), (800, 500)))
        self.assertEqual(len(regions), 2)
        # (800 / 2 + 80px overlap) * 2 and 500px * 2
        self.assertEqual(regions[0][0], (960, 1000))
        self.assertEqual(regions[1][0], (960, 1000))
        self.assertEqual(regions[0][1], 960 * 1000 * 3)

    def test_generic_region_fallback_recovers_text_missed_by_full_window(self):
        """A small connected label can be found in a window half, not the whole window."""
        original = vision._regional_pngs
        with patch.object(vision, '_regional_pngs', return_value=iter((b'region-right',))):
            # The region is searched after the FIRST full-window read; it
            # should recover the label without waiting for a second capture.
            state, captures, _ = self.observe([
                ['CONNECTEO'], ['Servers'], ['Test ping'],
                ['CONNECTED'],
            ])
        self.assertEqual(state.state, Tri.TRUE)
        self.assertEqual(state.reason, 'positive_region')
        self.assertEqual(captures, 1)

    def test_generic_region_fallback_does_not_guess_false(self):
        with patch.object(vision, '_regional_pngs', return_value=iter((b'region-right',))):
            state, _, _ = self.observe([
                ['CONNECTEO'], ['Servers'], ['Test ping'],
                ['CONNECTEO'], ['Servers'], ['Test ping'],
                ['CONNECTEO'],
            ])
        self.assertEqual(state.state, Tri.UNKNOWN)
        self.assertEqual(state.reason, 'near_miss')

    def test_strict_mode_retries_near_miss_but_does_not_infer_absence(self):
        state, captures, _ = self.observe([
            ['CONNECTEO'], ['Test ping'], ['Servers'],
            ['CONNECTED'], ['Test ping'], ['Servers'],
        ], strict=True)
        self.assertEqual(state.state, Tri.TRUE)
        self.assertEqual(captures, 2)


if __name__ == '__main__':
    unittest.main()
