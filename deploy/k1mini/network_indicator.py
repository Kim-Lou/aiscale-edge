"""Select one uplink label without altering routing or treating camera Ethernet as LAN."""
import json
from pathlib import Path
import re
import subprocess

PRIORITY = {'LAN': 0, 'WIFI': 1, '4G': 2}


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
            if label in PRIORITY:
                return label
            description = ' '.join(p.read_text(errors='replace') for p in
                                   (parent / 'manufacturer', parent / 'product') if p.is_file())
            if re.search(r'quectel|fibocom|simcom|mobile broadband|lte modem|4g modem', description, re.I):
                return '4G'
    label = overrides.get(interface)
    if label in PRIORITY:
        return label
    driver = (device / 'driver').resolve().name
    if driver in {'qmi_wwan', 'cdc_mbim', 'huawei_cdc_ncm', 'sierra_net'}:
        return '4G'
    # Generic USB Ethernet can be a modem or a LAN adapter: do not guess.
    return None if usb else 'LAN'


def choose(devices, routes, overrides, sysnet=Path('/sys/class/net')):
    defaults = {r.get('dev') for r in routes if r.get('dst') == 'default'}
    candidates = []
    for interface, kind, state in devices:
        if state != 'connected' or interface not in defaults:
            continue
        label = classify(interface, kind, overrides, sysnet)
        if label:
            candidates.append((PRIORITY[label], interface, label))
    return min(candidates)[2] if candidates else None


def uplink_label(config):
    def output(args):
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=4).stdout
    devices = [line.split(':', 2) for line in output(
        ['nmcli', '-t', '-f', 'DEVICE,TYPE,STATE', 'device', 'status']).splitlines()]
    routes = []
    for family in ('-4', '-6'):
        routes.extend(json.loads(output(['ip', '-j', family, 'route', 'show', 'default'])))
    path = config / 'network-types.json'
    overrides = json.loads(path.read_text()) if path.is_file() else {}
    return choose(devices, routes, overrides)
