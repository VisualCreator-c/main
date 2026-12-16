"""Провайдер-независимый контракт OCR (Stage 5.0: ТОЛЬКО интерфейс, движка нет).

Планируемые реализации (не реализованы):
* `TesseractOcrProvider` — основной: локально, без облака, языки rus+eng, поставляется вместе с
  приложением (см. docs/DESKTOP_VISION_OCR.md);
* `WindowsMediaOcrProvider` — необязательный: Windows.Media.Ocr доступен настольному приложению
  только при package identity, т.е. в MSIX-сборке.

Инструменты (`desktop.read_screen`, `desktop.find_on_screen`) должны зависеть от этого интерфейса,
а не от конкретного движка. Координаты провайдера — в пикселях ИЗОБРАЖЕНИЯ; перевод в координаты
экрана с учётом DPI и положения монитора делает Vision Engine, не провайдер.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class OcrUnavailable(RuntimeError):
    """Движок не установлен/не найден/не поддерживает запрошенный язык."""


@dataclass(frozen=True)
class OcrBox:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class OcrWord:
    text: str
    box: OcrBox
    confidence: float          # 0..1; движки с другой шкалой нормализуются провайдером
    line_id: int = 0


@dataclass(frozen=True)
class OcrCapabilities:
    engine: str                       # "tesseract" | "windows_media_ocr" | ...
    version: str
    languages: tuple[str, ...]        # коды вида "rus", "eng"
    local_only: bool = True           # обязательное свойство: без облачных API
    needs_package_identity: bool = False


@dataclass(frozen=True)
class OcrResult:
    words: tuple[OcrWord, ...]
    languages: tuple[str, ...]
    engine: str
    elapsed_s: float = 0.0
    warnings: tuple[str, ...] = field(default_factory=tuple)


class OcrProvider(ABC):
    @abstractmethod
    def capabilities(self) -> OcrCapabilities:
        """Бросает OcrUnavailable, если движок недоступен."""

    @abstractmethod
    def recognize(self, image_bytes: bytes, languages: tuple[str, ...] = ("rus", "eng"),
                  timeout_s: float = 15.0) -> OcrResult:
        """Распознать изображение (PNG). Ничего не пишет на диск и не отправляет в сеть."""
