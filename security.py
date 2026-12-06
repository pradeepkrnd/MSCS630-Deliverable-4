"""Local demo accounts and a permission-checked virtual filesystem."""
from dataclasses import dataclass
from getpass import GetPassWarning, getpass
from hashlib import pbkdf2_hmac
from hmac import compare_digest
import posixpath
import sys
import time
import warnings

ITERATIONS = 600_000
MAX_FILE_BYTES = 65_536


@dataclass(frozen=True)
class Account:
    name: str
    role: str

    @property
    def home(self):
        return f"/home/{self.name}"


def password_digest(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)


# Demo verifiers. The README lists the corresponding disposable credentials.
VERIFIERS = {
    "admin": ("admin", "3523ac414bdc950e9399e2b8d20c984d", "c016a55415f7cca2893525fd6e10f835f9fcb7c7b0b2435bf2b1bd5883ee11e3"),
    "pradeepk": ("standard", "1ce7f96dc05b0c069ec22bca2faf3f2e", "9e12e2b2941bc3631f1bfd70bfecb5e5c19b133ef58a5a75ec563a0ca4ee434b"),
}
DUMMY = ("", "f6acc7a77d1cf29a0243caaddbe28875", "0" * 64)


def authenticate(name, password):
    role, salt, expected = VERIFIERS.get(name, DUMMY)
    if len(password) > 1024:
        return None
    matched = compare_digest(password_digest(password, bytes.fromhex(salt)),
                             bytes.fromhex(expected))
    return Account(name, role) if role and matched else None


def login():
    if not sys.stdin.isatty():
        raise ValueError("An interactive terminal is required for login")
    for attempt in range(3):
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            name = input("Username: ").strip()
            password = getpass("Password: ")
        account = authenticate(name, password)
        if account:
            return account
        print("Authentication failed.", flush=True)
        if attempt < 2:
            time.sleep(0.25)
    raise ValueError("Login closed after three failed attempts")


@dataclass
class Node:
    owner: str
    mode: int
    kind: str = "file"
    content: str = ""
    modified: float = 0


class FileSystem:
    """One in-memory tree shared by authenticated sessions in this shell instance."""

    def __init__(self):
        self.nodes = {
            "/": Node("admin", 0o755, "directory"),
            "/bin": Node("admin", 0o755, "directory"),
            "/bin/sleep": Node("admin", 0o755, "worker"),
            "/home": Node("admin", 0o755, "directory"),
            "/home/admin": Node("admin", 0o700, "directory"),
            "/home/pradeepk": Node("pradeepk", 0o700, "directory"),
            "/shared": Node("admin", 0o755, "directory"),
            "/shared/notes.txt": Node("admin", 0o644, content="Shell project notes\n"),
            "/shared/events.log": Node("admin", 0o644, content=
                "info startup\nerror zeta\nwarn queue\nerror alpha\n"),
            "/system": Node("admin", 0o755, "directory"),
            "/system/config.txt": Node("admin", 0o644, content="mode=standard\n"),
            "/system/private.txt": Node("admin", 0o600, content="admin-only settings\n"),
            "/system/health": Node("admin", 0o750, "report", "System health: OK\n"),
        }

    @staticmethod
    def check(account, path, node, rights):
        # Owner and other classes. The admin role has no implicit bit bypass.
        bits = node.mode >> 6 if account.name == node.owner else node.mode
        for label, flag in (("read", 4), ("write", 2), ("execute", 1)):
            if rights & flag and not bits & flag:
                raise PermissionError(f"{label} denied for {path}")

    def resolve(self, account, cwd, path, *, missing=False):
        if not path or any(ord(char) < 32 or ord(char) == 127 for char in path):
            raise ValueError("Invalid path")
        if path == "~" or path.startswith("~/"):
            path = account.home + path[1:]
        current = "/" if path.startswith("/") else cwd
        parts = path.split("/")
        for index, part in enumerate(parts):
            if not part:
                continue
            parent = self.nodes[current]
            if parent.kind != "directory":
                raise NotADirectoryError(current)
            self.check(account, current, parent, 1)
            if part == ".":
                continue
            if part == "..":
                current = posixpath.dirname(current)
                continue
            current = posixpath.join(current, part)
            if current not in self.nodes and not (missing and index == len(parts) - 1):
                raise FileNotFoundError(current)
        if path.endswith("/") and self.nodes[current].kind != "directory":
            raise NotADirectoryError(current)
        return current

    def require(self, account, path, rights=0, kind=None):
        node = self.nodes[path]
        if kind and node.kind != kind:
            raise ValueError(f"{path} must be a {kind}")
        self.check(account, path, node, rights)
        return node

    def list(self, account, path):
        self.require(account, path, 5, "directory")
        names = (posixpath.basename(name) for name in self.nodes
                 if name != path and posixpath.dirname(name) == path)
        return "".join(f"{name}\n" for name in sorted(names))

    def create(self, account, path, kind):
        if path in self.nodes:
            raise FileExistsError(path)
        if len(self.nodes) >= 512:
            raise ValueError("Filesystem entry limit reached")
        self.require(account, posixpath.dirname(path), 3, "directory")
        self.nodes[path] = Node(account.name, 0o700 if kind == "directory" else 0o600,
                                kind, modified=time.time())

    def remove(self, account, path, kind, cwd):
        if path == "/" or path == cwd or cwd.startswith(path + "/"):
            raise ValueError(f"Cannot remove active directory {path}")
        self.require(account, posixpath.dirname(path), 3, "directory")
        self.require(account, path, 2, kind)
        if kind == "directory" and any(name.startswith(path + "/") for name in self.nodes):
            raise OSError(f"Directory not empty: {path}")
        del self.nodes[path]

    def chmod(self, account, path, mode):
        node = self.require(account, path)
        if account.role != "admin" and node.owner != account.name:
            raise PermissionError(f"chmod denied for {path}")
        if len(mode) != 3 or any(char not in "01234567" for char in mode):
            raise ValueError("Mode must be three octal digits")
        if path in {"/", "/home"} and (int(mode[0]) % 2 == 0 or int(mode[-1]) % 2 == 0):
            raise ValueError("Root and /home must remain traversable")
        node.mode = int(mode, 8)
