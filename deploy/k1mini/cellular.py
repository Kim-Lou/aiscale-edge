"""Commission the verified EC200A-EU USB ECM modem on K1 MINI."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import termios
import time
import tty

USB_ID = ('2c7c', '6005')
AT_INTERFACE = '03'
FALLBACK_METRIC = '700'


def hardware(sys_usb=Path('/sys/bus/usb/devices')):
    matches = [
        device for device in sys_usb.iterdir()
        if (device / 'idVendor').is_file()
        and ((device / 'idVendor').read_text().strip(),
             (device / 'idProduct').read_text().strip()) == USB_ID
    ]
    if len(matches) != 1:
        raise RuntimeError(f'Expected one EC200A-EU (2c7c:6005), found {len(matches)}')
    device = matches[0]
    ports = []
    interfaces = []
    for interface in sys_usb.glob(device.name + ':*'):
        driver = (interface / 'driver').resolve().name
        if driver == 'option' and (interface / 'bInterfaceNumber').read_text().strip() == AT_INTERFACE:
            ports.extend(port.name for port in interface.glob('ttyUSB*') if re.fullmatch(r'ttyUSB[0-9]+', port.name))
        net_dir = interface / 'net'
        if driver == 'cdc_ether' and net_dir.is_dir():
            interfaces.extend(net.name for net in net_dir.iterdir())
    if len(ports) != 1:
        raise RuntimeError('EC200A-EU AT interface 03 is not bound to the option driver')
    if len(interfaces) > 1:
        raise RuntimeError('More than one ECM network interface found on the modem')
    return Path('/dev') / ports[0], next(iter(interfaces), None)


def at(fd, command):
    termios.tcflush(fd, termios.TCIFLUSH)
    os.write(fd, (command + '\r').encode('ascii'))
    deadline = time.monotonic() + 5
    response = b''
    while time.monotonic() < deadline:
        readable, _, _ = select.select([fd], [], [], max(0, deadline - time.monotonic()))
        if not readable:
            break
        response += os.read(fd, 4096)
        lines = response.split(b'\n')[:-1]
        for raw in lines:
            line = raw.strip()
            if line == b'OK':
                return response.decode('ascii', errors='replace')
            if line == b'ERROR' or line.startswith((b'+CME ERROR:', b'+CMS ERROR:')):
                raise RuntimeError(f'{command.split("=")[0]}: {line.decode()}')
    raise RuntimeError(f'{command.split("=")[0]}: no AT reply')


def apn_value(value):
    if value and not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*', value):
        raise argparse.ArgumentTypeError('APN must contain DNS-style labels')
    if len(value) > 99:
        raise argparse.ArgumentTypeError('APN must be at most 99 characters')
    return value


def modem(fd, apply, apn):
    at(fd, 'AT')
    if not re.search(r'^EC200A\r*$', at(fd, 'ATI'), re.MULTILINE):
        raise RuntimeError('AT port did not identify itself as EC200A')
    mode = at(fd, 'AT+QCFG="usbnet"')
    if apply and not re.search(r'\+QCFG:\s*"usbnet",\s*1\b', mode):
        at(fd, 'AT+QCFG="usbnet",1')
        print('ECM requested; restart the modem and rerun apply.')
        return
    if apply:
        contexts = at(fd, 'AT+CGDCONT?')
        current = re.search(r'\+CGDCONT:\s*1,"([^"]*)","([^"]*)"', contexts)
        changed = not current or current.groups() != ('IPV4V6', apn)
        dial = at(fd, 'AT+QNETDEVCTL?')
        active = re.search(r'\+QNETDEVCTL:\s*3,1,1,1\b', dial)
        if changed:
            if active:
                at(fd, 'AT+QNETDEVCTL=0')
            at(fd, f'AT+CGDCONT=1,"IPV4V6","{apn}"')
        if changed or not active:
            at(fd, 'AT+QNETDEVCTL=3,1,1')
    for query in ('AT+QCFG="usbnet"', 'AT+CPIN?', 'AT+CEREG?', 'AT+QNETDEVCTL?', 'AT+CGPADDR=1'):
        print(at(fd, query).strip())


def set_fallback_metric(interface):
    # Scope the persistent setting and reapply operation to the modem's active profile.
    output = subprocess.check_output(
        ['nmcli', '-t', '-f', 'UUID,DEVICE', 'connection', 'show', '--active'],
        text=True, timeout=10,
    )
    profiles = [uuid for uuid, _, dev in (line.partition(':') for line in output.splitlines())
                if dev == interface]
    if len(profiles) != 1:
        raise RuntimeError(f'{interface}: expected one active NetworkManager profile')
    subprocess.run(['nmcli', 'connection', 'modify', 'uuid', profiles[0],
                    'connection.autoconnect', 'yes',
                    'ipv4.route-metric', FALLBACK_METRIC,
                    'ipv6.route-metric', FALLBACK_METRIC], check=True, timeout=10)
    subprocess.run(['nmcli', 'device', 'reapply', interface], check=True, timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status', help='Read modem and SIM status')
    apply = commands.add_parser('apply', help='Configure ECM and persistent auto dial')
    apply.add_argument('--apn', type=apn_value, default='', help='Default: use the SIM subscription APN')
    commands.add_parser('prefer-wifi', help='Set the active cellular profile route metric to 700')
    args = parser.parse_args()
    try:
        port, interface = hardware()
        print(f'AT port: {port}; ECM interface: {interface or "unavailable"}', flush=True)
        if args.command == 'prefer-wifi':
            if not interface:
                raise RuntimeError('ECM interface is unavailable')
            set_fallback_metric(interface)
            return 0
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            old = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                settings = termios.tcgetattr(fd)
                settings[4] = settings[5] = termios.B115200
                termios.tcsetattr(fd, termios.TCSANOW, settings)
                modem(fd, args.command == 'apply', getattr(args, 'apn', ''))
            finally:
                termios.tcsetattr(fd, termios.TCSANOW, old)
        finally:
            os.close(fd)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
