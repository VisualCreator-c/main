"""Decode, downsize and re-encode private image attachments without file metadata."""
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from jarvisai.chat.vision import BATCH_IMAGE_EDGE, MAX_ENCODED_IMAGE_BYTES

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_EDGE = 1024
_FORMATS = {b"png", b"jpeg", b"webp"}


@dataclass(frozen=True)
class Attachment:
    data: bytes
    name: str


def _valid_size(size: QSize) -> bool:
    return size.width() > 0 and size.height() > 0 and size.width() * size.height() <= MAX_PIXELS


def read_attachment(filename: str) -> Attachment:
    path = Path(filename)
    if not path.is_file() or path.stat().st_size > MAX_FILE_SIZE:
        raise ValueError("image_size")
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if bytes(reader.format()).lower() not in _FORMATS:
        raise ValueError("image_format")
    size = reader.size()
    if not _valid_size(size):
        raise ValueError("image_size")
    if max(size.width(), size.height()) > MAX_EDGE:
        reader.setScaledSize(size.scaled(MAX_EDGE, MAX_EDGE, Qt.AspectRatioMode.KeepAspectRatio))
    return encode_attachment(reader.read(), path.name)


def encode_attachment(image: QImage, name: str = "", *, max_edge: int = MAX_EDGE) -> Attachment:
    if image.isNull() or not _valid_size(image.size()):
        raise ValueError("image_invalid")
    if max(image.width(), image.height()) > max_edge:
        image = image.scaled(max_edge, max_edge, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    # Fresh pixel buffer drops EXIF/text chunks and gives translucent screenshots a readable backdrop.
    payload = QImage(image.size(), QImage.Format.Format_RGB32)
    payload.fill(QColor("white"))
    painter = QPainter(payload)
    try:
        painter.drawImage(0, 0, image)
    finally:
        painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not payload.save(buffer, "JPEG", 90):
        raise ValueError("image_encode")
    data = bytes(buffer.data())
    if len(data) > MAX_ENCODED_IMAGE_BYTES:
        raise ValueError("image_size")
    return Attachment(data, name)


def model_images(attachments: tuple[Attachment, ...]) -> tuple[bytes, ...]:
    if len(attachments) <= 1:
        return tuple(attachment.data for attachment in attachments)
    return tuple(encode_attachment(QImage.fromData(attachment.data), max_edge=BATCH_IMAGE_EDGE).data
                 for attachment in attachments)


def preview_image(parent, attachment: Attachment, tr) -> None:
    """Display the local, sanitized image with a fit-to-window and an original-pixel view."""
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QScrollArea, QVBoxLayout

    image = QPixmap()
    if not image.loadFromData(attachment.data):
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr.t("chat.image.preview"))
    screen = dialog.screen().availableGeometry()
    width = min(1000, round(screen.width() * .85))
    height = min(780, round(screen.height() * .85))
    dialog.resize(width, height)
    layout = QVBoxLayout(dialog)
    label = QLabel()
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    view = QScrollArea()
    view.setWidget(label)
    view.setWidgetResizable(True)
    layout.addWidget(view, 1)
    zoom = QPushButton("100%")
    zoom.setCheckable(True)
    layout.addWidget(zoom, 0, Qt.AlignmentFlag.AlignRight)
    fitted = image.scaled(min(width - 70, image.width()), min(height - 95, image.height()),
                          Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

    def show_zoom(original: bool) -> None:
        label.setPixmap(image if original else fitted)
        label.setMinimumSize(label.pixmap().size())
        zoom.setText(tr.t("chat.image.fit") if original else "100%")

    show_zoom(False)
    zoom.toggled.connect(show_zoom)
    dialog.exec()
