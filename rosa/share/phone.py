"""Hands finished clips to a phone on the same Wi-Fi."""

from __future__ import annotations

import io
import socket

import segno


def lan_address() -> str | None:
    """The address other devices on the network can reach. No packet is actually sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def qr_svg(text: str) -> str:
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="svg", scale=8, border=2, xmldecl=False, svgns=True, dark="#000")
    return out.getvalue().decode()
