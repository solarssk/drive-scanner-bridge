"""Embedded scanner receiver. Importing the package opens no sockets."""

from .server import SMB1Server

__all__ = ["SMB1Server"]
