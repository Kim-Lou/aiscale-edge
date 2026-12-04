"""Exercise the probes against synthetic serial traffic on a pseudo-terminal."""
import functools
import operator
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tty

PROBE = Path(sys.argv[1] if len(sys.argv) > 1 else "build/serial-probe").resolve()


def with_pty(mode, args, exercise):
    master, slave = pty.openpty()
    try:
        tty.setraw(slave)
        with subprocess.Popen(
            [str(PROBE), mode, os.ttyname(slave), "9600", "8N1", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                exercise(master)
                return process.communicate(timeout=5), process.returncode
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(master)
        os.close(slave)


def receive(master, length):
    data = b""
    while len(data) < length:
        assert select.select([master], [], [], 3)[0], "no probe request"
        data += os.read(master, length - len(data))
    return data


def scanner(master):
    assert receive(master, 7).hex() == "55aa310100814e"

    def frame(prefix):
        data = bytes.fromhex(prefix)
        return data + bytes([functools.reduce(operator.xor, data)])

    os.write(master, b"\x00" + frame("55aa31000000")[:3])
    os.write(master, frame("55aa31000000")[3:] + frame("55aa33000300403132"))
    os.write(master, bytes.fromhex("55aa3300030010313300") + frame("55aa33000300103132"))


def modbus_frame(payload):
    crc = 0xFFFF
    for byte in payload:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return payload + crc.to_bytes(2, "little")


def modbus(master, response, corrupt=False):
    assert receive(master, 8).hex() == "01030206000225b2"
    frame = modbus_frame(bytes.fromhex(response))
    if corrupt:
        frame = frame[:-1] + bytes([frame[-1] ^ 1])
    os.write(master, frame)


(out, err), code = with_pty("scan", [], scanner)
assert code == 0 and out.strip() == "qr_bytes=2 payload_hex=3132", (out, err, code)

args = ["1", "3", "518", "2"]
(out, err), code = with_pty("weight", args, lambda fd: modbus(fd, "010304447a0000"))
assert code == 0 and out.strip() == "register_data_hex=447a0000", (out, err, code)

(out, err), code = with_pty("weight", args, lambda fd: modbus(fd, "010304447a0000", True))
assert code == 1 and "CRC" in err and not out, (out, err, code)

(out, err), code = with_pty("weight", args, lambda fd: modbus(fd, "018302"))
assert code == 1 and "exception 2" in err and not out, (out, err, code)

print("Synthetic scanner and Modbus probe checks passed")
