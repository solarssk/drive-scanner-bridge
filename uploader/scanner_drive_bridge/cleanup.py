"""Remove only a verified file in a private directory on the inbox volume."""

import logging
import os
import re
from pathlib import Path
from stat import S_ISREG
from uuid import uuid4

from .smb1_server.inbox import locked_inbox
from .state import hash_file

logger = logging.getLogger(__name__)
_CLAIM = re.compile(r"\.cleanup-([0-9a-f]{32})")


def _publish(claim: Path, target: Path) -> bool:
    try:
        os.link(claim, target, follow_symlinks=False)
        return True
    except FileExistsError:
        return os.path.samestat(claim.lstat(), target.lstat())


def _restore(claim: Path, directory: int) -> None:
    """Publish without replacing a scan, even after an interrupted restore."""
    original = claim.parent.parent / claim.name
    if not _publish(claim, original):
        token = claim.parent.name.removeprefix(".cleanup-")
        fallback = original.with_name(f"recovered-{token}{original.suffix}")
        if not _publish(claim, fallback):
            raise FileExistsError("cleanup recovery name occupied")
    os.fsync(directory)
    os.unlink(claim)


def remove_verified(path: Path, digest: str) -> bool:
    """Never unlink the public path. Serialize with receiver publication."""
    with locked_inbox(path.parent) as directory:
        folder = path.parent / f".cleanup-{uuid4().hex}"
        folder.mkdir(mode=0o700)
        claim = folder / path.name
        try:
            path.rename(claim)
            try:
                if S_ISREG(claim.lstat().st_mode) and hash_file(claim)[0] == digest:
                    claim.unlink()
                    return True
            except OSError:
                _restore(claim, directory)
                raise
            _restore(claim, directory)
            return False
        finally:
            if not os.path.lexists(claim):
                folder.rmdir()


def recover_cleanup(inbox: Path) -> None:
    """Restore interrupted claims before polling, leaving unknown entries alone."""
    with locked_inbox(inbox) as directory:
        for folder in inbox.iterdir():
            if not _CLAIM.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                continue
            try:
                for claim in folder.iterdir():
                    if S_ISREG(claim.lstat().st_mode):
                        _restore(claim, directory)
                folder.rmdir()
            except OSError:
                logger.warning("could not restore interrupted cleanup in %s", folder.name)
