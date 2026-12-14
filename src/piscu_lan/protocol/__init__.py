"""SCU-LAN10 wire protocol: framing, obfuscation and message bodies.

Pure code, no I/O. Based on the reverse-engineered specification at
https://github.com/greenclock/sculan10-protocol (MIT).
"""

from .constants import Channel, MsgType
from .framing import Packet, ProtocolError, SeqCounter, decode, encode, encode_packet

__all__ = [
    "Channel",
    "MsgType",
    "Packet",
    "ProtocolError",
    "SeqCounter",
    "decode",
    "encode",
    "encode_packet",
]
