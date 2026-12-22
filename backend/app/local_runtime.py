"""Cross-process lease shared by the server and offline maintenance tools."""
from pathlib import Path
import os
import threading


class RuntimeBusy(RuntimeError):
    pass


class RuntimeLease:
    def __init__(self, database_path):
        self.path = None if str(database_path) == ':memory:' else Path(database_path).resolve().with_suffix(Path(database_path).suffix + '.runtime.lock')
        self.file = None
        self.depth = 0
        self.guard = threading.RLock()

    def __enter__(self):
        with self.guard:
            if self.depth:
                self.depth += 1
                return self
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                handle = self.path.open('a+b')
                try:
                    handle.seek(0, 2)
                    if not handle.tell():
                        handle.write(b'0'); handle.flush()
                    handle.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    handle.close()
                    raise RuntimeBusy('database_in_use_stop_server_before_maintenance') from None
                self.file = handle
            self.depth = 1
            return self

    def __exit__(self, *_):
        with self.guard:
            self.depth -= 1
            if self.depth or not self.file:
                return
            self.file.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
            self.file.close()
            self.file = None
