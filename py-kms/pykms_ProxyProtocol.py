#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Minimal PROXY protocol (v1 and v2) reader, as specified by HAProxy:
https://www.haproxy.org/download/2.9/doc/proxy-protocol.txt

Reverse proxies such as Traefik, HAProxy or nginx (stream) can prepend this
header to a TCP connection, so the backend learns the address of the real client
instead of the address of the proxy.
"""

import ipaddress
import socket
import struct

V1_PREFIX = b'PROXY '
V1_MAX_LENGTH = 107  # including the trailing CRLF
V2_SIGNATURE = b'\r\n\r\n\x00\r\nQUIT\n'


class ProxyProtocolError(Exception):
        pass


def _recv_exact(sock, length):
        data = b''
        while len(data) < length:
                chunk = sock.recv(length - len(data))
                if not chunk:
                        raise ProxyProtocolError("Connection closed while reading PROXY protocol header.")
                data += chunk
        return data


def _parse_v1(sock):
        line = b''
        while not line.endswith(b'\r\n'):
                if len(line) >= V1_MAX_LENGTH:
                        raise ProxyProtocolError("PROXY protocol v1 header too long.")
                line += _recv_exact(sock, 1)

        parts = line[:-2].decode('ascii', errors = 'replace').split(' ')
        if parts[0] != 'PROXY' or len(parts) < 2:
                raise ProxyProtocolError("Malformed PROXY protocol v1 header.")
        if parts[1] == 'UNKNOWN':
                return None
        if parts[1] not in ('TCP4', 'TCP6') or len(parts) != 6:
                raise ProxyProtocolError("Malformed PROXY protocol v1 header.")
        try:
                src_ip = ipaddress.ip_address(parts[2])
                src_port = int(parts[4])
        except ValueError:
                raise ProxyProtocolError("Invalid address in PROXY protocol v1 header.")
        if (src_ip.version == 4) != (parts[1] == 'TCP4') or not 0 <= src_port <= 65535:
                raise ProxyProtocolError("Invalid address in PROXY protocol v1 header.")
        return (str(src_ip), src_port)


def _parse_v2(sock):
        header = _recv_exact(sock, 16)
        if header[:12] != V2_SIGNATURE:
                raise ProxyProtocolError("Malformed PROXY protocol v2 signature.")
        version, command = header[12] >> 4, header[12] & 0x0F
        family = header[13] >> 4
        length = struct.unpack('!H', header[14:16])[0]
        if version != 2 or command not in (0x0, 0x1):
                raise ProxyProtocolError("Unsupported PROXY protocol v2 version or command.")
        payload = _recv_exact(sock, length) if length else b''

        if command == 0x0:
                # LOCAL: connection made by the proxy itself (e.g. a health check).
                return None
        if family == 0x1 and length >= 12:
                src, _, src_port, _ = struct.unpack('!4s4sHH', payload[:12])
                return (socket.inet_ntop(socket.AF_INET, src), src_port)
        if family == 0x2 and length >= 36:
                src, _, src_port, _ = struct.unpack('!16s16sHH', payload[:36])
                return (socket.inet_ntop(socket.AF_INET6, src), src_port)
        # AF_UNSPEC, AF_UNIX or truncated address block: keep the socket address.
        return None


def read_proxy_header(sock):
        """
        Consumes a PROXY protocol header (v1 or v2) from the start of `sock`, if there is one.
        Returns the (ip, port) of the original client, or None if the connection carries no
        header or the header does not hold a usable address. Data that is not a PROXY header
        is left untouched in the socket. Raises ProxyProtocolError on a malformed header.
        """
        first = sock.recv(1, socket.MSG_PEEK)
        if not first:
                return None
        if first == V1_PREFIX[:1]:
                return _parse_v1(sock)
        if first == V2_SIGNATURE[:1]:
                return _parse_v2(sock)
        return None
