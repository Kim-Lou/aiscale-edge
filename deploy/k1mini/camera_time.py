"""Configure time and the channel name watermark on a directly connected Hikvision camera."""
import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import (
    HTTPDigestAuthHandler, HTTPPasswordMgrWithDefaultRealm, ProxyHandler, Request, build_opener,
)
import xml.etree.ElementTree as ET

from offline_weighing import read_hardware_config

NS = 'http://www.hikvision.com/ver20/XMLSchema'
ET.register_namespace('', NS)
SITE_ZONE = timezone(timedelta(hours=8))
CAMERA_ZONE = 'CST-8:00:00'
CLOCK = '/ISAPI/System/time'
SERVER = '/ISAPI/System/time/NtpServers/1'
NTP_EPOCH = 2208988800
INTERVAL = '5'


def route_source(host, interface):
    routes = json.loads(subprocess.check_output(['ip', '-j', '-4', 'route', 'get', host],
                                               text=True, timeout=4))
    if len(routes) != 1 or routes[0].get('dev') != interface or routes[0].get('gateway'):
        raise ValueError(f'Camera is not directly reachable on {interface}')
    return str(ipaddress.IPv4Address(routes[0]['prefsrc']))


def check_ntp(source):
    # Verify that the address the camera will use is serving a synchronized clock.
    request = bytearray(48)
    request[0] = 0x23
    now = time.time() + NTP_EPOCH
    struct.pack_into('!II', request, 40, int(now), int((now % 1) * 2**32))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        sock.connect((source, 123))
        sock.send(request)
        response = sock.recv(512)
    if (len(response) < 48 or response[0] >> 6 == 3 or response[0] & 7 != 4
            or not 1 <= response[1] <= 15 or response[24:32] != request[40:48]):
        raise ValueError(f'NTP service at {source}:123 is not synchronized')


def value(root, key):
    return root.findtext('{*}' + key)


def set_value(root, key, data):
    child = root.find('{*}' + key)
    if child is None:
        namespace = root.tag.rpartition('}')[0]
        tag = namespace + '}' + key if namespace else key
        child = ET.SubElement(root, tag)
    child.text = data


def desired(clock, server, source):
    return (value(clock, 'timeMode').lower() == 'ntp'
            and value(clock, 'timeZone') == CAMERA_ZONE
            and value(server, 'ipAddress') == source
            and value(server, 'portNo') == '123'
            and value(server, 'synchronizeInterval') == INTERVAL)


def drift_seconds(clock):
    camera_time = datetime.fromisoformat(value(clock, 'localTime'))
    if camera_time.utcoffset() is None:
        raise ValueError('Camera returned a time without an offset')
    return abs((datetime.now(SITE_ZONE) - camera_time).total_seconds())


class Camera:
    def __init__(self, host, username, config):
        self.origin = 'http://' + host
        auth = HTTPPasswordMgrWithDefaultRealm()
        with (config / 'camera-password').open() as password:
            if os.fstat(password.fileno()).st_mode & 0o077:
                raise PermissionError('camera-password must be private')
            auth.add_password(None, self.origin, username, password.read().rstrip('\n'))
        self.opener = build_opener(ProxyHandler({}), HTTPDigestAuthHandler(auth))

    def read(self, path):
        with self.opener.open(self.origin + path, timeout=5) as response:
            return ET.fromstring(response.read())

    def write(self, path, document):
        body = ET.tostring(document, encoding='utf-8', xml_declaration=True)
        request = Request(self.origin + path, data=body, method='PUT',
                          headers={'Content-Type': 'application/xml'})
        with self.opener.open(request, timeout=5) as response:
            reply = ET.fromstring(response.read())
        if value(reply, 'statusCode') != '1':
            raise ValueError(f'Camera rejected {path}: {value(reply, "subStatusCode")}')


def configure(camera, source, config, apply):
    clock, server = camera.read(CLOCK), camera.read(SERVER)
    matches = desired(clock, server, source)
    drift = drift_seconds(clock)
    if apply and (not matches or drift > 2):
        backup = Path(tempfile.mkdtemp(prefix='camera-time-backup-', dir=config))
        for name, document in (('time.xml', clock), ('ntp.xml', server)):
            (backup / name).write_bytes(ET.tostring(document, encoding='utf-8', xml_declaration=True))
        print(f'Previous camera settings: {backup}', flush=True)
        if not matches:
            host_name = server.find('{*}hostName')
            if host_name is not None:
                server.remove(host_name)
            for key, setting in (('addressingFormatType', 'ipaddress'), ('ipAddress', source),
                                 ('portNo', '123'), ('synchronizeInterval', INTERVAL)):
                set_value(server, key, setting)
            camera.write(SERVER, server)
        if drift > 2 or value(clock, 'timeZone') != CAMERA_ZONE:
            set_value(clock, 'timeMode', 'manual')
            set_value(clock, 'timeZone', CAMERA_ZONE)
            set_value(clock, 'localTime', datetime.now(SITE_ZONE).isoformat(timespec='seconds'))
            camera.write(CLOCK, clock)
        set_value(clock, 'timeMode', 'NTP')
        camera.write(CLOCK, clock)
        clock, server = camera.read(CLOCK), camera.read(SERVER)
        matches, drift = desired(clock, server, source), drift_seconds(clock)
    print(f'Camera {value(clock, "localTime")}, mode {value(clock, "timeMode")}; '
          f'NTP {value(server, "ipAddress") or value(server, "hostName")}:{value(server, "portNo")}, '
          f'every {value(server, "synchronizeInterval")} min; offset {drift:.1f}s')
    if apply and (not matches or drift > 2):
        raise ValueError('Camera time or NTP settings did not verify after applying')


def configure_name(camera, channel, expected, config, apply):
    path = f'/ISAPI/System/Video/inputs/channels/{channel}'
    overlays = path + '/overlays/'
    label_path = overlays + 'channelNameOverlay'
    date_path = overlays + 'dateTimeOverlay'
    video, label = camera.read(path), camera.read(label_path)
    current = value(label, 'name') or value(video, 'name')
    visible = value(label, 'enabled') == 'true'
    if apply and (current != expected or not visible):
        date = camera.read(date_path)
        backup = Path(tempfile.mkdtemp(prefix='camera-osd-backup-', dir=config))
        for filename, document in (('channel.xml', video), ('name.xml', label), ('date.xml', date)):
            (backup / filename).write_bytes(ET.tostring(document, encoding='utf-8', xml_declaration=True))
        custom_label = bool(value(label, 'name'))
        if custom_label:
            set_value(label, 'name', expected)
        elif current != expected:
            set_value(video, 'name', expected)
            camera.write(path, video)
        if not visible or (custom_label and current != expected):
            set_value(label, 'enabled', 'true')
            camera.write(label_path, label)
        video, label = camera.read(path), camera.read(label_path)
        current = value(label, 'name') or value(video, 'name')
        visible = value(label, 'enabled') == 'true'
        if ET.tostring(camera.read(date_path)) != ET.tostring(date):
            raise ValueError('Date/time overlay changed unexpectedly')
        print(f'Previous camera watermark settings: {backup}')
    print(f'Camera name watermark: {current}; visible: {visible}')
    if apply and (current != expected or not visible):
        raise ValueError('Camera name watermark did not verify after applying')


def main():
    default = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'aiscale-edge'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=default)
    parser.add_argument('--apply', action='store_true', help='Apply camera settings')
    parser.add_argument('--name', help='Check or set the camera name watermark, for example scale002')
    parser.add_argument('--if-configured', action='store_true', help='Skip boards without a configured camera')
    args = parser.parse_args()
    try:
        settings = read_hardware_config(args.config)
        if not settings.get('CAMERA_HOST') and args.if_configured:
            print('Camera time setup skipped: camera address is unconfigured')
            return 0
        host = str(ipaddress.IPv4Address(settings['CAMERA_HOST']))
        source = route_source(host, settings.get('CAMERA_INTERFACE') or 'end1')
        camera = Camera(host, settings.get('CAMERA_USER') or 'admin', args.config)
        if args.name:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,31}', args.name):
                raise ValueError('Camera name must be 1–32 letters, digits, underscores or hyphens')
            configure_name(camera, int(settings.get('CAMERA_CHANNEL') or '1'), args.name,
                           args.config, args.apply)
        check_ntp(source)
        configure(camera, source, args.config, args.apply)
    except (OSError, ValueError, KeyError, AttributeError, URLError, ET.ParseError,
            subprocess.SubprocessError) as exc:
        parser.exit(1, f'Camera time: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
