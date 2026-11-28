#!/usr/bin/env python3
"""Fake SCPI instrument for the testium validation suite.

Listens on TCP, one command per line. The state is kept between
connections.

Usage:
  python3 scpi_fake_server.py <port>
"""
import socket
import struct
import sys
import threading
import time


def block(payload):
    """IEEE 488.2 definite length block."""
    size = str(len(payload))
    return b"#" + str(len(size)).encode() + size.encode() + payload


class Instrument:
    def __init__(self):
        self.errors = []
        self.opc_delay = 0.0
        self.acq_polls = 0

    def handle(self, line):
        """Return the answer line, or None when the command has no answer."""
        cmd, _, arg = line.strip().partition(" ")
        cmd = cmd.upper()
        if cmd == "*IDN?":
            return "TESTIUM,FAKE-SCPI,SN0001,1.0.2"
        if cmd == "*RST":
            self.acq_polls = 0
            return None
        if cmd == "*CLS":
            self.errors = []
            return None
        if cmd == "*OPC?":
            time.sleep(self.opc_delay)
            self.opc_delay = 0.0
            return "1"
        if cmd == "SYST:ERR?":
            if self.errors:
                return self.errors.pop(0)
            return '0,"No error"'
        if cmd == "CONF:DELAY":
            self.opc_delay = float(arg)
            return None
        if cmd == "ACQ:START":
            self.acq_polls = int(arg)
            return None
        if cmd == "TRIG:STAT?":
            if self.acq_polls > 0:
                self.acq_polls -= 1
                return "RUN"
            return "STOP"
        if cmd == "MEAS:INT?":
            return "42"
        if cmd == "MEAS:NEG?":
            return "-7"
        if cmd == "MEAS:FLOAT?":
            return "3.30E+00"
        if cmd == "MEAS:LIST?":
            return '1,2.5,ABC,"x,y"'
        if cmd == "MEAS:STR?":
            return "RUN"
        if cmd == "WAV:BYTE?":
            # 10 is the line feed: the block must be read by its length.
            return block(bytes([0, 10, 127, 255]))
        if cmd == "WAV:WORD?":
            return block(struct.pack("<3h", -2, 10, 300))
        if cmd == "WAV:WORD:BE?":
            return block(struct.pack(">3h", -2, 10, 300))
        if cmd == "WAV:REAL?":
            return block(struct.pack("<2f", 1.5, -0.25))
        self.errors.append('-113,"Undefined header"')
        return None


def serve_client(conn, instrument):
    with conn, conn.makefile("rwb") as stream:
        try:
            for line in stream:
                answer = instrument.handle(line.decode())
                if answer is not None:
                    if isinstance(answer, str):
                        answer = answer.encode()
                    stream.write(answer + b"\n")
                    stream.flush()
        except OSError:
            pass


def serve(port):
    instrument = Instrument()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(5)
    print("ready", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve_client, args=(conn, instrument),
                         daemon=True).start()


if __name__ == "__main__":
    serve(int(sys.argv[1]))
