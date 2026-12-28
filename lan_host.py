#!/usr/bin/env python3
"""Host Super Juice INC. on a local network without sudo or dependencies.

Each connection gets its own PTY running terminal_prototype.py in full-screen
mode and, by default, its own save folder under saves/lan/<player-ip>. This is
intended for a trusted home LAN only: there is no authentication or encryption.
"""

from __future__ import annotations

import argparse
import os
import re
import select
import signal
import socket
import sys
import time
from pathlib import Path

if os.name == "nt":
    sys.stderr.write("lan_host.py currently needs Linux or macOS.\n")
    raise SystemExit(1)

import fcntl
import pty
import struct
import termios

PROTOCOL = "SJI1"
DEFAULT_PORT = 4000
DEFAULT_MAX_CLIENTS = 8
MAX_HANDSHAKE_BYTES = 128
HANDSHAKE_TIMEOUT_SECONDS = 5.0
LEAVE_SCREEN = "\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l"


def encode_handshake(rows: int, cols: int) -> bytes:
    return f"{PROTOCOL} {int(rows)} {int(cols)}\n".encode("ascii")


def parse_handshake(line: bytes | str):
    if isinstance(line, bytes):
        try:
            line = line.decode("ascii")
        except UnicodeDecodeError:
            return None
    parts = line.strip().split()
    if len(parts) != 3 or parts[0] != PROTOCOL:
        return None
    try:
        rows = int(parts[1])
        cols = int(parts[2])
    except ValueError:
        return None
    if not (1 <= rows <= 1000 and 1 <= cols <= 1000):
        return None
    return rows, cols


def detect_local_ips() -> list[str]:
    addresses = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if address and not address.startswith("127."):
                addresses.add(address)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
            if address and not address.startswith("127."):
                addresses.add(address)
        finally:
            probe.close()
    except OSError:
        pass
    return sorted(addresses)


class Session:
    def __init__(self, sock, address, pid, master_fd):
        self.sock = sock
        self.address = address
        self.pid = pid
        self.master_fd = master_fd


class LanHost:
    def __init__(
        self,
        bind_host,
        port,
        game_path,
        max_clients=DEFAULT_MAX_CLIENTS,
        shared_saves=False,
    ):
        self.bind_host = bind_host
        self.requested_port = int(port)
        self.port = int(port)
        self.game_path = Path(game_path).resolve()
        self.max_clients = max(1, int(max_clients))
        self.shared_saves = bool(shared_saves)
        self.listener = None
        self.pending = {}
        self.sessions = {}
        self.running = False

    def player_save_dir(self, address_host):
        slug = re.sub(r"[^0-9A-Za-z_.-]", "_", str(address_host or ""))
        if not slug:
            slug = "player"
        return self.game_path.parent / "saves" / "lan" / slug

    def start(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.bind_host, self.requested_port))
        listener.listen(16)
        listener.setblocking(False)
        self.listener = listener
        self.port = listener.getsockname()[1]
        self.running = True

    def _spawn_game(self, rows, cols, address_host=None):
        game = self.game_path
        if not game.exists():
            raise FileNotFoundError(f"Game script not found: {game}")
        environment = os.environ.copy()
        environment.pop("SUPER_JUICE_CLASSIC", None)
        if self.shared_saves:
            environment.pop("SUPER_JUICE_DATA_DIR", None)
        else:
            data_dir = self.player_save_dir(address_host)
            data_dir.mkdir(parents=True, exist_ok=True)
            environment["SUPER_JUICE_DATA_DIR"] = str(data_dir)
        environment.update(
            {
                "TERM": "xterm-256color",
                "COLORTERM": "truecolor",
                "LANG": environment.get("LANG") or "C.UTF-8",
                "LC_ALL": environment.get("LC_ALL") or "C.UTF-8",
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        pid, master_fd = pty.fork()
        if pid == 0:
            try:
                os.chdir(str(game.parent))
                fcntl.ioctl(
                    0,
                    termios.TIOCSWINSZ,
                    struct.pack("HHHH", int(rows), int(cols), 0, 0),
                )
                os.execvpe(sys.executable, [sys.executable, str(game)], environment)
            except BaseException as exc:  # pragma: no cover - child failure path
                try:
                    os.write(2, f"Could not start game: {exc}\n".encode("utf-8"))
                except OSError:
                    pass
                os._exit(127)
        try:
            fcntl.ioctl(
                master_fd,
                termios.TIOCSWINSZ,
                struct.pack("HHHH", int(rows), int(cols), 0, 0),
            )
        except OSError:
            pass
        os.set_blocking(master_fd, False)
        return pid, master_fd

    def _close_pending(self, sock):
        self.pending.pop(sock, None)
        try:
            sock.close()
        except OSError:
            pass

    def _reject(self, sock, message):
        try:
            sock.sendall((message + "\n").encode("utf-8"))
        except OSError:
            pass
        self._close_pending(sock)

    def _accept(self):
        try:
            sock, address = self.listener.accept()
        except OSError:
            return
        sock.setblocking(False)
        self.pending[sock] = {
            "address": address,
            "data": b"",
            "deadline": time.monotonic() + HANDSHAKE_TIMEOUT_SECONDS,
        }

    def _handle_handshake(self, sock):
        pending = self.pending.get(sock)
        if pending is None:
            return
        try:
            chunk = sock.recv(MAX_HANDSHAKE_BYTES + 1)
        except BlockingIOError:
            return
        except OSError:
            self._close_pending(sock)
            return
        if not chunk:
            self._close_pending(sock)
            return
        pending["data"] += chunk
        data = pending["data"]
        if b"\n" not in data:
            if len(data) > MAX_HANDSHAKE_BYTES:
                self._reject(sock, "Handshake too long.")
            return
        line, extra = data.split(b"\n", 1)
        dimensions = parse_handshake(line)
        if dimensions is None:
            self._reject(sock, "Invalid handshake.")
            return
        if len(self.sessions) >= self.max_clients:
            self._reject(sock, "Server is full; try again shortly.")
            return
        rows, cols = dimensions
        address = pending["address"]
        self.pending.pop(sock, None)
        try:
            pid, master_fd = self._spawn_game(rows, cols, address[0])
        except OSError as exc:
            self._reject(sock, f"Could not start game: {exc}")
            return
        sock.setblocking(True)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        session = Session(sock, address, pid, master_fd)
        self.sessions[sock] = session
        print(
            f"Player connected from {address[0]}:{address[1]} "
            f"({cols}x{rows})",
            flush=True,
        )
        if extra:
            try:
                os.write(master_fd, extra)
            except OSError:
                self._close_session(sock)

    def _close_session(self, sock, terminate=True):
        session = self.sessions.pop(sock, None)
        if session is None:
            return
        print(
            f"Player disconnected from {session.address[0]}:{session.address[1]}",
            flush=True,
        )
        try:
            sock.close()
        except OSError:
            pass
        if session.pid is not None and terminate:
            try:
                os.killpg(session.pid, signal.SIGHUP)
            except OSError:
                try:
                    os.kill(session.pid, signal.SIGTERM)
                except OSError:
                    pass
        if session.master_fd >= 0:
            try:
                os.close(session.master_fd)
            except OSError:
                pass
            session.master_fd = -1
        self._reap_children()

    def _reap_children(self):
        for session in list(self.sessions.values()):
            if session.pid is None:
                continue
            try:
                waited_pid, _status = os.waitpid(session.pid, os.WNOHANG)
            except ChildProcessError:
                waited_pid = session.pid
            except OSError:
                continue
            if waited_pid == session.pid:
                session.pid = None

    def _handle_client_input(self, sock):
        session = self.sessions.get(sock)
        if session is None:
            return
        try:
            data = sock.recv(4096)
        except OSError:
            data = b""
        if not data:
            self._close_session(sock)
            return
        try:
            view = memoryview(data)
            while view:
                written = os.write(session.master_fd, view)
                view = view[written:]
        except OSError:
            self._close_session(sock)

    def _handle_game_output(self, session):
        try:
            data = os.read(session.master_fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._close_session(session.sock, terminate=False)
            return
        try:
            session.sock.sendall(data)
        except OSError:
            self._close_session(session.sock)

    def _expire_pending(self):
        now = time.monotonic()
        for sock, pending in list(self.pending.items()):
            if now >= pending["deadline"]:
                self._close_pending(sock)

    def serve_forever(self):
        if self.listener is None:
            raise RuntimeError("start() must be called before serve_forever()")
        try:
            while self.running:
                self._expire_pending()
                self._reap_children()
                read_fds = [self.listener]
                fd_map = {self.listener: ("accept", None)}
                for sock in self.pending:
                    read_fds.append(sock)
                    fd_map[sock] = ("handshake", sock)
                for sock, session in self.sessions.items():
                    read_fds.append(sock)
                    fd_map[sock] = ("client", sock)
                    if session.master_fd >= 0:
                        read_fds.append(session.master_fd)
                        fd_map[session.master_fd] = ("game", session)
                ready, _, _ = select.select(read_fds, [], [], 0.5)
                for fd in ready:
                    kind, payload = fd_map.get(fd, ("unknown", None))
                    if kind == "accept":
                        self._accept()
                    elif kind == "handshake":
                        self._handle_handshake(payload)
                    elif kind == "client":
                        self._handle_client_input(payload)
                    elif kind == "game":
                        self._handle_game_output(payload)
        except KeyboardInterrupt:
            print("\nStopping LAN host...", flush=True)
        finally:
            self.shutdown()

    def shutdown(self):
        self.running = False
        for sock in list(self.pending):
            self._close_pending(sock)
        for sock in list(self.sessions):
            self._close_session(sock)
        if self.listener is not None:
            try:
                self.listener.close()
            except OSError:
                pass
            self.listener = None


def print_banner(host: LanHost):
    display_host = host.bind_host
    if display_host in ("0.0.0.0", "::"):
        display_host = "all interfaces"
    print("Super Juice INC. LAN host", flush=True)
    print(f"Listening on {display_host}:{host.port} (LAN only)", flush=True)
    if host.bind_host in ("127.0.0.1", "localhost", "::1"):
        print("Bound to localhost only. On this computer run:", flush=True)
        print(f"  python3 lan_join.py 127.0.0.1 --port {host.port}", flush=True)
    else:
        local_ips = detect_local_ips()
        if local_ips:
            print("Players on this Wi-Fi can run:", flush=True)
            for address in local_ips:
                suffix = (
                    "" if host.port == DEFAULT_PORT else f" --port {host.port}"
                )
                print(f"  python3 lan_join.py {address}{suffix}", flush=True)
        else:
            print(
                "Find this computer's local IP (e.g. 192.168.x.x) and run:",
                flush=True,
            )
            suffix = "" if host.port == DEFAULT_PORT else f" --port {host.port}"
            print(f"  python3 lan_join.py <local-ip>{suffix}", flush=True)
    if host.port != DEFAULT_PORT and host.bind_host not in (
        "127.0.0.1",
        "localhost",
        "::1",
    ):
        print(f"Use --port {host.port} with lan_join.py.", flush=True)
    print("No authentication or encryption: use only on your home network.", flush=True)
    if host.shared_saves:
        print("All players share this computer's saves/ui_settings.", flush=True)
    else:
        print(
            "Each player gets separate saves under saves/lan/<ip> "
            "(use --shared-saves to share).",
            flush=True,
        )
    print("Resize your terminal to at least 76x22 before connecting.", flush=True)
    print("Press Ctrl-C to stop.", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Host Super Juice INC. for devices on your local network."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"TCP port to listen on (default {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--bind",
        default="0.0.0.0",
        help="address to bind (default 0.0.0.0; use 127.0.0.1 for local only)",
    )
    parser.add_argument(
        "--game",
        default=str(Path(__file__).resolve().with_name("terminal_prototype.py")),
        help="path to terminal_prototype.py",
    )
    parser.add_argument(
        "--max-clients",
        type=int,
        default=DEFAULT_MAX_CLIENTS,
        help=f"maximum concurrent players (default {DEFAULT_MAX_CLIENTS})",
    )
    parser.add_argument(
        "--shared-saves",
        action="store_true",
        help="share this computer's saves/settings with all LAN players",
    )
    args = parser.parse_args(argv)
    game_path = Path(args.game).resolve()
    if not game_path.is_file():
        parser.error(f"game script not found: {game_path}")
    host = LanHost(
        args.bind,
        args.port,
        game_path,
        args.max_clients,
        shared_saves=args.shared_saves,
    )
    try:
        host.start()
    except OSError as exc:
        print(
            f"Could not listen on {args.bind}:{args.port}: {exc}",
            file=sys.stderr,
        )
        return 1
    def stop_cleanly(_signum, _frame):
        raise KeyboardInterrupt

    for signal_name in ("SIGTERM", "SIGHUP"):
        signum = getattr(signal, signal_name, None)
        if signum is not None:
            try:
                signal.signal(signum, stop_cleanly)
            except (OSError, ValueError):
                pass

    print_banner(host)
    host.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
