"""Minimal read-only WebSocket client (RFC 6455, stdlib only) - used by the Restream live status panel.
Supports ws:// and wss://, text frames, fragmentation, ping/pong, close. Never logs the URL (it may carry a token)."""
import os, ssl, socket, struct, base64, hashlib, urllib.parse

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class WSError(Exception):
    pass


class WSClient:
    def __init__(self, url, timeout=15):
        u = urllib.parse.urlparse(url)
        if u.scheme not in ('ws', 'wss'):
            raise WSError('bad scheme')
        host, port = u.hostname, u.port or (443 if u.scheme == 'wss' else 80)
        path = (u.path or '/') + ('?' + u.query if u.query else '')
        raw = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == 'wss':
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        self.sock = raw
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f'GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n')
        self.sock.sendall(req.encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            d = self.sock.recv(4096)
            if not d:
                raise WSError('handshake: connection closed')
            buf += d
            if len(buf) > 65536:
                raise WSError('handshake too large')
        head, self._buf = buf.split(b'\r\n\r\n', 1)
        lines = head.decode('latin-1').split('\r\n')
        parts = lines[0].split(' ', 2)
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        if status != 101:
            raise WSError(f'handshake HTTP {status}')
        hd = {l.split(':', 1)[0].strip().lower(): l.split(':', 1)[1].strip() for l in lines[1:] if ':' in l}
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if hd.get('sec-websocket-accept') != want:
            raise WSError('handshake: bad accept key')
        self.closed = False
        self._in_frame = False

    def _read(self, n):
        tries = 0
        while len(self._buf) < n:
            try:
                d = self.sock.recv(65536)
            except socket.timeout:
                tries += 1
                if self._in_frame and tries < 6:     # never abandon a half-read frame (would desync the stream)
                    continue
                raise
            if not d:
                raise WSError('connection closed')
            self._buf += d
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, op, payload=b''):
        mask = os.urandom(4)
        n = len(payload)
        h = bytes([0x80 | op])
        if n < 126:
            h += bytes([0x80 | n])
        elif n < 65536:
            h += bytes([0x80 | 126]) + struct.pack('>H', n)
        else:
            h += bytes([0x80 | 127]) + struct.pack('>Q', n)
        self.sock.sendall(h + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self):
        """Next text message (str). Handles ping/pong/close. Raises socket.timeout when idle, WSError on close."""
        msg, op0 = b'', None
        while True:
            self._in_frame = False
            b1, b2 = self._read(2)
            self._in_frame = True
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            if n > 8 * 1024 * 1024:
                raise WSError('frame too large')
            mk = self._read(4) if b2 & 0x80 else None
            data = self._read(n) if n else b''
            if mk:
                data = bytes(b ^ mk[i % 4] for i, b in enumerate(data))
            if op == 0x9:
                self._send_frame(0xA, data); continue
            if op == 0xA:
                continue
            if op == 0x8:
                self.closed = True
                try:
                    self._send_frame(0x8, data[:2])
                except Exception:
                    pass
                raise WSError('closed by server')
            if op in (0x1, 0x2):
                op0 = op; msg = data
            elif op == 0x0:
                msg += data
            if fin:
                self._in_frame = False
                return msg.decode('utf-8', 'replace')

    def close(self):
        try:
            self._send_frame(0x8, b'')
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
