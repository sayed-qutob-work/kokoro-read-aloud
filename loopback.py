"""Which account holds each end of a loopback TCP connection (Linux), and a
POST that goes only to a server this account runs.

127.0.0.1 is one address for every account on the machine. The server uses
the lookups to refuse another account's connection (AUDIT 2026-11-14). The
hotkey uses `post` to send a selection: it connects, asks the kernel who owns
the server's end of THIS connection, and sends on the same socket only if it
is us. Checking the port first and connecting after left a gap in which
another account could take it; and curl went through any proxy in the
environment (marketplace review, AUDIT 2026-12-12). This socket goes straight
to 127.0.0.1, so no proxy is involved.

    printf '{"text": "Hi"}' | python3 -B loopback.py http://127.0.0.1:5111/speak

The response body goes to stdout. Exit 0: a 2xx answer. 1: no server, a
timeout, or an HTTP error. 2: not a 127.0.0.1/localhost URL. 3: the server's
end belongs to another account, or 4: the kernel does not say whose it is;
nothing was sent for 2, 3 or 4. Stdlib only: it runs on the system Python.
"""

import http.client
import os
import socket
import struct
import sys
from urllib.parse import urlsplit


def uid_netlink(local, remote):
    """uid of the IPv4 TCP socket bound to `local` and connected to
    `remote` ((ip, port) pairs), or None if the kernel does not say."""
    def addr(ip):
        return socket.inet_aton(ip).ljust(16, b"\0")
    # struct inet_diag_req_v2: family, protocol, ext, pad, states, then the
    # inet_diag_sockid: ports and addresses big-endian, interface 0, and
    # INET_DIAG_NOCOOKIE. Without NLM_F_DUMP this is one exact lookup.
    req = struct.pack("=BBBxI", socket.AF_INET, socket.IPPROTO_TCP, 0, 0xFFFFFFFF)
    req += struct.pack("!HH16s16s", local[1], remote[1], addr(local[0]), addr(remote[0]))
    req += struct.pack("=III", 0, 0xFFFFFFFF, 0xFFFFFFFF)
    SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST, NETLINK_SOCK_DIAG = 20, 1, 4
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM,
                           NETLINK_SOCK_DIAG) as s:
            s.settimeout(1)
            s.send(struct.pack("=IHHII", 16 + len(req), SOCK_DIAG_BY_FAMILY,
                               NLM_F_REQUEST, 1, 0) + req)
            r = s.recv(4096)
    except (OSError, AttributeError):      # AttributeError: no AF_NETLINK (Windows)
        return None
    # the answer: nlmsghdr (16 bytes), then inet_diag_msg: family, state,
    # timer, retrans (4), the sockid (48), expires, rqueue, wqueue, uid.
    # Anything else (NLMSG_ERROR: no such socket, or no inet_diag) is None.
    if len(r) < 84 or struct.unpack_from("=H", r, 4)[0] != SOCK_DIAG_BY_FAMILY:
        return None
    return struct.unpack_from("=I", r, 16 + 4 + 48 + 12)[0]


def uid_proc(local, remote, table="/proc/net/tcp"):
    """The same, read from the kernel's socket table."""
    def hexaddr(ip, port):
        # the kernel prints the address as one native-endian word
        return "%08X:%04X" % (struct.unpack("=I", socket.inet_aton(ip))[0], port)
    key = f"{hexaddr(*local)} {hexaddr(*remote)} "
    try:
        with open(table) as f:
            for line in f:
                i = line.find(key)
                if i < 0:
                    continue
                # local rem st tx:rx tr:when retrnsmt uid
                fields = line[i:].split()
                if fields[2] != "06":      # TIME_WAIT: no owner left (uid 0)
                    return int(fields[6])
    except (OSError, ValueError, IndexError):
        pass
    return None


def socket_uid(local, remote):
    uid = uid_netlink(local, remote)
    return uid if uid is not None else uid_proc(local, remote)


class NotOurs(Exception):
    """The server's end is not this account's: nothing was sent."""
    def __init__(self, uid):
        super().__init__(f"port held by uid {uid}" if uid is not None
                         else "the kernel does not say who holds the port")
        self.uid = uid


def post(url, body, timeout=10):
    """POST JSON `body` (bytes) to a server this account runs ->
    (status, response bytes). NotOurs, ValueError or OSError: nothing sent."""
    u = urlsplit(url)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError(f"not a 127.0.0.1 URL: {url}")
    # always 127.0.0.1, where the server listens: localhost may resolve to
    # ::1 first, which another account could hold. Host keeps what was asked.
    conn = http.client.HTTPConnection("127.0.0.1", u.port or 80, timeout=timeout)
    try:
        conn.connect()
        # The server's end exists once connect returns: 0 of 90,000 lookups
        # missed it, 20,000 of them with every core busy (AUDIT 2026-12-12).
        uid = socket_uid(conn.sock.getpeername(), conn.sock.getsockname())
        if uid != os.getuid():
            raise NotOurs(uid)
        conn.request("POST", (u.path or "/") + (f"?{u.query}" if u.query else ""),
                     body, {"Host": u.netloc, "Content-Type": "application/json"})
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def main(argv):
    if len(argv) != 2:
        print("usage: loopback.py URL  (JSON body on stdin)", file=sys.stderr)
        return 2
    body = sys.stdin.buffer.read()
    try:
        status, resp = post(argv[1], body)
    except NotOurs as e:
        print(e, file=sys.stderr)
        return 3 if e.uid is not None else 4
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    except (OSError, http.client.HTTPException) as e:   # refused, timeout, bad answer
        print(e, file=sys.stderr)
        return 1
    sys.stdout.buffer.write(resp)
    return 0 if 200 <= status < 300 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
