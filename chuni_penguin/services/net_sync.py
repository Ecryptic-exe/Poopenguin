"""One foreground sync per database and owner, independent of account locks."""

from contextlib import contextmanager

_active: set[tuple[int, int]] = set()


class SyncBusy(Exception):
    pass


def sync_active(database, user_id: int) -> bool:
    return (id(database), user_id) in _active


@contextmanager
def sync_slot(database, user_id: int):
    from chuni_penguin.services.net_scores import invalidate_net_database

    key = (id(database), user_id)
    if key in _active:
        raise SyncBusy
    _active.add(key)
    try:
        yield
    finally:
        _active.remove(key)
        invalidate_net_database(database, user_id)
