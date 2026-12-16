"""Report cellular connectivity and the system-selected uplink."""
import json
import os
from pathlib import Path
import re
import subprocess

from cellular import USB_ID
from device_pairing import cloud_origin

LABELS = {'LAN', 'WIFI', '4G'}
PUBLIC_DESTINATIONS = (('-4', '1.1.1.1'), ('-6', '2606:4700:4700::1111'))


def classify(interface, kind, overrides, sysnet=Path('/sys/class/net')):
    if kind == 'wifi':
        return 'WIFI'
    if kind in {'gsm', 'cdma'}:
        return '4G'
    if kind != 'ethernet':
        return None
    device = (sysnet / interface / 'device').resolve()
    usb = False
    for parent in (device, *device.parents):
        vendor = parent / 'idVendor'
        product = parent / 'idProduct'
        if vendor.is_file() and product.is_file():
            usb = True
            identity = vendor.read_text().strip().lower() + ':' + product.read_text().strip().lower()
            label = overrides.get('usb:' + identity)
            if label in LABELS:
                return label
            description = ' '.join(p.read_text(errors='replace') for p in
                                   (parent / 'manufacturer', parent / 'product') if p.is_file())
            if re.search(r'quectel|fibocom|simcom|mobile broadband|lte modem|4g modem', description, re.I):
                return '4G'
    label = overrides.get(interface)
    if label in LABELS:
        return label
    driver = (device / 'driver').resolve().name
    if driver in {'qmi_wwan', 'cdc_mbim', 'huawei_cdc_ncm', 'sierra_net'}:
        return '4G'
    # Generic USB Ethernet can be a modem or a LAN adapter: do not guess.
    return None if usb else 'LAN'


def choose(devices, routes, overrides, sysnet=Path('/sys/class/net')):
    connected = {interface: kind for interface, kind, state in devices if state == 'connected'}
    for route in routes:
        interface = route.get('dev')
        if interface:
            kind = connected.get(interface)
            return classify(interface, kind, overrides, sysnet) if kind else None
    return None


def output(args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=4).stdout


def network_devices():
    return [line.split(':', 2) for line in output(
        ['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE', 'device', 'status']).splitlines()]


def network_overrides(config):
    path = config / 'network-types.json'
    return json.loads(path.read_text()) if path.is_file() else {}


def uplink_label(config):
    devices = network_devices()
    routes = []
    for family, destination in PUBLIC_DESTINATIONS:
        try:
            routes.extend(json.loads(output(['ip', '-j', family, 'route', 'get', destination])))
        except subprocess.CalledProcessError:
            continue  # This address family may have no public route.
    return choose(devices, routes, network_overrides(config))


def device_connectivity(interface, config):
    # Bind the actual HTTPS connection to the modem even when Wi-Fi owns the default route.
    try:
        subprocess.run([
            'curl', '--disable', '--noproxy', '*', '--interface', 'if!' + interface,
            '--proto', '=https', '--head', '--silent', '--output', '/dev/null',
            '--connect-timeout', '4', '--max-time', '8', '--url', cloud_origin(config),
        ], check=True, timeout=9,
            env={**os.environ, "RES_OPTIONS": "timeout:1 attempts:2"})
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'unknown'
    return 'online'


def cellular_status(config, sysusb=Path('/sys/bus/usb/devices')):
    """Return None when absent, or connectivity specific to a cellular device."""
    overrides = network_overrides(config)
    states = set()
    for interface, kind, state in network_devices():
        if classify(interface, kind, overrides) != '4G':
            continue
        if state != 'connected':
            states.add('offline')
            continue
        states.add(device_connectivity(interface, config))
    for state in ('online', 'unknown', 'offline'):
        if state in states:
            return state
    # A USB modem can be present before ECM has appeared or acquired an address.
    for vendor in sysusb.glob('*/idVendor'):
        try:
            identity = (vendor.read_text().strip(), vendor.with_name('idProduct').read_text().strip())
        except FileNotFoundError:
            continue  # The device may have been unplugged during enumeration.
        if identity == USB_ID:
            return 'offline'
    return None
