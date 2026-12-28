"""Staff RADIUS login. Separate from subscriber/NAS provisioning."""

from __future__ import annotations

import hashlib
import os
import socket
import struct


class RadiusAuthError(ValueError):
    pass


def _secret() -> bytes:
    return (os.getenv("RADIUS_AUTH_SECRET") or "").encode("utf-8")


def _timeout() -> float:
    try:
        return max(0.5, float(os.getenv("RADIUS_AUTH_TIMEOUT", "3")))
    except ValueError:
        return 3.0


def _retries() -> int:
    try:
        return max(1, int(os.getenv("RADIUS_AUTH_RETRIES", "1")))
    except ValueError:
        return 1


def _pap_password(password: str, secret: bytes, authenticator: bytes) -> bytes:
    raw = password.encode("utf-8")
    if len(raw) % 16:
        raw += b"\x00" * (16 - (len(raw) % 16))
    encrypted = b""
    previous = authenticator
    for offset in range(0, len(raw), 16):
        digest = hashlib.md5(secret + previous).digest()
        block = bytes(a ^ b for a, b in zip(raw[offset : offset + 16], digest))
        encrypted += block
        previous = block
    return encrypted


def authenticate_staff(username: str, password: str) -> None:
    host = (os.getenv("RADIUS_AUTH_HOST") or "").strip()
    secret = _secret()
    if not host or not secret:
        raise RadiusAuthError("RADIUS kimlik doğrulama yapılandırılmamış.")
    try:
        port = int(os.getenv("RADIUS_AUTH_PORT", "1812"))
    except ValueError:
        port = 1812

    authenticator = os.urandom(16)
    user_attr = username.encode("utf-8")
    pass_attr = _pap_password(password, secret, authenticator)
    attrs = (
        bytes([1, 2 + len(user_attr)]) + user_attr
        + bytes([2, 2 + len(pass_attr)]) + pass_attr
    )
    identifier = os.urandom(1)[0]
    packet = struct.pack("!BBH", 1, identifier, 20 + len(attrs)) + authenticator + attrs

    last_error = "RADIUS sunucusuna ulaşılamadı."
    for _ in range(_retries()):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(_timeout())
        try:
            sock.sendto(packet, (host, port))
            data, _addr = sock.recvfrom(4096)
        except (TimeoutError, socket.timeout, OSError):
            last_error = "RADIUS sunucusuna ulaşılamadı."
            continue
        finally:
            sock.close()
        if len(data) < 20 or data[1] != identifier:
            last_error = "RADIUS yanıtı geçersiz."
            continue
        code = data[0]
        if code == 2:
            return
        if code == 3:
            raise RadiusAuthError("Geçersiz kullanıcı veya şifre")
        last_error = "RADIUS kimlik doğrulama reddedildi."
    raise RadiusAuthError(last_error)
