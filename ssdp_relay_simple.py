#!/usr/bin/env python3
"""
ssdp_relay_simple.py – relay SSDP UDP broadcasts between network interfaces.

Simplified version: no source IP spoofing, no TTL/ToS control.
Relayed packets appear to come from the local interface's IP.

Captures UDP broadcast packets (destination 255.255.255.255) on ports 1990
and 2021 arriving on the source interface, and re-broadcasts them on the
destination interface.  Unidirectional: src_iface -> dst_iface only.

Requires root or CAP_NET_RAW (for SO_BINDTODEVICE).

Usage:
    sudo python3 ssdp_relay_simple.py <src_iface> <dst_iface> [-v]

Example:
    sudo python3 ssdp_relay_simple.py eth0 eth1
"""

import argparse
import logging
import selectors
import socket
import sys

log = logging.getLogger(__name__)

BROADCAST_ADDR = '255.255.255.255'
SSDP_PORTS = (1990, 2021)
TRACE = 0  # set to true via -vv


def format_ssdp(data: bytes) -> str:
    """Decode and pretty-print an SSDP message, one header per line."""
    try:
        text = data.decode('utf-8', errors='replace')
    except Exception:
        return repr(data)
    lines = text.split('\r\n')
    # First line is the request/status line; rest are headers.
    parts = ['  ' + lines[0]]
    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        parts.append('  ' + line)
    return '\n'.join(parts)


def bind_recv_socket(iface: str, port: int) -> socket.socket:
    """UDP socket receiving broadcasts on *port* from *iface* only."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                    iface.encode() + b'\x00')
    sock.bind(('', port))
    return sock


def bind_send_socket(iface: str) -> socket.socket:
    """UDP socket for sending broadcasts out *iface*."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                    iface.encode() + b'\x00')
    return sock


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Relay SSDP UDP broadcasts (ports 1990/2021) between interfaces.')
    parser.add_argument('src_iface', help='Interface to capture broadcasts on')
    parser.add_argument('dst_iface', help='Interface to re-broadcast on')
    parser.add_argument('-v', '--verbose', action='count', default=0,
                        help='-v for DEBUG logging, -vv to also dump SSDP headers')
    args = parser.parse_args()

    global TRACE
    TRACE = args.verbose >= 2

    logging.basicConfig(
        level=logging.DEBUG if args.verbose >= 1 else logging.INFO,
        format='%(asctime)s %(levelname)-8s %(message)s',
        datefmt='%Y-%m-%dT%H:%M:%S',
        stream=sys.stderr,
    )

    try:
        send_sock = bind_send_socket(args.dst_iface)
        recv_socks = {bind_recv_socket(args.src_iface, p): p for p in SSDP_PORTS}
    except OSError as exc:
        log.critical('Socket setup failed: %s', exc)
        sys.exit(1)

    sel = selectors.DefaultSelector()
    for sock in recv_socks:
        sel.register(sock, selectors.EVENT_READ)

    log.info('SSDP relay started: %s -> %s  ports=%s',
             args.src_iface, args.dst_iface, sorted(SSDP_PORTS))

    try:
        while True:
            for key, _ in sel.select():
                sock = key.fileobj
                try:
                    data, (src_ip, src_port) = sock.recvfrom(65535)
                    if b'NT: urn:bambulab-com' not in data:
                        continue
                    dst_port = recv_socks[sock]
                    log.debug('Relaying %d bytes from %s:%d -> broadcast:%d',
                              len(data), src_ip, src_port, dst_port)
                    if TRACE:
                        log.debug('SSDP content:\n%s', format_ssdp(data))
                    send_sock.sendto(data, (BROADCAST_ADDR, dst_port))
                except OSError as exc:
                    log.error('Relay error: %s', exc)
    except KeyboardInterrupt:
        log.info('Interrupted – shutting down.')
    finally:
        sel.close()
        send_sock.close()
        for sock in recv_socks:
            sock.close()


if __name__ == '__main__':
    main()
