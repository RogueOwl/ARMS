"""Reading the XFA form template out of a PDF, for arms.xfa.

Only what that needs: no full parser. Every stream object in the file is
decrypted and inflated in turn until one holds the template, so the
cross-reference table, which updated files spread over several sections, can
be left alone. Encrypted PDFs are read when they open without a password, as
the Army's forms do (RC4, AES-128 and AES-256, PDF security revisions 2-6).
"""

from __future__ import annotations

import hashlib
import re
import zlib

from arms.aes import AES

_PADDING = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
_OBJECT = re.compile(rb"(?<![0-9])(\d+)\s+(\d+)\s+obj\b")
_MAX_INFLATED = 50_000_000  # bytes, for one stream


class PDFReadError(Exception):
    """The message is fit to show to the user."""


def xfa_template(data: bytes) -> bytes | None:
    """The XFA template of a PDF form (its <template> element, as XML), or
    None if it has none. Raises PDFReadError if it can't be read."""
    return xfa_packets(data)[0]


def xfa_packets(data: bytes) -> tuple[bytes | None, bytes | None]:
    """The XFA template and datasets (what was typed into the form) of a PDF,
    as XML, each None if it isn't there. Raises PDFReadError if they can't
    be read."""
    decrypt = _decrypter(data)
    template = datasets = None
    for number, generation, body in _streams(data):
        try:
            content = _inflate(decrypt(number, generation, body[1]), body[0])
        except (zlib.error, ValueError):
            continue
        if content is None:
            continue
        # The last of each is the newest, as saving appends to the file.
        start = re.search(rb"<template[\s>]", content)
        if start and b"xfa-template" in content[start.start() : start.start() + 200]:
            end = re.search(rb"</template\s*>", content, re.S)
            if end and end.start() > start.start():
                template = content[start.start() : end.end()]
        start = re.search(rb"<xfa:datasets[\s>]", content)
        if start:
            end = re.search(rb"</xfa:datasets\s*>", content, re.S)
            if end and end.start() > start.start():
                datasets = content[start.start() : end.end()]
    return template, datasets


def _streams(data: bytes):
    """(object number, generation, (stream dictionary, raw stream)) of each stream object."""
    for match in _OBJECT.finditer(data):
        start = match.end()
        keyword = data.find(b"stream", start, start + 100_000)
        end_object = data.find(b"endobj", start, start + 100_000)
        if keyword < 0 or (0 <= end_object < keyword):
            continue
        dictionary = data[start:keyword]
        body_start = keyword + len(b"stream")
        if data[body_start : body_start + 2] == b"\r\n":
            body_start += 2
        elif data[body_start : body_start + 1] in (b"\n", b"\r"):
            body_start += 1
        length = re.search(rb"/Length\s+(\d+)(\s+\d+\s+R)?", dictionary)
        if length and not length.group(2):
            body_end = body_start + int(length.group(1))
        else:
            body_end = data.find(b"endstream", body_start)
            if body_end < 0:
                continue
            while body_end > body_start and data[body_end - 1] in b"\r\n":
                body_end -= 1
        yield int(match.group(1)), int(match.group(2)), (dictionary, data[body_start:body_end])


def _inflate(raw: bytes, dictionary: bytes) -> bytes | None:
    filters = re.findall(rb"/(\w+)", (re.search(rb"/Filter\s*(\[[^\]]*\]|/\w+)", dictionary) or [b"", b""])[1])
    if any(name not in (b"FlateDecode", b"Fl") for name in filters):
        return None  # images and such; templates are always Flate or plain
    for _ in filters:
        raw = zlib.decompressobj().decompress(raw, _MAX_INFLATED)
    return raw


# --- Encryption ---


def _decrypter(data: bytes):
    """A function (object number, generation, raw) -> plain, for the file's encryption."""
    trailer = data[data.rfind(b"/Encrypt") - 2000 :] if b"/Encrypt" in data else b""
    reference = re.search(rb"/Encrypt\s+(\d+)\s+(\d+)\s+R", trailer)
    if not reference:
        return lambda number, generation, raw: raw
    dictionary = _object(data, int(reference.group(1)))
    if dictionary is None:
        raise PDFReadError("The PDF's encryption settings are missing.")
    ids = re.search(rb"/ID\s*\[\s*(<[0-9A-Fa-f\s]*>|\((?:\\.|[^\\)])*\))", trailer)
    first_id = _string_value(ids.group(1)) if ids else b""
    version = _number(dictionary, b"V", 0)
    revision = _number(dictionary, b"R", 2)
    method = b"V2"
    if version >= 4:
        stream_filter = re.search(rb"/StmF\s*/(\w+)", dictionary)
        if stream_filter and stream_filter.group(1) == b"Identity":
            return lambda number, generation, raw: raw
        found = re.search(rb"/CFM\s*/(\w+)", dictionary)
        method = found.group(1) if found else b"V2"
    if revision >= 5:
        key = _key_aes256(dictionary, revision)
        cipher = AES(key)
        return lambda number, generation, raw: _aes(cipher, raw)
    key = _key_md5(dictionary, revision, first_id, version)

    def decrypt(number: int, generation: int, raw: bytes) -> bytes:
        salt = b"sAlT" if method == b"AESV2" else b""
        object_key = hashlib.md5(
            key + number.to_bytes(4, "little")[:3] + generation.to_bytes(4, "little")[:2] + salt
        ).digest()[: min(len(key) + 5, 16)]
        if method == b"AESV2":
            return _aes(AES(object_key), raw)
        return _rc4(object_key, raw)

    return decrypt


def _aes(cipher: AES, raw: bytes) -> bytes:
    if len(raw) < 32:
        return b""
    plain = cipher.decrypt_cbc(raw[16:], raw[:16])
    pad = plain[-1] if plain else 0
    return plain[:-pad] if 1 <= pad <= 16 else plain


def _key_md5(dictionary: bytes, revision: int, first_id: bytes, version: int) -> bytes:
    """The file key for the empty user password (PDF algorithms 2 and 6)."""
    owner, user = _string(dictionary, b"O"), _string(dictionary, b"U")
    permissions = _number(dictionary, b"P", 0) & 0xFFFFFFFF
    length = _number(dictionary, b"Length", 40) // 8 if version >= 2 else 5
    if version >= 4:
        length = 16
    material = _PADDING + owner[:32] + permissions.to_bytes(4, "little") + first_id
    if revision >= 4 and re.search(rb"/EncryptMetadata\s+false", dictionary):
        material += b"\xff\xff\xff\xff"
    key = hashlib.md5(material).digest()
    if revision >= 3:
        for _ in range(50):
            key = hashlib.md5(key[:length]).digest()
    key = key[:length]
    # Check it against /U, which an empty password has to produce.
    if revision == 2:
        valid = _rc4(key, _PADDING) == user[:32]
    else:
        check = hashlib.md5(_PADDING + first_id).digest()
        for i in range(20):
            check = _rc4(bytes(b ^ i for b in key), check)
        valid = check == user[:16]
    if not valid:
        raise PDFReadError("The PDF is protected with a password.")
    return key


def _key_aes256(dictionary: bytes, revision: int) -> bytes:
    user, user_key = _string(dictionary, b"U"), _string(dictionary, b"UE")
    if len(user) < 48 or len(user_key) < 32:
        raise PDFReadError("The PDF's encryption settings are damaged.")
    if _hash_r6(b"", user[32:40], revision) != user[:32]:
        raise PDFReadError("The PDF is protected with a password.")
    intermediate = _hash_r6(b"", user[40:48], revision)
    return AES(intermediate).decrypt_cbc(user_key[:32], bytes(16))


def _hash_r6(password: bytes, salt: bytes, revision: int) -> bytes:
    """PDF 2.0's algorithm 2.B (or plain SHA-256 for revision 5), for the
    user password: no /U data goes in."""
    k = hashlib.sha256(password + salt).digest()
    if revision == 5:
        return k
    round_number = 0
    while True:
        block = (password + k) * 64
        e = AES(k[:16]).encrypt_cbc(block, k[16:32])
        k = (hashlib.sha256, hashlib.sha384, hashlib.sha512)[sum(e[:16]) % 3](e).digest()
        round_number += 1
        if round_number >= 64 and e[-1] <= round_number - 32:
            return k[:32]


def _rc4(key: bytes, data: bytes) -> bytes:
    state = list(range(256))
    j = 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) & 255
        state[i], state[j] = state[j], state[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 255
        j = (j + state[i]) & 255
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) & 255])
    return bytes(out)


# --- Plain values ---


def _object(data: bytes, number: int) -> bytes | None:
    found = None
    for match in re.finditer(rb"(?<![0-9])%d\s+\d+\s+obj\b" % number, data):
        end = data.find(b"endobj", match.end())
        if end > 0:
            found = data[match.end() : end]  # the last one is the newest
    return found


def _number(dictionary: bytes, key: bytes, default: int) -> int:
    found = re.search(rb"/" + key + rb"\s+(-?\d+)", dictionary)
    return int(found.group(1)) if found else default


def _string(dictionary: bytes, key: bytes) -> bytes:
    found = re.search(rb"/" + key + rb"\s*(<[0-9A-Fa-f\s]*>|\((?:\\.|[^\\)])*\))", dictionary, re.S)
    if not found:
        raise PDFReadError("The PDF's encryption settings are damaged.")
    return _string_value(found.group(1))


def _string_value(token: bytes) -> bytes:
    if token.startswith(b"<"):
        digits = re.sub(rb"\s", b"", token[1:-1])
        return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
    out, i, raw = bytearray(), 0, token[1:-1]
    while i < len(raw):
        byte = raw[i]
        if byte != 0x5C:
            out.append(byte)
            i += 1
            continue
        i += 1
        if i >= len(raw):
            break
        escaped = raw[i]
        if 0x30 <= escaped <= 0x37:
            end = i
            while end < i + 3 and end < len(raw) and 0x30 <= raw[end] <= 0x37:
                end += 1
            out.append(int(raw[i:end], 8) & 0xFF)
            i = end
            continue
        if escaped in b"\r\n":  # a line continuation
            i += 1 + (escaped == 0x0D and raw[i + 1 : i + 2] == b"\n")
            continue
        out.append({0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}.get(escaped, escaped))
        i += 1
    return bytes(out)
