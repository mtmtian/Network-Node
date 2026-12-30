"""Serialize operations on each local profile."""
from contextlib import contextmanager
import fcntl
from pathlib import Path


@contextmanager
def profile_lock(state):
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state / '.operation.lock'
    if path.is_symlink():
        raise ValueError('profile 锁不能是符号链接')
    with path.open('a') as handle:
        path.chmod(0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('该 profile 正在使用，请等待操作结束') from None
        yield
