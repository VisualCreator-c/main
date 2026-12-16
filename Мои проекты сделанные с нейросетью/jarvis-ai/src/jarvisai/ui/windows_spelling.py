"""Minimal bindings to the Windows Spell Checking API (spellcheck.h)."""
from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)


def _check_windows(groups: dict[str, tuple[str, ...]]) -> set[str]:
    from ctypes import POINTER, c_ulong, c_void_p, c_wchar_p
    from ctypes.wintypes import BOOL

    import comtypes as com
    from comtypes.client import CreateObject

    class SpellingError(com.IUnknown):
        _iid_ = com.GUID("{B7C82D61-FBE8-4B47-9B27-6C0D2E0DE0A3}")
        _methods_ = [com.COMMETHOD([], com.HRESULT, "StartIndex", (["out"], POINTER(c_ulong), "index"))]

    class SpellingErrors(com.IUnknown):
        _iid_ = com.GUID("{803E3BD4-2828-4410-8290-418D1D73C762}")
        _methods_ = [com.COMMETHOD([], com.HRESULT, "Next", (["out"], POINTER(POINTER(SpellingError)), "error"))]

    class SpellChecker(com.IUnknown):
        _iid_ = com.GUID("{B6FD0B71-E2BC-4653-8D05-F197E412770B}")
        _methods_ = [com.COMMETHOD([], com.HRESULT, "LanguageTag", (["out"], POINTER(c_wchar_p), "tag")),
                     com.COMMETHOD([], com.HRESULT, "Check", (["in"], c_wchar_p, "text"),
                                   (["out"], POINTER(POINTER(SpellingErrors)), "errors"))]

    class SpellCheckerFactory(com.IUnknown):
        _iid_ = com.GUID("{8E018A9D-2415-4677-BF08-794EA61F94BB}")
        _methods_ = [com.COMMETHOD([], com.HRESULT, "SupportedLanguages", (["out"], POINTER(c_void_p), "languages")),
                     com.COMMETHOD([], com.HRESULT, "IsSupported", (["in"], c_wchar_p, "tag"),
                                   (["out"], POINTER(BOOL), "supported")),
                     com.COMMETHOD([], com.HRESULT, "CreateSpellChecker", (["in"], c_wchar_p, "tag"),
                                   (["out"], POINTER(POINTER(SpellChecker)), "checker"))]

    def collect() -> set[str]:
        factory = CreateObject("{7AB36653-1796-484B-BDFA-E74F1DB7C1DC}", interface=SpellCheckerFactory,
                               clsctx=com.CLSCTX_INPROC_SERVER)
        invalid: set[str] = set()
        for language, words in groups.items():
            tags = ("ru-RU",) if language == "ru" else ("en-US", "en-GB")
            try:
                tag = next((candidate for candidate in tags if factory.IsSupported(candidate)), None)
                if tag is None:
                    continue
                checker = factory.CreateSpellChecker(tag)
                for start in range(0, len(words), 80):
                    batch = words[start:start+80]
                    by_offset = {}
                    position = 0
                    for word in batch:
                        by_offset[position] = word
                        position += len(word) + 1  # Only BMP Cyrillic/Latin here.
                    errors = checker.Check(" ".join(batch))
                    while errors and (error := errors.Next()):
                        if word := by_offset.get(error.StartIndex()):
                            invalid.add(word)
            except (com.COMError, OSError):
                log.debug("Windows dictionary unavailable for %s", language, exc_info=True)
        return invalid

    com.CoInitialize()
    try:
        return collect()
    except (com.COMError, OSError):
        log.debug("Windows spell checker unavailable", exc_info=True)
        return set()
    finally:
        com.CoUninitialize()


def windows_misspellings(groups: dict[str, tuple[str, ...]]) -> set[str]:
    if not groups or sys.platform != "win32":
        return set()
    try:
        return _check_windows(groups)
    except (ImportError, OSError):
        log.debug("Windows spell checker could not initialize", exc_info=True)
        return set()
