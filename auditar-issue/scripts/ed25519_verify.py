"""Verify Ed25519 signatures (RFC 8032, section 5.1.7) without external packages.

The delivery skill must prove the origin of an external audit and cannot rely on
the audit runtime being installed, so this module implements only verification:
no key generation, no signing, no network. It refuses malformed inputs instead
of guessing, and the tests compare it against the reference implementation for
the RFC 8032 vectors and for randomly generated keys.

The arithmetic follows the extended coordinates used by the reference code, with
every scalar reduced modulo the group order before multiplication.
"""
from __future__ import annotations

import hashlib

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)
POINT_BYTES = 32
SIGNATURE_BYTES = 64


def _recover_x(y: int, sign: int) -> int | None:
    """Recover the x coordinate from y and the encoded sign bit, refusing non-curve y."""
    if y >= P:
        return None
    x_squared = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x_squared == 0:
        return None if sign else 0
    x = pow(x_squared, (P + 3) // 8, P)
    if (x * x - x_squared) % P != 0:
        x = x * SQRT_M1 % P
    if (x * x - x_squared) % P != 0:
        return None
    return P - x if (x & 1) != sign else x


def decode_point(encoded: bytes) -> tuple[int, int, int, int] | None:
    """Decode a compressed point into extended coordinates, refusing non-canonical input."""
    if len(encoded) != POINT_BYTES:
        return None
    y = int.from_bytes(encoded, "little") & ((1 << 255) - 1)
    x = _recover_x(y, encoded[31] >> 7)
    if x is None:
        return None
    return (x, y, 1, x * y % P)


def _add(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    a = (first[1] - first[0]) * (second[1] - second[0]) % P
    b = (first[1] + first[0]) * (second[1] + second[0]) % P
    c = 2 * first[3] * second[3] * D % P
    d = 2 * first[2] * second[2] % P
    return ((b - a) * (d - c) % P, (d + c) * (b + a) % P, (d - c) * (d + c) % P, (b - a) * (b + a) % P)


def _multiply(scalar: int, point: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    result = (0, 1, 1, 0)
    addend = point
    while scalar > 0:
        if scalar & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        scalar >>= 1
    return result


def _same_point(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> bool:
    """Projective equality: comparing X/Z and Y/Z avoids inverting any coordinate."""
    if (first[0] * second[2] - second[0] * first[2]) % P != 0:
        return False
    return (first[1] * second[2] - second[1] * first[2]) % P == 0


def _base_point() -> tuple[int, int, int, int]:
    y = 4 * pow(5, P - 2, P) % P
    x = _recover_x(y, 0)
    assert x is not None
    return (x, y, 1, x * y % P)


def _small_order(point: tuple[int, int, int, int]) -> bool:
    """RFC 8032 5.1.7: a key or nonce of small order lets anyone forge a signature."""
    return _same_point(_multiply(8, point), (0, 1, 1, 0))


def verify_signature(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Return True only for a well-formed signature over ``message`` by ``public_key``."""
    if len(public_key) != POINT_BYTES or len(signature) != SIGNATURE_BYTES:
        return False
    public_point = decode_point(public_key)
    r_point = decode_point(signature[:POINT_BYTES])
    scalar = int.from_bytes(signature[POINT_BYTES:], "little")
    if public_point is None or r_point is None or scalar >= L:
        return False
    if _small_order(public_point) or _small_order(r_point):
        return False
    digest = hashlib.sha512(signature[:POINT_BYTES] + public_key + message).digest()
    challenge = int.from_bytes(digest, "little") % L
    return _same_point(_multiply(scalar, _base_point()), _add(r_point, _multiply(challenge, public_point)))
