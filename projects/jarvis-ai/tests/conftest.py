"""pytest: в конце сессии прогнать очередь событий Qt (см. qt_cleanup.py)."""
from tests.qt_cleanup import final_flush


def pytest_sessionfinish(session, exitstatus):
    final_flush()
