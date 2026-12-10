import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from urllib.error import HTTPError
import html
import json
import os
import re
import sys

preview = Path(__file__).resolve().parent
sys.path.insert(0, str(preview.parent / 'deploy' / 'k1mini'))
from device_pairing import heartbeat, pair

host = '127.0.0.1:18765'
origin = 'http://' + host
cloud = 'https://scale.qlzjgz.cn'


class EdgePage(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def render(self, message='', status=200, receipt=None, cloud_status=None):
        device = (config / 'device-id').read_text().strip() if (config / 'device-id').exists() else ''
        if self.command == 'POST':
            page = json.dumps({'message': message, 'receipt': receipt, 'cloud_status': cloud_status}, ensure_ascii=False).encode()
            content_type = 'application/json; charset=utf-8'
        else:
            text = (preview / 'index.html').read_text()
            text = re.sub(r'<html(?=[\s>])', '<html data-local-pairing="enabled"', text, count=1)
            text = text.replace('name="device" required', 'name="device" value="' + html.escape(device) + '" required')
            if (config / 'device-token').is_file():
                text = text.replace('data-local-pairing="enabled"', 'data-local-pairing="enabled" data-device-key="present"', 1)
            page = text.encode()
            content_type = 'text/html; charset=utf-8'
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(page)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(page)

    def do_GET(self):
        if self.path == '/DS-DIGIB-2.ttf' and self.headers.get('Host') == host:
            self.send_response(200)
            self.send_header('Content-Type', 'font/ttf')
            self.end_headers()
            self.wfile.write((preview / 'DS-DIGIB-2.ttf').read_bytes())
            return
        if self.path != '/' or self.headers.get('Host') != host:
            self.send_error(404)
            return
        self.render()

    def do_POST(self):
        if self.path != '/edge-settings' or self.headers.get('Host') != host or self.headers.get('Origin') != origin:
            self.send_error(403)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1024:
                self.send_error(400)
                return
            data = parse_qs(self.rfile.read(size).decode())
            device = data['device'][0].strip()
            action = data['action'][0]
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}', device):
                self.render('设备编号格式无效。', 400)
                return
            if action == 'pair':
                code = data.get('code', [''])[0].strip()
                if not re.fullmatch(r'[0-9a-f]{32}', code):
                    self.render('请输入 32 位小写十六进制配对码。', 400)
                    return
                (config / 'device-id').write_text(device + '\n')
                pair(config, code)
                self.render('配对完成，新设备 Key 已激活。')
                return
            if (config / 'device-id').read_text().strip() != device:
                self.render('请先使用此设备编号配对。', 400)
                return
            if action == 'resume':
                pair(config, '')
                self.render('设备 Key 已激活。')
                return
            if action == 'heartbeat':
                result = heartbeat(config)
                self.render('云端已确认心跳', receipt=result)
                return
            self.send_error(400)
        except HTTPError as error:
            self.render(f'云平台返回 HTTP {error.code}。请核对更新状态及配对码。', 400, cloud_status=error.code)
        except (OSError, ValueError, KeyError):
            self.render('操作未完成。请检查网络，或在已有待激活 Key 时使用「恢复激活」。', 400)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run the local AIScale Edge browser preview.')
    parser.add_argument('--config', type=Path, default=Path.home() / '.config' / 'aiscale-edge' / 'preview')
    config = parser.parse_args().config
    os.umask(0o077)
    config.mkdir(parents=True, mode=0o700, exist_ok=True)
    (config / 'cloud-url').write_text(cloud + '\n')
    HTTPServer(('127.0.0.1', 18765), EdgePage).serve_forever()
