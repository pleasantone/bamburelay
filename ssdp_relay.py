#!/usr/bin/env python3
"""
ssdp_relay.py – relay SSDP UDP broadcasts between network interfaces.

Captures UDP broadcast packets (destination 255.255.255.255) on ports 1990
and 2021 arriving on the source interface, and re-broadcasts them on the
destination interface preserving:
  - Original source IP address (spoofed via raw socket + IP_HDRINCL)
  - Original source and destination UDP ports
  - Original IP ToS/DSCP byte
  - UDP payload verbatim (Location header and other SSDP fields unchanged)

The re-broadcast uses an IP TTL of 1.  Fragmented IP packets are dropped.
Relay is unidirectional: src_iface -> dst_iface only.

Requires CAP_NET_RAW / root.

Usage:
    sudo python3 ssdp_relay.py <src_iface> <dst_iface> [-v]

Example:
    sudo python3 ssdp_relay.py eth0 eth1
"""

import argparse
import logging
import socket
import struct
import sys
from typing import NamedTuple, Optional

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BROADCAST_ADDR   = '255.255.255.255'
BROADCAST_PACKED = socket.inet_aton(BROADCAST_ADDR)
SSDP_PORTS       = {1990, 2021}
RELAY_TTL        = 1

# Receive errors in a row before giving up, so a supervisor can restart us
# instead of the loop spinning on a dead socket.
MAX_RECV_ERRORS  = 10

# ---------------------------------------------------------------------------
# Checksum helpers
# ---------------------------------------------------------------------------

def _ones_complement_sum(data: bytes) -> int:
    """16-bit one's-complement sum; data is padded to an even length if needed."""
    if len(data) % 2:
        data += b'\x00'
    total = sum(struct.unpack('!%dH' % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def _udp_checksum(src_ip: bytes, dst_ip: bytes, udp_segment: bytes) -> int:
    """
    Compute the RFC 768 UDP checksum using the IPv4 pseudo-header.

    A computed checksum of 0 is sent as 0xFFFF, since 0 on the wire means
    "no checksum".
    """
    pseudo = (src_ip + dst_ip
              + struct.pack('!BBH', 0, socket.IPPROTO_UDP, len(udp_segment)))
    return _ones_complement_sum(pseudo + udp_segment) or 0xFFFF

# ---------------------------------------------------------------------------
# Parsed packet types
# ---------------------------------------------------------------------------

class IPv4Header(NamedTuple):
    tos: int
    is_fragment: bool
    src_ip: bytes
    dst_ip: bytes
    payload: bytes


class UDPHeader(NamedTuple):
    src_port: int
    dst_port: int
    payload: bytes

# ---------------------------------------------------------------------------
# Packet parsing
# ---------------------------------------------------------------------------

def parse_ipv4(data: bytes) -> Optional[IPv4Header]:
    """
    Parse an IPv4 header (with variable-length options).

    Returns an IPv4Header, or None if the data is invalid.
    The payload is clipped to total_length (stripping any link-layer padding).
    """
    if len(data) < 20:
        return None

    version_ihl = data[0]
    if (version_ihl >> 4) != 4:
        return None
    ihl = (version_ihl & 0x0F) * 4
    if ihl < 20 or len(data) < ihl:
        return None

    total_length = struct.unpack_from('!H', data, 2)[0]
    if total_length < ihl:
        return None

    flags_frag = struct.unpack_from('!H', data, 6)[0]

    return IPv4Header(
        tos         = data[1],
        is_fragment = bool(flags_frag & 0x3FFF),  # MF flag or nonzero offset
        src_ip      = data[12:16],
        dst_ip      = data[16:20],
        payload     = data[ihl:total_length],
    )


def parse_udp(data: bytes) -> Optional[UDPHeader]:
    """Parse a UDP header.  Returns a UDPHeader, or None on error."""
    if len(data) < 8:
        return None
    src_port, dst_port, length, _ = struct.unpack_from('!HHHH', data)
    if length < 8 or len(data) < length:
        return None
    return UDPHeader(
        src_port = src_port,
        dst_port = dst_port,
        payload  = data[8:length],
    )

# ---------------------------------------------------------------------------
# Packet construction
# ---------------------------------------------------------------------------

def build_packet(src_ip: bytes, dst_ip: bytes, tos: int,
                 src_port: int, dst_port: int, udp_payload: bytes) -> bytes:
    """
    Construct a complete IPv4/UDP packet ready for injection via a raw socket.

    IP header: DF flag set, TTL = RELAY_TTL, no options.
    UDP: checksums computed; source port preserved from original packet.
    """
    # --- UDP segment (header + payload) ---
    udp_length = 8 + len(udp_payload)
    udp_segment = bytearray(
        struct.pack('!HHHH', src_port, dst_port, udp_length, 0)
    ) + udp_payload
    cksum = _udp_checksum(src_ip, dst_ip, bytes(udp_segment))
    struct.pack_into('!H', udp_segment, 6, cksum)

    # --- IPv4 header (20 bytes, no options) ---
    ip_hdr = bytearray(struct.pack('!BBHHHBBH4s4s',
        0x45,                   # Version=4, IHL=5 (20 bytes)
        tos,                    # ToS/DSCP preserved from original
        20 + len(udp_segment),  # Total length
        0,                      # Identification (0 is valid when DF is set)
        0x4000,                 # Flags: DF=1, MF=0; fragment offset=0
        RELAY_TTL,
        socket.IPPROTO_UDP,
        0,                      # Checksum placeholder
        src_ip,
        dst_ip,
    ))
    struct.pack_into('!H', ip_hdr, 10, _ones_complement_sum(bytes(ip_hdr)))

    return bytes(ip_hdr) + bytes(udp_segment)

# ---------------------------------------------------------------------------
# Socket setup
# ---------------------------------------------------------------------------

def open_recv_socket(iface: str) -> socket.socket:
    """
    Open an AF_INET/SOCK_RAW/IPPROTO_UDP socket bound to *iface*.

    The kernel delivers all UDP IP packets (including broadcasts) arriving
    on the bound interface, starting at the IP header.  VLAN stripping and
    Ethernet framing are handled by the kernel — we never see link-layer
    headers.  The IPPROTO_UDP protocol filter means only UDP packets are
    delivered, so no protocol check is needed in userspace.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                    iface.encode() + b'\x00')
    return sock


def open_send_socket(iface: str) -> socket.socket:
    """
    Open an AF_INET/SOCK_RAW socket with IP_HDRINCL for crafting full IP
    packets, bound to *iface* via SO_BINDTODEVICE.

    SO_BINDTODEVICE overrides the routing table and forces egress through
    the specified interface, which is necessary when the spoofed source IP
    does not belong to that interface's subnet.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_RAW)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                    iface.encode() + b'\x00')
    return sock

# ---------------------------------------------------------------------------
# Per-packet relay logic
# ---------------------------------------------------------------------------

def process_packet(data: bytes, send_sock: socket.socket) -> None:
    """
    Inspect one raw IP packet captured from the source interface.

    If the packet is a non-fragmented UDP broadcast to 255.255.255.255
    on port 1990 or 2021, relay it on the destination interface.
    All other packets are silently ignored.
    """
    ip = parse_ipv4(data)
    if ip is None:
        return
    if ip.dst_ip != BROADCAST_PACKED:
        return

    if ip.is_fragment:
        log.debug('Dropped fragmented packet from %s',
                  socket.inet_ntoa(ip.src_ip))
        return

    udp = parse_udp(ip.payload)
    if udp is None:
        return
    if udp.dst_port not in SSDP_PORTS:
        return

    src_str = socket.inet_ntoa(ip.src_ip)
    log.debug('Relaying %d-byte payload: %s:%d -> broadcast:%d  ToS=0x%02x',
              len(udp.payload), src_str, udp.src_port, udp.dst_port, ip.tos)

    packet = build_packet(
        src_ip      = ip.src_ip,
        dst_ip      = BROADCAST_PACKED,
        tos         = ip.tos,
        src_port    = udp.src_port,
        dst_port    = udp.dst_port,
        udp_payload = udp.payload,
    )

    try:
        send_sock.sendto(packet, (BROADCAST_ADDR, 0))
    except OSError as exc:
        log.error('Send failed (src=%s sport=%d dport=%d len=%d): %s',
                  src_str, udp.src_port, udp.dst_port, len(udp.payload), exc)

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            'Relay SSDP UDP broadcasts (ports 1990 and 2021) from one '
            'interface to another.\n'
            'Source IP, ports, and ToS/DSCP are preserved; outbound TTL is 1.\n'
            'Must be run as root (requires CAP_NET_RAW).'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('src_iface',
                        help='Interface to capture broadcasts on (e.g. eth0)')
    parser.add_argument('dst_iface',
                        help='Interface to re-broadcast on (e.g. eth1)')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Enable DEBUG-level logging')
    args = parser.parse_args()

    logging.basicConfig(
        level   = logging.DEBUG if args.verbose else logging.INFO,
        format  = '%(asctime)s %(levelname)-8s %(message)s',
        datefmt = '%Y-%m-%dT%H:%M:%S',
        stream  = sys.stderr,
    )

    try:
        recv_sock = open_recv_socket(args.src_iface)
    except OSError as exc:
        log.critical('Cannot open receive socket on %s: %s',
                         args.src_iface, exc)
        sys.exit(1)

    try:
        send_sock = open_send_socket(args.dst_iface)
    except OSError as exc:
        log.critical('Cannot open send socket on %s: %s',
                         args.dst_iface, exc)
        recv_sock.close()
        sys.exit(1)

    log.info('SSDP relay started: %s -> %s  ports=%s  TTL=%d',
                 args.src_iface, args.dst_iface, sorted(SSDP_PORTS), RELAY_TTL)

    recv_errors = 0
    try:
        while True:
            try:
                data, _ = recv_sock.recvfrom(65535)
            except OSError as exc:
                recv_errors += 1
                log.error('Receive error (%d/%d): %s',
                          recv_errors, MAX_RECV_ERRORS, exc)
                if recv_errors >= MAX_RECV_ERRORS:
                    log.critical('Too many receive errors in a row, exiting.')
                    sys.exit(1)
                continue
            recv_errors = 0
            process_packet(data, send_sock)
    except KeyboardInterrupt:
        log.info('Interrupted – shutting down.')
    finally:
        recv_sock.close()
        send_sock.close()


if __name__ == '__main__':
    main()
