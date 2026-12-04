#!/usr/bin/env python3
"""Simulated device: one JSON line per sample on a serial port (Linux).

Usage:
  python3 stream_device.py <port link> <lines per second>
"""
import json
import math
import os
import sys
import time


def main(link, rate):
    master, slave = os.openpty()
    if os.path.islink(link):
        os.remove(link)
    os.symlink(os.ttyname(slave), link)
    print("ready", flush=True)
    period = 1.0 / rate
    n = 0
    while True:
        t = n * period
        sample = {"method": "sample", "params": {
            "t": round(t, 4),
            "ax": round(math.sin(6.28 * t), 5),
            "ay": round(math.cos(6.28 * t), 5),
            "az": 9.81}}
        os.write(master, (json.dumps(sample) + "\n").encode())
        n += 1
        time.sleep(period)


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]))
