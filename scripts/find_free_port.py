#!/usr/bin/env python3
"""หาพอร์ตว่าง เริ่มจากพอร์ตที่ให้มา — ถ้าถูกใช้แล้วขยับขึ้นทีละ 1 จนกว่าจะว่าง.

ใช้ socket เช็คตรงๆ (พอร์ตแบบ cross-platform) แทนพึ่ง ss/lsof/nc ซึ่งมีเฉพาะบาง OS.
"""

from __future__ import annotations

import socket
import sys


def is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) != 0


def find_free_port(start: int, max_tries: int = 200) -> int:
    port = start
    for _ in range(max_tries):
        if is_free(port):
            return port
        port += 1
    raise RuntimeError(f"หาพอร์ตว่างไม่เจอในช่วง {start}-{port}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: find_free_port.py <start_port>", file=sys.stderr)
        sys.exit(1)
    print(find_free_port(int(sys.argv[1])))
