# ssdp_relay

A lightweight SSDP broadcast relay daemon for Linux.

Captures UDP broadcast packets (destination `255.255.255.255`) on ports **1990** and **2021** arriving on one network interface, and re-broadcasts them on a different interface. This bridges SSDP device discovery across isolated network segments (e.g., VLANs, Docker networks, VPN boundaries).

## Features

- Preserves original source IP address (spoofed via raw sockets)
- Preserves original source and destination UDP ports
- Preserves IP ToS/DSCP byte
- Outbound TTL set to 1 (link-local only, prevents routing loops)
- Unidirectional relay (source interface to destination interface)
- No third-party dependencies — Python 3.9+ stdlib only
- Logs errors and continues running (resilient to transient failures)

## Requirements

- Linux (uses `SO_BINDTODEVICE`)
- Python 3.9+
- Root or `CAP_NET_RAW` capability (raw sockets)

## Usage

```
sudo python3 ssdp_relay.py <src_iface> <dst_iface> [-v]
```

### Arguments

| Argument | Description |
|---|---|
| `src_iface` | Interface to capture broadcasts on (e.g., `eth0`) |
| `dst_iface` | Interface to re-broadcast on (e.g., `eth1`) |
| `-v`, `--verbose` | Enable DEBUG-level logging (logs every relayed packet) |

### Examples

Relay SSDP broadcasts from `eth0` to `eth1`:

```
sudo python3 ssdp_relay.py eth0 eth1
```

Same, with verbose logging:

```
sudo python3 ssdp_relay.py eth0 eth1 -v
```

## How it works

1. A raw UDP socket (`AF_INET/SOCK_RAW/IPPROTO_UDP`) is bound to the source interface via `SO_BINDTODEVICE`. The kernel delivers all UDP packets (including broadcasts) on that interface, with Ethernet/VLAN stripping handled at the kernel level.

2. Each received packet is parsed in userspace. Non-broadcast packets, non-matching ports, and IP fragments are filtered out.

3. Matching packets are re-constructed with a new IP header (TTL=1, DF set, original ToS preserved, original source IP spoofed) and fresh checksums, then injected on the destination interface via a second raw socket (`IPPROTO_RAW` with `IP_HDRINCL`).

## Limitations

- Linux only (no macOS/BSD support — `SO_BINDTODEVICE` is Linux-specific)
- Unidirectional — run two instances for bidirectional relay
- No loop detection — avoid running on bridged interfaces where the rebroadcast could feed back to the source
- Fragmented SSDP packets are silently dropped (shouldn't occur in practice)

## License

Unlicensed. Use as you see fit.
