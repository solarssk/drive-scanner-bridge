"""Exceptions shared by the scanner protocol codecs."""


class ProtocolError(ValueError):
    """The peer sent a message outside the supported SMB1 subset."""
