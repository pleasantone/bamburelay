# ssdp_relay

A lightweight SSDP broadcast relay daemon for Linux.

Captures UDP broadcast packets (destination `255.255.255.255`) on ports **1990** and **2021** arriving on one network interface, and re-broadcasts them on a different interface. This bridges SSDP device discovery across isolated network segments (e.g., VLANs, Docker networks, VPN boundaries) — in particular, Bambu Lab 3D printer discovery for Bambu Studio.

## Two versions

| | `ssdp_relay.py` (full) | `ssdp_relay_simple.py` (simple) |
|---|---|---|
| Sockets | Raw (`SOCK_RAW`, `IP_HDRINCL`) | Plain UDP (`SOCK_DGRAM`) |
| Source IP on output | Original broadcaster's IP (spoofed) | Local interface's IP |
| Source port | Preserved | Ephemeral |
| TTL / ToS | TTL=1, ToS/DSCP preserved | Kernel defaults |
| Filter | Any broadcast to ports 1990/2021 | Only Bambu NOTIFYs (payload contains `NT: urn:bambulab-com`) |
| Fragmented packets | Dropped | Reassembled by the kernel |

**Use the simple version for Bambu printers.** Bambu NOTIFY messages carry the printer's IP in the `Location:` header, so Bambu Studio doesn't care what source IP the relayed packet has. The full version is for devices or clients that rely on the packet's source IP or port.

## Features

- Unidirectional relay (source interface to destination interface)
- No third-party dependencies — Python 3.9+ stdlib only
- Logs errors and continues running (resilient to transient failures)
- Full version: preserves original source IP, UDP ports, and ToS/DSCP; outbound TTL set to 1 (link-local only, prevents routing loops)
- Simple version: filters to Bambu Lab announcements only; optional SSDP header dump (`-vv`)

## Requirements

- Linux (uses `SO_BINDTODEVICE`)
- Python 3.9+
- Root or `CAP_NET_RAW` capability (`SO_BINDTODEVICE`, and raw sockets for the full version)

## Usage

```
sudo python3 ssdp_relay.py <src_iface> <dst_iface> [-v]
sudo python3 ssdp_relay_simple.py <src_iface> <dst_iface> [-v|-vv]
```

### Arguments

| Argument | Description |
|---|---|
| `src_iface` | Interface to capture broadcasts on (e.g., `eth0`) |
| `dst_iface` | Interface to re-broadcast on (e.g., `eth1`) |
| `-v`, `--verbose` | Enable DEBUG-level logging (logs every relayed packet) |
| `-vv` | Simple version only: also dump each relayed SSDP message's headers |

### Examples

Relay Bambu printer announcements from `eth0` to `eth1`:

```
sudo python3 ssdp_relay_simple.py eth0 eth1
```

Relay all SSDP broadcasts with source IP preserved, with verbose logging:

```
sudo python3 ssdp_relay.py eth0 eth1 -v
```

## Running as a service

`ssdp-relay-simple.service` runs the simple version under systemd. It expects the script at `/root/ssdp_relay_simple.py` and defaults to relaying `br2` → `br0`; override the interfaces in `/etc/default/ssdp_relay_simple`:

```
SRC_IFACE=eth0
DST_IFACE=eth1
```

Install and start:

```
sudo cp ssdp_relay_simple.py /root/
sudo cp ssdp-relay-simple.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ssdp-relay-simple
journalctl -u ssdp-relay-simple -f
```

## How it works

### Full version (`ssdp_relay.py`)

1. A raw UDP socket (`AF_INET/SOCK_RAW/IPPROTO_UDP`) is bound to the source interface via `SO_BINDTODEVICE`. The kernel delivers all UDP packets (including broadcasts) on that interface, with Ethernet/VLAN stripping handled at the kernel level.

2. Each received packet is parsed in userspace. Non-broadcast packets, non-matching ports, and IP fragments are filtered out.

3. Matching packets are re-constructed with a new IP header (TTL=1, DF set, original ToS preserved, original source IP spoofed) and fresh checksums, then injected on the destination interface via a second raw socket (`IPPROTO_RAW` with `IP_HDRINCL`).

### Simple version (`ssdp_relay_simple.py`)

1. One UDP socket per port (1990, 2021) is bound to the source interface via `SO_BINDTODEVICE` with `SO_BROADCAST` enabled.

2. Payloads that don't contain `NT: urn:bambulab-com` are ignored, which also stops Bambu Studio's own M-SEARCH queries from being relayed.

3. Matching payloads are re-sent unchanged to `255.255.255.255` on the same port via a UDP socket bound to the destination interface. The kernel builds the IP/UDP headers, so the packet carries the destination interface's IP as its source.

## Limitations

- Linux only (no macOS/BSD support — `SO_BINDTODEVICE` is Linux-specific)
- Unidirectional — run two instances for bidirectional relay
- No loop detection — avoid running on bridged interfaces where the rebroadcast could feed back to the source
- Full version: fragmented SSDP packets are silently dropped (shouldn't occur in practice)
- Simple version: the filter is an exact byte match, so a device that formats the `NT:` header differently (e.g., no space after the colon) won't be relayed

## License

Unlicensed. Use as you see fit.
