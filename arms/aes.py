"""AES (FIPS-197), for reading encrypted PDFs such as the Army's forms.

Stdlib-only on purpose, like auth.py and pdf.py: Python has no AES of its own,
and this is only needed to read a form's template once, when it's imported.
It's the usual table-driven version, so it's slow next to a C library (about a
megabyte a second), which is plenty for that.
"""

from __future__ import annotations


def _tables():
    sbox = [0] * 256
    inverse = [0] * 256
    p = q = 1
    while True:  # walks the multiplicative group of GF(2^8), as in the standard
        p ^= ((p << 1) ^ (0x1B if p & 0x80 else 0)) & 0xFF
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        value = q ^ _rotl8(q, 1) ^ _rotl8(q, 2) ^ _rotl8(q, 3) ^ _rotl8(q, 4) ^ 0x63
        sbox[p] = value
        inverse[value] = p
        if p == 1:
            break
    sbox[0] = 0x63
    inverse[0x63] = 0
    return sbox, inverse


def _rotl8(x: int, shift: int) -> int:
    return ((x << shift) | (x >> (8 - shift))) & 0xFF


def _mul(a: int, b: int) -> int:
    result = 0
    while b:
        if b & 1:
            result ^= a
        a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
        b >>= 1
    return result


_SBOX, _INV_SBOX = _tables()
# Each round's SubBytes, ShiftRows and MixColumns as four lookups per column.
_ENC = [[0] * 256 for _ in range(4)]
_DEC = [[0] * 256 for _ in range(4)]
for _x in range(256):
    _s, _i = _SBOX[_x], _INV_SBOX[_x]
    _e = (_mul(_s, 2) << 24) | (_s << 16) | (_s << 8) | _mul(_s, 3)
    _d = (_mul(_i, 14) << 24) | (_mul(_i, 9) << 16) | (_mul(_i, 13) << 8) | _mul(_i, 11)
    for _n in range(4):
        _ENC[_n][_x] = ((_e >> (8 * _n)) | (_e << (32 - 8 * _n))) & 0xFFFFFFFF
        _DEC[_n][_x] = ((_d >> (8 * _n)) | (_d << (32 - 8 * _n))) & 0xFFFFFFFF
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


class AES:
    def __init__(self, key: bytes) -> None:
        if len(key) not in (16, 24, 32):
            raise ValueError("AES keys are 16, 24 or 32 bytes")
        words = len(key) // 4
        self.rounds = words + 6
        schedule = [int.from_bytes(key[4 * i : 4 * i + 4], "big") for i in range(words)]
        for i in range(words, 4 * (self.rounds + 1)):
            t = schedule[i - 1]
            if i % words == 0:
                t = ((t << 8) | (t >> 24)) & 0xFFFFFFFF
                t = _sub_word(t) ^ (_RCON[i // words - 1] << 24)
            elif words > 6 and i % words == 4:
                t = _sub_word(t)
            schedule.append(schedule[i - words] ^ t)
        self._enc = [schedule[4 * r : 4 * r + 4] for r in range(self.rounds + 1)]
        # The equivalent inverse cipher: round keys in reverse, with
        # InvMixColumns applied to all but the first and last.
        self._dec = [self._enc[self.rounds]]
        for r in range(self.rounds - 1, 0, -1):
            self._dec.append([_inv_mix(word) for word in self._enc[r]])
        self._dec.append(self._enc[0])

    def encrypt_block(self, block: bytes) -> bytes:
        t0, t1, t2, t3 = _ENC
        k = self._enc[0]
        s0, s1, s2, s3 = (int.from_bytes(block[4 * i : 4 * i + 4], "big") ^ k[i] for i in range(4))
        for r in range(1, self.rounds):
            k = self._enc[r]
            s0, s1, s2, s3 = (
                t0[s0 >> 24] ^ t1[(s1 >> 16) & 255] ^ t2[(s2 >> 8) & 255] ^ t3[s3 & 255] ^ k[0],
                t0[s1 >> 24] ^ t1[(s2 >> 16) & 255] ^ t2[(s3 >> 8) & 255] ^ t3[s0 & 255] ^ k[1],
                t0[s2 >> 24] ^ t1[(s3 >> 16) & 255] ^ t2[(s0 >> 8) & 255] ^ t3[s1 & 255] ^ k[2],
                t0[s3 >> 24] ^ t1[(s0 >> 16) & 255] ^ t2[(s1 >> 8) & 255] ^ t3[s2 & 255] ^ k[3],
            )
        return _last_round(_SBOX, (s0, s1, s2, s3), (0, 1, 2, 3), self._enc[self.rounds])

    def decrypt_block(self, block: bytes) -> bytes:
        t0, t1, t2, t3 = _DEC
        k = self._dec[0]
        s0, s1, s2, s3 = (int.from_bytes(block[4 * i : 4 * i + 4], "big") ^ k[i] for i in range(4))
        for r in range(1, self.rounds):
            k = self._dec[r]
            s0, s1, s2, s3 = (
                t0[s0 >> 24] ^ t1[(s3 >> 16) & 255] ^ t2[(s2 >> 8) & 255] ^ t3[s1 & 255] ^ k[0],
                t0[s1 >> 24] ^ t1[(s0 >> 16) & 255] ^ t2[(s3 >> 8) & 255] ^ t3[s2 & 255] ^ k[1],
                t0[s2 >> 24] ^ t1[(s1 >> 16) & 255] ^ t2[(s0 >> 8) & 255] ^ t3[s3 & 255] ^ k[2],
                t0[s3 >> 24] ^ t1[(s2 >> 16) & 255] ^ t2[(s1 >> 8) & 255] ^ t3[s0 & 255] ^ k[3],
            )
        return _last_round(_INV_SBOX, (s0, s1, s2, s3), (0, 3, 2, 1), self._dec[self.rounds])

    def decrypt_cbc(self, data: bytes, iv: bytes) -> bytes:
        """No padding is removed."""
        out = bytearray()
        previous = iv
        for start in range(0, len(data) - len(data) % 16, 16):
            block = data[start : start + 16]
            out += bytes(a ^ b for a, b in zip(self.decrypt_block(block), previous))
            previous = block
        return bytes(out)

    def encrypt_cbc(self, data: bytes, iv: bytes) -> bytes:
        """data must be a whole number of blocks; no padding is added."""
        out = bytearray()
        previous = iv
        for start in range(0, len(data), 16):
            previous = self.encrypt_block(bytes(a ^ b for a, b in zip(data[start : start + 16], previous)))
            out += previous
        return bytes(out)


def _sub_word(word: int) -> int:
    return (
        (_SBOX[word >> 24] << 24) | (_SBOX[(word >> 16) & 255] << 16)
        | (_SBOX[(word >> 8) & 255] << 8) | _SBOX[word & 255]
    )  # fmt: skip


def _inv_mix(word: int) -> int:
    # InvMixColumns of a column: the decryption tables applied to the S-box's output.
    return (
        _DEC[0][_SBOX[word >> 24]] ^ _DEC[1][_SBOX[(word >> 16) & 255]]
        ^ _DEC[2][_SBOX[(word >> 8) & 255]] ^ _DEC[3][_SBOX[word & 255]]
    )  # fmt: skip


def _last_round(box, state, order, key) -> bytes:
    """SubBytes and ShiftRows (or their inverses), without MixColumns."""
    out = bytearray(16)
    for column in range(4):
        a = state[(column + order[0]) % 4]
        b = state[(column + order[1]) % 4]
        c = state[(column + order[2]) % 4]
        d = state[(column + order[3]) % 4]
        word = (box[a >> 24] << 24) | (box[(b >> 16) & 255] << 16) | (box[(c >> 8) & 255] << 8) | box[d & 255]
        out[4 * column : 4 * column + 4] = (word ^ key[column]).to_bytes(4, "big")
    return bytes(out)
