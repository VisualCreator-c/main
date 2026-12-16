"""Interrupt one local generation without stopping the shared model server."""
from contextlib import contextmanager
from http.client import HTTPConnection
from io import BytesIO
from socket import SHUT_RDWR
from threading import Event, Lock
from urllib.error import HTTPError
from urllib.parse import urlsplit


class ChatCancelled(Exception):
    pass


class ChatCancellation:
    def __init__(self) -> None:
        self._event = Event()
        self._lock = Lock()
        self._socket = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self.cancelled:
            raise ChatCancelled()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            if self._socket is not None:
                try:
                    self._socket.shutdown(SHUT_RDWR)
                except OSError:
                    pass  # The worker may already have closed the connection.

    @contextmanager
    def open(self, request, timeout: float):
        url = urlsplit(request.full_url)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or not url.port:
            raise ValueError("Chat generation requires a loopback URL")
        connection = HTTPConnection("127.0.0.1", url.port, timeout=timeout)
        try:
            self.check()
            connection.connect()
            with self._lock:
                self.check()
                self._socket = connection.sock
            connection.request(request.get_method(), url.path, request.data, dict(request.header_items()))
            with connection.getresponse() as response:
                if response.status != 200:
                    detail = BytesIO(response.read(1500))
                    raise HTTPError(request.full_url, response.status, response.reason, response.headers, detail)
                yield response
            self.check()
        except OSError:
            self.check()
            raise
        finally:
            with self._lock:
                self._socket = None
            connection.close()
