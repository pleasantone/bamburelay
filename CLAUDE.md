# CLAUDE.md

## Project overview

SSDP broadcast relay daemon for Linux. Single-file Python 3.9+ program (`ssdp_relay.py`) with no third-party dependencies.

Captures UDP broadcasts to 255.255.255.255 on ports 1990 and 2021 from one network interface and re-broadcasts them on a different interface. Designed to bridge SSDP discovery across isolated network segments.

## Key design decisions

- **Linux only** — uses `SO_BINDTODEVICE` (requires `CAP_NET_RAW` / root)
- **No third-party libraries** — stdlib only (socket, struct, argparse, logging)
- **Raw sockets throughout** — `AF_INET/SOCK_RAW/IPPROTO_UDP` for receive, `AF_INET/SOCK_RAW/IPPROTO_RAW` with `IP_HDRINCL` for send
- **Source IP spoofing** — outbound packets carry the original broadcaster's source IP
- **Outbound TTL fixed to 1** — prevents relay loops across routers
- **ToS/DSCP preserved** from the original packet
- **Unidirectional** — src_iface to dst_iface only
- **Fragmented IP packets dropped** — SSDP messages are small and should not fragment
- **Errors logged and continued** — the daemon does not exit on transient send/receive failures

## Running

```
sudo python3 ssdp_relay.py <src_iface> <dst_iface> [-v]
```

`-v` enables DEBUG logging (logs every relayed packet).

## Code structure

Single file: `ssdp_relay.py`

- Checksum helpers: `_ones_complement_sum`, `_udp_checksum`
- NamedTuple types: `IPv4Header`, `UDPHeader`
- Parsing: `parse_ipv4`, `parse_udp`
- Construction: `build_packet`
- Socket setup: `open_recv_socket`, `open_send_socket`
- Relay logic: `process_packet`
- Entry point: `main`

## Style

- Python 3.9 compatible
- Standard `logging` module with a named logger (`logging.getLogger(__name__)`)
- NamedTuples for parsed packet data
- No unnecessary abstractions — single-file, no classes beyond NamedTuples
