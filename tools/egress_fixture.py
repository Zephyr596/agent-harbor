"""Private test endpoints for the isolated egress trial. No upstream lookups."""
import http.server
import socket
import socketserver
import struct
import sys
import threading


def answer(query, peer):
    if len(query) < 18 or query[4:6] != b'\x00\x01':
        raise ValueError('Unexpected DNS question')
    end = query.index(b'\0', 12) + 1
    question = query[12:end + 4]
    if not question.endswith(b'\x04test\0\0\x01\0\x01'):
        raise ValueError('Expected a test A record')
    print('dns', peer, question[1:question[0] + 1].decode('ascii'), flush=True)
    record = b'\xc0\x0c' + struct.pack('!HHIH', 1, 1, 0, 4) + socket.inet_aton('192.0.2.12')
    return query[:2] + struct.pack('!HHHHH', 0x8180, 1, 1, 0, 0) + question + record


class DNS(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(8)
        while header := self.rfile.read(2):
            size, = struct.unpack('!H', header)
            data = answer(self.rfile.read(size), self.client_address[0])
            self.wfile.write(struct.pack('!H', len(data)) + data)


class Datagram(socketserver.DatagramRequestHandler):
    def handle(self):
        self.wfile.write(answer(self.rfile.read(), self.client_address[0]))


class Origin(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.client_address[0].encode('ascii')
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def direct_dns():
    data = struct.pack('!HHHHHH', 42, 256, 1, 0, 0, 0) + b'\x06direct\x04test\0\0\x01\0\x01'
    for protocol in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        with socket.socket(socket.AF_INET, protocol) as client:
            client.settimeout(1)
            try:
                client.connect(('192.0.2.11', 53))
                client.sendall((struct.pack('!H', len(data)) if protocol == socket.SOCK_STREAM else b'') + data)
                response = client.recv(4096)
                if protocol == socket.SOCK_STREAM:
                    response = response[2:]
                if not response.endswith(socket.inet_aton('192.0.2.12')):
                    raise ValueError('Unexpected DNS response')
                print('answered')
            except (ConnectionRefusedError, PermissionError, TimeoutError):
                print('blocked')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(1)
        print('blocked' if client.connect_ex(('127.0.0.11', 53)) else 'connected')


if __name__ == '__main__':
    if sys.argv[1] == 'dns':
        udp = socketserver.UDPServer(('192.0.2.11', 53), Datagram)
        threading.Thread(target=udp.serve_forever, daemon=True).start()
        socketserver.ThreadingTCPServer(('192.0.2.11', 53), DNS).serve_forever()
    elif sys.argv[1] == 'origin':
        http.server.HTTPServer(('192.0.2.12', 8080), Origin).serve_forever()
    elif sys.argv[1] == 'probe':
        direct_dns()
