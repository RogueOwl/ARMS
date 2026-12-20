"""Copies files to and from an Android phone or tablet connected by USB.

Phones don't act as a drive. They use MTP: numbered requests and replies over
two USB endpoints. This is only the small part of it needed here, over
Linux's usbfs, so it needs no extra package. Everything here blocks.

arms-dedicated runs this module as root to fetch a new ARMS package, see main().
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import fnmatch
import os
import struct
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

USB_DEVICES = Path("/sys/bus/usb/devices")

_COMMAND, _DATA, _RESPONSE = 1, 2, 3  # container types
_OPEN_SESSION, _CLOSE_SESSION = 0x1002, 0x1003
_GET_STORAGE_IDS, _GET_OBJECT_HANDLES, _GET_OBJECT_INFO = 0x1004, 0x1007, 0x1008
_GET_OBJECT, _SEND_OBJECT_INFO, _SEND_OBJECT = 0x1009, 0x100C, 0x100D
_GET_STORAGE_INFO = 0x1005
_OK, _SESSION_ALREADY_OPEN = 0x2001, 0x201E
_UNDEFINED, _FOLDER = 0x3000, 0x3001  # object formats
_MAX_FETCH = 200_000_000  # bytes; packages are a few million
_CHUNK = 16384  # the most that usbfs takes everywhere; a multiple of any packet size

_MESSAGES = {
    0x200C: "The phone is full.",
    0x200E: "The phone doesn't allow saving files.",
    0x200F: "The phone doesn't allow saving files.",
    0x2013: "The phone's storage isn't available. Unlock it and try again.",
}


class MtpError(Exception):
    """The message is fit to show to the user."""


@dataclass
class Phone:
    interface: str  # in USB_DEVICES, such as 1-2:1.0
    name: str


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def _offers_mtp(interface: Path, device: Path) -> bool:
    if name := _read(interface / "interface"):
        return "MTP" in name
    # Unnamed. Cameras and iPhones (05ac) use the same class for photos only.
    kind = [_read(interface / f"bInterface{part}") for part in ("Class", "SubClass", "Protocol")]
    return kind == ["06", "01", "01"] and _read(device / "idVendor") != "05ac"


def phones() -> list[Phone]:
    """Connected devices set to file transfer. A phone that's only charging
    doesn't offer MTP. Also in packaging/arms-dedicated (phone_access)."""
    found = []
    for folder in sorted(USB_DEVICES.glob("*:*")):
        device = USB_DEVICES / folder.name.split(":")[0]
        if _offers_mtp(folder, device):
            maker, product = _read(device / "manufacturer"), _read(device / "product")
            if maker.lower() not in product.lower():
                product = f"{maker} {product}"
            found.append(Phone(folder.name, product.replace("_", " ").strip() or "Phone"))
    return found


def send_file(phone: Phone, path: Path) -> None:
    """Copy a file into the phone's Download folder. Some phones replace a file
    that has the same name, so give it one that won't be there yet."""
    _use(phone, lambda connection: connection.send_file(path))


def fetch_files(phone: Phone, pattern: str, folder: Path) -> None:
    """Copy the files in the phone's Download folder whose names match pattern,
    such as arms-tui*.deb. They're numbered instead of keeping those names,
    which could be anything."""
    _use(phone, lambda connection: connection.fetch_files(pattern, folder))


@dataclass
class Entry:
    """A file or folder on a phone, for browsing."""

    storage: int
    handle: int  # ROOT for the top of a storage
    is_folder: bool
    size: int
    name: str


ROOT = 0xFFFFFFFF


def storages(phone: Phone) -> list[Entry]:
    """The phone's storages, as folders: the built-in one, then any SD card."""
    return _use(phone, lambda connection: connection.storages())


def list_folder(phone: Phone, folder: Entry) -> list[Entry]:
    return _use(phone, lambda connection: connection.list_folder(folder))


def fetch_entries(phone: Phone, entries: list[Entry], folder: Path) -> list[Path]:
    """Copy these files, as list_folder() gave them, into folder. They're
    numbered, as their names could be anything. Raises MtpError if one
    changed since it was listed."""
    return _use(phone, lambda connection: connection.fetch_entries(entries, folder))


def _use(phone: Phone, action: Callable[[_Connection], object]):
    try:
        connection = _Connection(phone)
        try:
            return action(connection)
        finally:
            connection.close()
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            message = "ARMS isn't allowed to use the phone."
        elif exc.errno == errno.EBUSY:
            message = "Another program is using the phone."
        elif exc.errno == errno.ETIMEDOUT:
            message = "The phone didn't respond. Unlock it, plug it in again and retry."
        else:
            message = "The connection to the phone was lost. Plug it in again and retry."
        raise MtpError(message) from None
    except (struct.error, IndexError):
        raise MtpError("The phone sent an answer that ARMS doesn't understand.") from None


class _BulkTransfer(ctypes.Structure):
    _fields_ = [
        ("endpoint", ctypes.c_uint), ("length", ctypes.c_uint),
        ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p),
    ]  # fmt: skip


def _ioctl_number(direction: int, number: int, size: int) -> int:
    return direction << 30 | size << 16 | ord("U") << 8 | number


_BULK = _ioctl_number(3, 2, ctypes.sizeof(_BulkTransfer))
_CLAIM, _RELEASE = _ioctl_number(2, 15, 4), _ioctl_number(2, 16, 4)


class _Connection:
    def __init__(self, phone: Phone) -> None:
        folder = USB_DEVICES / phone.interface
        device = USB_DEVICES / phone.interface.split(":")[0]
        self._in = self._out = None
        for endpoint in folder.glob("ep_*"):
            if _read(endpoint / "type") == "Bulk":
                address = int(_read(endpoint / "bEndpointAddress"), 16)
                if address & 0x80:
                    self._in = address
                else:
                    self._out = address
                    self._packet = int(_read(endpoint / "wMaxPacketSize"), 16)
        if self._in is None or self._out is None:  # unplugged since it was listed
            raise OSError(errno.ENODEV, "")
        self._transaction = 0
        bus, number = int(_read(device / "busnum")), int(_read(device / "devnum"))
        self._interface = struct.pack("I", int(_read(folder / "bInterfaceNumber"), 16))
        self._fd = os.open(f"/dev/bus/usb/{bus:03}/{number:03}", os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.ioctl(self._fd, _CLAIM, self._interface)
            # Already open if a program was stopped while using the phone.
            self._request(_OPEN_SESSION, 1, accept=(_OK, _SESSION_ALREADY_OPEN))
        except BaseException:
            os.close(self._fd)
            raise

    def close(self) -> None:
        try:
            self._request(_CLOSE_SESSION)
            fcntl.ioctl(self._fd, _RELEASE, self._interface)
        except (OSError, MtpError, struct.error):
            pass  # unplugged; what matters has been reported already
        finally:
            os.close(self._fd)

    def _storages(self) -> list[int]:
        storages = self._numbers(_GET_STORAGE_IDS)
        # A slot without a card in it has 0 in the lower half.
        storages = [storage for storage in storages if storage & 0xFFFF]
        if not storages:
            raise MtpError("Unlock the phone, choose File transfer in its USB notification, and try again.")
        return storages

    def _storage(self) -> int:
        return self._storages()[0]  # the built-in one comes before any SD card

    def storages(self) -> list[Entry]:
        found = []
        for number, storage in enumerate(self._storages(), 1):
            try:
                # After its type, file system, access (2 bytes each), capacity,
                # free space (8 each) and free objects (4): its description.
                name = _string(self._request(_GET_STORAGE_INFO, storage), 26)
            except (MtpError, struct.error, IndexError):
                name = ""
            found.append(Entry(storage, ROOT, True, 0, name or f"Storage {number}"))
        return found

    def list_folder(self, folder: Entry) -> list[Entry]:
        return [
            Entry(folder.storage, handle, format == _FOLDER, size, name)
            for handle, format, size, name in self._list(folder.storage, folder.handle)
        ]

    def fetch_entries(self, entries: list[Entry], folder: Path) -> list[Path]:
        paths = []
        for entry in entries:
            info = self._request(_GET_OBJECT_INFO, entry.handle)
            format, _, size = struct.unpack_from("<HHI", info, 4)
            # Numbers can be given to other files once the phone was unplugged.
            if (format == _FOLDER, size, _string(info, 52)) != (False, entry.size, entry.name):
                raise MtpError(f"{entry.name} changed on the phone. Choose Look Again.")
            if size > _MAX_FETCH:
                raise MtpError(f"{entry.name} is too big to copy.")
            data = self._request(_GET_OBJECT, entry.handle)
            if len(data) != size:
                raise OSError(errno.EIO, "")  # cut off
            path = folder / str(len(paths) + 1)
            path.write_bytes(data)
            paths.append(path)
        return paths

    def send_file(self, path: Path) -> None:
        storage = self._storage()
        parent = self._download_folder(storage)
        size = path.stat().st_size
        info = struct.pack(
            "<IHHIHIIIIIIIHII", storage, _UNDEFINED, 0, size, 0, 0, 0, 0, 0, 0, 0, parent, 0, 0, 0
        )  # fmt: skip
        name = path.name.encode("utf-16-le") + b"\0\0"
        info += bytes([len(name) // 2]) + name + b"\0\0\0"  # no dates or keywords
        self._request(_SEND_OBJECT_INFO, storage, parent, data=info)
        with path.open("rb") as file:
            self._request(_SEND_OBJECT, data=file, size=size)

    def _download_folder(self, storage: int) -> int:
        for handle, format, _, name in self._list(storage, ROOT):
            if format == _FOLDER and name.lower() == "download":
                return handle
        return ROOT

    def _list(self, storage: int, parent: int) -> Iterator[tuple[int, int, int, str]]:
        """(handle, format, size, name) of everything in a folder."""
        for handle in self._numbers(_GET_OBJECT_HANDLES, storage, 0, parent):
            info = self._request(_GET_OBJECT_INFO, handle)
            format, _, size = struct.unpack_from("<HHI", info, 4)
            yield handle, format, size, _string(info, 52)

    def fetch_files(self, pattern: str, folder: Path) -> None:
        storage = self._storage()
        number = 0
        for handle, format, size, name in self._list(storage, self._download_folder(storage)):
            if format != _FOLDER and size <= _MAX_FETCH and fnmatch.fnmatchcase(name, pattern):
                number += 1
                data = self._request(_GET_OBJECT, handle)
                if len(data) != size:
                    raise OSError(errno.EIO, "")  # cut off
                (folder / pattern.replace("*", f"-{number}")).write_bytes(data)

    def _numbers(self, *request: int) -> list[int]:
        data = self._request(*request)
        return list(struct.unpack_from(f"<{struct.unpack_from('<I', data)[0]}I", data, 4))

    def _request(self, code: int, *parameters: int, data=None, size: int = 0, accept=(_OK,)) -> bytes:
        """Send a request, along with data (bytes, or an open file of that size)
        if there is any. Returns the data it's answered with."""
        transaction = self._transaction
        self._transaction += 1
        self._write(
            struct.pack("<IHHI", 12 + 4 * len(parameters), _COMMAND, code, transaction)
            + struct.pack(f"<{len(parameters)}I", *parameters)
        )
        if isinstance(data, bytes):
            self._write(struct.pack("<IHHI", 12 + len(data), _DATA, code, transaction) + data)
        elif data is not None:
            left = size
            block = struct.pack("<IHHI", 12 + size, _DATA, code, transaction)
            while True:
                part = data.read(min(left, _CHUNK - len(block)))
                left -= len(part)
                block += part
                if not left or not part:
                    break
                self._bulk(self._out, block)
                block = b""
            self._write(block)
        answer = b""
        while True:
            kind, result, number, content = self._read_container()
            if number != transaction:
                continue  # left over from a program that was stopped
            if kind == _DATA:
                answer = content
            elif kind == _RESPONSE:
                if result not in accept:
                    raise MtpError(_MESSAGES.get(result, f"The phone refused the file (code {result:04X})."))
                return answer

    def _write(self, block: bytes) -> None:
        """The end of a container, which is marked by a packet that isn't full."""
        self._bulk(self._out, block)
        if block and len(block) % self._packet == 0:
            self._bulk(self._out, b"")

    def _read_container(self) -> tuple[int, int, int, bytes]:
        block = bytearray()
        while not block:  # an empty packet may end the previous one
            block = bytearray(self._bulk(self._in))
        length, kind, code, transaction = struct.unpack_from("<IHHI", block)
        while len(block) < length:
            part = self._bulk(self._in)
            if not part:
                break
            block += part
        return kind, code, transaction, bytes(block[12:length])

    def _bulk(self, endpoint: int, block: bytes | None = None) -> bytes:
        """Write a block of up to _CHUNK bytes, or read one if it's None."""
        buffer = ctypes.create_string_buffer(block or b"", _CHUNK)
        length = _CHUNK if block is None else len(block)
        # 30 s, as a phone may only answer once the whole file has been stored.
        transfer = _BulkTransfer(endpoint, length, 30_000, ctypes.addressof(buffer))
        done = fcntl.ioctl(self._fd, _BULK, transfer)
        return buffer.raw[:done]


def _string(data: bytes, offset: int) -> str:
    """An MTP string: its length in characters, with the final 0, then UTF-16."""
    return data[offset + 1 : offset + 1 + data[offset] * 2].decode("utf-16-le", "replace").rstrip("\0")


def main() -> None:
    """python -m arms.mtp INTERFACE PATTERN FOLDER, for arms-dedicated."""
    interface, pattern, folder = sys.argv[1:]
    for phone in phones():
        if phone.interface == interface:
            try:
                fetch_files(phone, pattern, Path(folder))
            except MtpError as exc:
                sys.exit(f"error: {exc}")
            return
    sys.exit("error: The phone isn't connected any more. Choose Look Again.")


if __name__ == "__main__":
    main()
