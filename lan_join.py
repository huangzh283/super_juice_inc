#!/usr/bin/env python3
"""Join a Super Juice INC. LAN host from an interactive terminal."""

from __future__ import annotations

import argparse
import os
import select
import shutil
import socket
import sys

if os.name != "nt":
    import termios
    import tty

PROTOCOL = "SJI1"
DEFAULT_PORT = 4000
LEAVE_SCREEN = "\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l"


def encode_handshake(rows: int, cols: int) -> bytes:
    return f"{PROTOCOL} {int(rows)} {int(cols)}\n".encode("ascii")


def _write_all(fd: int, data: bytes):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("write failed")
        view = view[written:]


def run_connection(stdin_fd: int, sock: socket.socket):
    while True:
        readable, _, _ = select.select([stdin_fd, sock], [], [])
        for ready in readable:
            if ready == sock:
                try:
                    data = sock.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                _write_all(1, data)
            else:
                try:
                    data = os.read(stdin_fd, 4096)
                except OSError:
                    return
                if not data:
                    return
                try:
                    sock.sendall(data)
                except OSError:
                    return


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Play Super Juice INC. on a host on your local network."
    )
    parser.add_argument("host", help="IP address or hostname of the LAN host")
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"TCP port of the LAN host (default {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="connection timeout in seconds (default 5)",
    )
    args = parser.parse_args(argv)

    if os.name == "nt":
        print(
            "lan_join.py currently needs Linux or macOS. On Windows, use WSL "
            "or try SSH once enabled.",
            file=sys.stderr,
        )
        return 1
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("lan_join.py needs an interactive terminal.", file=sys.stderr)
        return 1

    try:
        columns, lines = shutil.get_terminal_size((80, 24))
    except OSError:
        columns, lines = 80, 24
    if columns < 76 or lines < 22:
        print(
            f"Note: terminal is {columns}x{lines}; the full-screen UI needs "
            "at least 76x22.",
            file=sys.stderr,
        )

    try:
        sock = socket.create_connection((args.host, args.port), timeout=args.timeout)
    except OSError as exc:
        print(
            f"Could not connect to {args.host}:{args.port}: {exc}",
            file=sys.stderr,
        )
        return 1
    sock.settimeout(None)
    try:
        sock.sendall(encode_handshake(lines, columns))
    except OSError as exc:
        print(f"Could not start session: {exc}", file=sys.stderr)
        try:
            sock.close()
        except OSError:
            pass
        return 1

    stdin_fd = sys.stdin.fileno()
    saved_attrs = None
    try:
        saved_attrs = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)
        run_connection(stdin_fd, sock)
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        try:
            print(f"Connection error: {exc}", file=sys.stderr)
        except OSError:
            pass
    finally:
        try:
            _write_all(1, LEAVE_SCREEN.encode("ascii"))
        except OSError:
            pass
        if saved_attrs is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved_attrs)
            except OSError:
                pass
        try:
            sock.close()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
