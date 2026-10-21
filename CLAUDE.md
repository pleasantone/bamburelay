# CLAUDE.md

## Project overview

SSDP broadcast relay daemon for Linux, used to bridge Bambu Lab 3D printer discovery across isolated network segments. Python 3.9+, no third-party dependencies.

Captures UDP broadcasts to 255.255.255.255 on ports 1990 and 2021 from one network interface and re-broadcasts them on a different interface.

There are two independent single-file implementations:

| | `ssdp_relay.py` (full) | `ssdp_relay_simple.py` (simple, **deployed**) |
|---|---|---|
| Sockets | Raw (`SOCK_RAW`, `IP_HDRINCL`) | Plain `SOCK_DGRAM` |
| Source IP on output | Original broadcaster's IP (spoofed) | Local interface's IP |
| Source port | Preserved | Ephemeral |
| TTL / ToS | TTL=1, ToS preserved | Kernel defaults |
| Filter | Any broadcast to the SSDP ports; fragments dropped | Payload must contain `NT: urn:bambulab-com` |

The simple version is sufficient for Bambu Studio because Bambu NOTIFY messages carry the printer's IP in the `Location:` header, so the packet's source IP doesn't matter.

## Deployment

- Runs on the UniFi gateway (`ssh unifi`) as `/root/ssdp_relay_simple.py br2 br0`, via `ssdp-relay-simple.service`
- `br2` = DMZ (192.168.89.0/24, where the printers live), `br0` = Default LAN (192.168.88.0/24, where Bambu Studio runs)
- Interfaces can be overridden in `/etc/default/ssdp_relay_simple` (`SRC_IFACE`, `DST_IFACE`)
- Logs go to the journal: `journalctl -u ssdp-relay-simple`

## Key design decisions (both versions)

- **Linux only** — uses `SO_BINDTODEVICE` (requires `CAP_NET_RAW` / root)
- **No third-party libraries** — stdlib only
- **Unidirectional** — src_iface to dst_iface only
- **Errors logged and continued** — the daemon does not exit on transient send/receive failures (`ssdp_relay.py` exits after `MAX_RECV_ERRORS` receive errors in a row, so systemd can restart it)

## Running

```
sudo python3 ssdp_relay.py <src_iface> <dst_iface> [-v]
sudo python3 ssdp_relay_simple.py <src_iface> <dst_iface> [-v|-vv]
```

`-v` enables DEBUG logging (logs every relayed packet). In the simple version, `-vv` also dumps the SSDP headers.

## Code structure

`ssdp_relay.py`:

- Checksum helpers: `_ones_complement_sum`, `_udp_checksum`
- NamedTuple types: `IPv4Header`, `UDPHeader`
- Parsing: `parse_ipv4`, `parse_udp`
- Construction: `build_packet`
- Socket setup: `open_recv_socket`, `open_send_socket`
- Relay logic: `process_packet`
- Entry point: `main`

`ssdp_relay_simple.py`:

- `format_ssdp` — pretty-print SSDP headers for `-vv`
- Socket setup: `bind_recv_socket` (one per port), `bind_send_socket`
- Entry point: `main` — `selectors` loop, filter, and resend

## Style

- Python 3.9 compatible
- Standard `logging` module with a named logger (`logging.getLogger(__name__)`)
- NamedTuples for parsed packet data
- No unnecessary abstractions — single-file, no classes beyond NamedTuples
