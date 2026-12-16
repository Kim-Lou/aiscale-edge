#!/usr/bin/python3
"""Standalone GTK weighing display for K1 MINI bench commissioning."""
from pathlib import Path
from datetime import datetime
import urllib.error
import hmac
import fcntl
import os
import platform
import shlex
import socket
import stat
import threading
import subprocess
import sys
import time

from device_pairing import heartbeat, pair, cloud_origin, parse_cloud_time
from urllib.parse import urlsplit
from network_indicator import cellular_status, uplink_label
from wifi_settings import show_wifi
from mouse_presence import mouse_present
from display_preferences import load_english
from offline_weighing import CardPending, CardQueued, is_card_scan, WeightValidationError, Weighing, normalize_qr_scan, timestamp
from cycle_journal import CycleNeedsRecovery

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

DISPLAY_VERSION = "1.3.31"
HEARTBEAT_SECONDS = 60
HEARTBEAT_TIMEOUT = 300


class FieldScreen(Gtk.Window):
    def __init__(self):
        super().__init__(title="AIScale")
        self.set_default_size(900, 500)
        self.set_decorated(False)
        self.fullscreen()
        self.connect("destroy", Gtk.main_quit)
        self.connect("realize", self.update_pointer)
        self.connect("key-press-event", self.key_pressed)
        self.camera_target = None
        self.camera_reachable = None
        self.camera_pending = False
        self.network_pending = False
        self.network_state = "unknown"
        self.heartbeat_pending = False
        self.last_heartbeat = None
        self.last_heartbeat_sent = None
        self.heartbeat_rejected = False
        self.timer = 0
        self.scan_buffer = ""
        self.scan_generation = 0
        self.person = ""
        self.stage = "idle"
        self.presence_pending = False
        self.has_load = False
        self.loaded_samples = 0
        self.empty_samples = 0
        self.cycle_needs_clear = True
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)
        self.pref = Path(GLib.get_user_config_dir()) / "aiscale-edge" / "display-language"
        data = Path(GLib.get_user_data_dir()) / "aiscale-edge" / "weighing"
        data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._instance_lock = os.fdopen(os.open(data / 'screen.lock', os.O_CREAT | os.O_RDWR, 0o600), 'w')
        fcntl.flock(self._instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.weighing = Weighing(self.pref.parent, data, Path(__file__).resolve().parents[2])
        self.card_pending = False
        self.qr_pending = False
        self.sync_pending = False
        id_file = self.pref.parent / "device-id"
        self.device_id = id_file.read_text().strip() if id_file.is_file() else "—"
        self.english = load_english(self.pref, str(Path(__file__).resolve().parents[2]) + ":" + DISPLAY_VERSION)
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        header.set_name("header")
        title_row = Gtk.Box(spacing=10)
        header.pack_start(title_row, False, False, 0)
        left = Gtk.Box(spacing=10)
        right = Gtk.Box()
        title_row.pack_start(left, False, False, 0)
        title_row.pack_end(right, False, False, 0)
        sides = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        sides.add_widget(left)
        sides.add_widget(right)
        self.brand = Gtk.Label()
        self.brand.set_xalign(0)
        self.brand.set_ellipsize(Pango.EllipsizeMode.END)
        self.brand.set_max_width_chars(18)
        left.pack_start(self.brand, False, False, 0)
        version_label = Gtk.Label(label=f"v{DISPLAY_VERSION}")
        left.pack_start(version_label, False, False, 0)
        self.status_strip = Gtk.Box(spacing=10)
        center = Gtk.Box(spacing=14)
        center.pack_start(self.status_strip, False, False, 0)
        title_row.set_center_widget(center)
        self.status_labels = []
        self.detail_labels = {}
        for icon in ("accessories-calculator-symbolic", "edit-find-symbolic",
                     "camera-photo-symbolic", "network-server-symbolic"):
            group = Gtk.Box(spacing=4)
            group.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON), False, False, 0)
            label = Gtk.Label()
            label.set_xalign(0)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            group.pack_start(label, True, True, 0)
            self.status_strip.pack_start(group, True, True, 0)
            self.status_labels.append(label)
        self.network_label = Gtk.Label(label="NET ?")
        center.pack_start(self.network_label, False, False, 0)
        self.language_button = Gtk.Button()
        self.language_button.connect("clicked", self.toggle_language)
        self.language_button.set_can_focus(False)
        self.settings_button = Gtk.Button()
        self.settings_button.set_image(Gtk.Image.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON))
        self.settings_button.set_can_focus(False)
        self.settings_button.connect("clicked", self.settings)
        right.set_spacing(8)
        right.pack_end(self.settings_button, False, False, 0)
        right.pack_end(self.language_button, False, False, 0)

        layout.pack_start(header, False, False, 0)
        self.weight = Gtk.DrawingArea()
        self.weight.set_name("weight")
        self.weight.connect("draw", self.draw_weight)
        self.weight.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.weight.connect("button-press-event", self.advance_prompt)
        layout.pack_start(self.weight, True, True, 0)
        self.prompt = Gtk.Label()
        self.prompt.set_name("prompt")
        self.prompt.set_line_wrap(True)
        self.prompt.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.prompt.set_justify(Gtk.Justification.CENTER)
        # Status is rendered at full size on the main canvas.
        self.footer = Gtk.Label()
        self.footer.set_name("footer")
        # No footer on the operator screen.
        css = Gtk.CssProvider()
        css.load_from_data(b"""
          window { background: white; color: black; }
          #header { background: black; color: white; padding: 8px; font: bold 16px sans-serif; }
          #prompt { font: bold 28px sans-serif; padding: 8px 12px; }
          #footer { background: #ededed; padding: 8px; font: 16px sans-serif; }
        """)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 600)
        self.refresh_labels()
        self.reset()
        # A restart cannot prove the old physical load was removed, even on first upgrade.
        self.stage = 'recovering'
        self.display('', 'REMOVE BIN')
        GLib.timeout_add_seconds(3, self.refresh_diagnostics)
        GLib.timeout_add_seconds(HEARTBEAT_SECONDS, self.send_heartbeat)
        GLib.timeout_add_seconds(5, self.background_sync)
        GLib.timeout_add_seconds(60, self.background_cards)
        self.background_cards()
        GLib.timeout_add(750, self.poll_presence)
        self.poll_presence()
        self.background_sync()
        self.send_heartbeat()
        GLib.timeout_add_seconds(15, self.check_network)
        self.check_network()
        GLib.timeout_add(500, self.update_pointer)
        self.set_focus(None)

    def update_pointer(self, *_):
        present = mouse_present()
        for widget in Gtk.Window.list_toplevels():
            window = widget.get_window()
            if window:
                cursor = None if present else Gdk.Cursor.new_for_display(
                    window.get_display(), Gdk.CursorType.BLANK_CURSOR)
                window.set_cursor(cursor)
        return True

    def draw_weight(self, widget, context):
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        def paint(value, y, area_height, color, family="DejaVu Sans"):
            text = widget.create_pango_layout(value)
            text.set_alignment(Pango.Alignment.CENTER)
            text.set_font_description(Pango.FontDescription(f"{family} Bold 100"))
            _, bounds = text.get_pixel_extents()
            if not bounds.width or not bounds.height:
                return
            scale = min(width * .9 / bounds.width, area_height * .78 / bounds.height)
            context.save()
            context.set_source_rgb(*color)
            context.translate((width - bounds.width * scale) / 2,
                              y + (area_height - bounds.height * scale) / 2)
            context.scale(scale, scale)
            context.move_to(-bounds.x, -bounds.y)
            PangoCairo.show_layout(context, text)
            context.restore()
        error = self.stage in {"invalid", "error"} or self.instruction in {"SAVE FAILED", "SCALE READ FAILED"}
        color = (.75, .08, .08) if error else (0, 0, 0)
        has_weight = bool(self.reading) and self.stage == "success"
        if has_weight:
            paint(self.localized_instruction(), 0, height * .14, color)
            digits = widget.create_pango_layout(self.reading)
            digits.set_font_description(Pango.FontDescription("DS-Digital Bold 100"))
            unit = widget.create_pango_layout("kg")
            unit.set_font_description(Pango.FontDescription("DejaVu Sans Bold 26"))
            _, number_bounds = digits.get_pixel_extents()
            _, unit_bounds = unit.get_pixel_extents()
            gap = 12
            group_width = number_bounds.width + gap + unit_bounds.width
            group_height = max(number_bounds.height, unit_bounds.height)
            if group_width <= 0 or group_height <= 0:
                return
            scale = min(width * .9 / group_width, height * .86 * .78 / group_height)
            context.save()
            context.set_source_rgb(0, 0, 0)
            context.translate((width - group_width * scale) / 2,
                              height * .14 + (height * .86 - group_height * scale) / 2)
            context.scale(scale, scale)
            context.move_to(-number_bounds.x, group_height - number_bounds.height - number_bounds.y)
            PangoCairo.show_layout(context, digits)
            context.move_to(number_bounds.width + gap - unit_bounds.x,
                            group_height - unit_bounds.height - unit_bounds.y)
            PangoCairo.show_layout(context, unit)
            context.restore()
        else:
            paint(self.localized_instruction(), 0, height, color)

    def advance_prompt(self, widget, event):
        if self.stage in {"invalid", "error"}:
            self.retry_ready(self.scan_generation)
        return True

    def poll_presence(self):
        if not self.presence_pending and self.stage in {'idle', 'ready', 'success', 'recovering'} and not self.scan_buffer:
            self.presence_pending = True
            generation = self.scan_generation
            threading.Thread(target=self.read_presence, args=(generation,), daemon=True).start()
        return True

    def read_presence(self, generation):
        try:
            grams = self.weighing.presence_grams()
        except Exception:
            grams = None
        GLib.idle_add(self.presence_finished, generation, grams)

    def presence_finished(self, generation, grams):
        self.presence_pending = False
        if generation != self.scan_generation or self.stage not in {'idle', 'ready', 'success', 'recovering'} or self.scan_buffer:
            return False
        self.loaded_samples = self.loaded_samples + 1 if grams is not None and grams > 1000 else 0
        self.empty_samples = self.empty_samples + 1 if grams is not None and grams <= 1000 else 0
        self.has_load = self.loaded_samples >= 3
        if self.empty_samples >= 3 and self.cycle_needs_clear:
            self.stage = 'clearing'
            self.has_load = False
            threading.Thread(target=self.finish_unload, args=(generation,), daemon=True).start()
        elif self.stage == 'recovering':
            if self.instruction != 'SAVE FAILED':
                self.display('', 'SCALE READ FAILED' if grams is None else 'REMOVE BIN')
        elif self.stage != 'success':
            self.stage = 'ready' if self.has_load else 'idle'
            if grams is None:
                self.display('', 'SCALE READ FAILED')
            else:
                self.display('', 'SCAN QR / TAP CARD' if self.has_load else 'PLACE BIN')
        return False

    def finish_unload(self, generation):
        try:
            self.weighing.finish_unloaded_cycle()
        except Exception as error:
            print(f'Cycle recovery blocked: {type(error).__name__}', file=sys.stderr)
            GLib.idle_add(self.unload_finished, generation, False)
        else:
            GLib.idle_add(self.unload_finished, generation, True)

    def unload_finished(self, generation, success):
        if generation != self.scan_generation:
            return False
        self.empty_samples = self.loaded_samples = 0
        self.has_load = False
        if success:
            self.cycle_needs_clear = False
            self.reset()
        else:
            self.stage = 'recovering'
            self.display('', 'SAVE FAILED')
        return False

    def retry_ready(self, generation):
        if generation == self.scan_generation and self.stage in {"invalid", "error"}:
            self.stage = "ready" if self.has_load else "idle"
            self.display("", "SCAN QR / TAP CARD" if self.has_load else "PLACE BIN")
            self.poll_presence()
        return False

    def tr(self, zh, en):
        return en if self.english else zh

    WEIGHING_FAILURES = {
        "configuration": "CHECK DEVICE SETTINGS",
        "cancelled": "WEIGHING CANCELLED",
        "scale_read": "SCALE READ FAILED",
        "load_missing": "LOAD TOO LOW",
        "over_limit": "WEIGHT LIMIT EXCEEDED",
        "unstable": "WEIGHT UNSTABLE",
        "weight_changed": "WEIGHT CHANGED",
        "capture_timeout": "CAMERA TIMEOUT",
        "capture_failed": "CAPTURE FAILED",
        "invalid_photo": "INVALID PHOTO",
    }
    TRANSLATIONS = {
        "PLACE BIN": "请放桶",
        "SCAN QR / TAP CARD": "请扫码或刷卡",
        "VERIFYING": "验证中",
        "WEIGHING": "称重中",
        "SUCCESS": "称重成功",
        "REMOVE BIN": "请移走桶",
        "PENDING APPROVAL": "等待授权",
        "OFFLINE / QUEUED": "离线待上报",
        "ACCESS DENIED\nTRY AGAIN": "未授权，请重试",
        "DEVICE NOT AUTHORIZED": "设备未授权",
        "NETWORK UNAVAILABLE": "网络连接失败",
        "VERIFICATION FAILED": "验证失败，请重试",
        "CHECK DEVICE SETTINGS": "请检查设备配置",
        "WEIGHING CANCELLED": "称重已取消",
        "SCALE READ FAILED": "读秤失败",
        "LOAD TOO LOW": "重量不足，请放好桶",
        "WEIGHT LIMIT EXCEEDED": "重量超限",
        "WEIGHT UNSTABLE": "重量不稳定",
        "WEIGHT CHANGED": "重量波动超限",
        "CAMERA TIMEOUT": "拍照超时",
        "CAPTURE FAILED": "拍照失败",
        "INVALID PHOTO": "照片无效",
        "SAVE FAILED": "保存失败",
        "WEIGHING FAILED": "称重失败",
    }

    def localized_instruction(self):
        return self.instruction if self.english else self.TRANSLATIONS.get(self.instruction, self.instruction)

    def toggle_language(self, *_):
        self.english = not self.english
        self.pref.parent.mkdir(parents=True, exist_ok=True)
        self.pref.write_text("en" if self.english else "zh")
        self.refresh_labels()
        self.weight.queue_draw()

    def refresh_labels(self):
        self.brand.set_text(self.device_id)
        self.brand.set_tooltip_text(self.device_id)
        self.language_button.set_label(self.tr("中文", "EN"))
        self.settings_button.set_tooltip_text(self.tr("设置", "Settings"))
        self.footer.set_text(self.tr("扫码或刷卡 · Esc 清台", "Scan QR or tap card · Esc to clear"))
        self.refresh_diagnostics()

    def diagnostic_rows(self):
        tr = self.tr
        config = {}
        try:
            lines = (self.pref.parent / "k1mini.conf").read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            key, _, value = line.partition("=")
            if key.strip() in {"SCALE_PORT", "SCAN_PORT", "SCAN_HID_DEVICE", "CAMERA_HOST", "CAMERA_PORT", "CAMERA_CHANNEL"}:
                try:
                    words = shlex.split(value, comments=True)
                    config[key.strip()] = words[0] if words else ""
                except ValueError:
                    continue
        rows = []
        for key, title in [("SCALE_PORT", tr("秤", "Scale")), ("SCAN_PORT", tr("扫码器", "Scanner"))]:
            port = config.get(key)
            hid = config.get("SCAN_HID_DEVICE") if key == "SCAN_PORT" else None
            port = hid or port
            status = tr("未配置", "Unset")
            if port:
                try:
                    available = stat.S_ISCHR(Path(port).stat().st_mode)
                except OSError:
                    available = False
                status = tr("端口就绪", "Port present") if available else tr("端口缺失", "Port missing")
            if hid and available:
                status = tr("USB 已接入", "USB present")
                port = str(Path(hid).resolve())
            rows.append((title, status, f"{port or '—'} · {status}"))
        host = config.get("CAMERA_HOST")
        port = config.get("CAMERA_PORT")
        target = (host, port)
        if target != self.camera_target:
            self.camera_target = target
            self.camera_reachable = None
        status = tr("未配置", "Unset")
        if host and port:
            if not self.camera_pending:
                self.camera_pending = True
                threading.Thread(target=self.probe_camera, args=(target,), daemon=True).start()
            if self.camera_reachable is None:
                status = tr("检测中", "Checking")
            else:
                status = tr("可达", "Reachable") if self.camera_reachable else tr("不可达", "Unreachable")
        endpoint = f"{host}:{port}" if host and port else "—"
        detail = f"SDK TCP {endpoint} · {status}"
        try:
            receipt = (self.pref.parent / "camera-capture.state").read_text().split()
            if len(receipt) == 4 and tuple(receipt[:2]) == target and receipt[2] in ("ok", "failed"):
                stamp = datetime.fromtimestamp(int(receipt[3])).strftime("%m-%d %H:%M:%S")
                outcome = tr("抓拍成功", "Captured") if receipt[2] == "ok" else tr("抓拍失败", "Capture failed")
                detail += f" · {tr('最近一次', 'Last')}: {outcome} {stamp}"
                if self.camera_reachable:
                    status = tr("已验证", "Verified") if receipt[2] == "ok" else outcome
        except (OSError, ValueError, OverflowError):
            pass
        rows.append((tr("摄像头", "Camera"), status, detail))
        cloud_connected = None
        if self.last_heartbeat_sent is not None:
            cloud_connected = time.monotonic() - self.last_heartbeat_sent < HEARTBEAT_TIMEOUT
        if self.heartbeat_rejected:
            cloud_connected = False
        cloud_status = {
            None: tr("待连接", "Awaiting connection"),
            True: tr("已连接", "Connected"),
            False: tr("未连接", "Disconnected"),
        }[cloud_connected]
        rows.append((tr("云平台", "Cloud"), cloud_status, cloud_status))
        return rows

    def check_network(self):
        if not self.network_pending:
            self.network_pending = True
            threading.Thread(target=self.probe_network, daemon=True).start()
        return True

    def probe_network(self):
        state = "unknown"
        try:
            result = subprocess.run(["nmcli", "-t", "networking", "connectivity", "check"],
                                    capture_output=True, text=True, timeout=6)
            value = result.stdout.strip()
            state = {"full": "online", "none": "offline", "limited": "local",
                     "portal": "portal"}.get(value, "unknown")
            if state == "unknown":
                # An external TCP endpoint checks Internet reachability, not cloud login.
                try:
                    endpoint = urlsplit(cloud_origin(self.pref.parent))
                    with socket.create_connection((endpoint.hostname, endpoint.port or 443), timeout=2):
                        state = "online"
                except (OSError, ValueError):
                    pass  # Failed single-endpoint checks cannot prove no Internet.
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            label = uplink_label(self.pref.parent)
        except (OSError, ValueError, subprocess.SubprocessError):
            label = None
        try:
            cellular = cellular_status(self.pref.parent)
        except (OSError, ValueError, subprocess.SubprocessError):
            cellular = None
        GLib.idle_add(self.finish_network, state, label, cellular)

    def finish_network(self, state, label=None, cellular=None):
        self.network_pending = False
        self.network_state = state
        text = {"online": "NET ON", "offline": "NET OFF", "local": "NET LOCAL",
                "portal": "NET LOGIN", "unknown": "NET ?"}[state]
        shown_state = cellular if cellular is not None else state
        shown_label = "4G" if cellular is not None else label or text
        mark = " ✓" if shown_state == "online" else " ×" if shown_state in {"offline", "local", "portal"} else " ?"
        self.network_label.set_text(shown_label + mark)
        if cellular is not None:
            self.network_label.set_tooltip_text("4G: " + cellular + "; system uplink: " + (label or "unknown"))
        else:
            self.network_label.set_tooltip_text("Internet: " + state + "; uplink selected by the system (IPv4, then IPv6)")
        return False

    def send_heartbeat(self):
        if self.heartbeat_pending or not (self.pref.parent / "device-token").is_file():
            return True

        self.heartbeat_pending = True
        threading.Thread(target=self.check_heartbeat, daemon=True).start()
        return True

    def check_heartbeat(self):
        sent_at = time.monotonic()
        receipt = None
        denied = False
        try:
            receipt = heartbeat(self.pref.parent, edge_version=DISPLAY_VERSION)
        except urllib.error.HTTPError as error:
            denied = error.code in (401, 403)
            error.close()
        except (OSError, ValueError, KeyError):
            pass
        GLib.idle_add(self.finish_heartbeat, receipt, denied, sent_at)

    def finish_heartbeat(self, receipt, denied, sent_at):
        self.heartbeat_pending = False
        if denied:
            self.heartbeat_rejected = True
        if receipt:
            self.heartbeat_rejected = False
            self.last_heartbeat_sent = sent_at
            self.last_heartbeat = parse_cloud_time(receipt["last_seen_at"]).astimezone()
            self.device_id = receipt["device_id"]
            self.brand.set_text(self.device_id)
            self.brand.set_tooltip_text(self.device_id)
        self.refresh_diagnostics()
        return False

    def probe_camera(self, target):
        try:
            with socket.create_connection((target[0], int(target[1])), timeout=1.5):
                reachable = True
        except (OSError, ValueError, OverflowError):
            reachable = False
        GLib.idle_add(self.finish_camera_probe, target, reachable)

    def finish_camera_probe(self, target, reachable):
        if self.camera_target == target:
            self.camera_reachable = reachable
        self.camera_pending = False
        return False

    def refresh_diagnostics(self):
        for index, (label, (title, status, detail)) in enumerate(zip(self.status_labels, self.diagnostic_rows())):
            good = status in {"端口就绪", "USB 已接入", "可达", "已验证", "已连接",
                              "Port present", "USB present", "Reachable", "Verified", "Connected"}
            pending = status in {"待连接", "检测中", "Awaiting connection", "Checking"}
            names = ("秤", "扫码", "相机", "云端") if not self.english else ("Scale", "Scan", "Cam", "Cloud")
            label.set_text(names[index] + (" ✓" if good else " …" if pending else " ×"))
            label.set_tooltip_text(detail)
            if title in self.detail_labels:
                self.detail_labels[title].set_text(detail)
        heartbeat_label = self.detail_labels.get(self.tr("最后成功心跳", "Last heartbeat"))
        if heartbeat_label and self.last_heartbeat:
            heartbeat_label.set_text(self.last_heartbeat.strftime("%Y-%m-%d %H:%M:%S"))
        if "network" in self.detail_labels:
            active = []
            for interface in sorted(Path("/sys/class/net").iterdir()):
                if interface.name == "lo":
                    continue
                try:
                    if (interface / "operstate").read_text().strip() == "up":
                        active.append(interface.name)
                except OSError:
                    continue
            self.detail_labels["network"].set_text(", ".join(active) or self.tr("无活动接口", "No active interface"))
        return True

    def settings(self, *_):
        dialog = Gtk.Dialog(title=self.tr("调试密码", "Diagnostics password"), transient_for=self, modal=True)
        dialog.add_button(self.tr("取消", "Cancel"), Gtk.ResponseType.CANCEL)
        box = dialog.get_content_area()
        box.set_border_width(12)
        box.set_spacing(6)
        try:
            pin = (self.pref.parent / "settings-pin").read_text().strip()
        except OSError:
            pin = ""
        if len(pin) != 6 or not pin.isascii() or not pin.isdigit():
            box.add(Gtk.Label(label=self.tr("请先配置六位设置密码", "Configure a six-digit settings PIN first")))
            dialog.show_all()
            dialog.run()
            dialog.destroy()
            return

        digits = ""
        indicator = Gtk.Label()
        message = Gtk.Label(label=self.tr("点击六位数字密码", "Click your six-digit PIN"))
        box.add(message)
        box.add(indicator)
        keypad = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        box.add(keypad)

        def redraw():
            indicator.set_text(" ".join(["●"] * len(digits) + ["○"] * (6 - len(digits))))

        def press(_, key):
            nonlocal digits
            if key == "clear":
                digits = ""
            elif key == "back":
                digits = digits[:-1]
            else:
                digits += key
            if len(digits) == 6:
                if hmac.compare_digest(digits, pin):
                    dialog.response(Gtk.ResponseType.OK)
                    return
                digits = ""
                message.set_text(self.tr("密码错误，请重试", "Incorrect PIN. Try again."))
            redraw()

        def enter_pin_with_keyboard(_, event):
            if event.keyval == Gdk.KEY_BackSpace:
                press(None, "back")
                return True
            if event.keyval == Gdk.KEY_Delete:
                press(None, "clear")
                return True
            value = Gdk.keyval_to_unicode(event.keyval)
            if ord("0") <= value <= ord("9"):
                press(None, chr(value))
                return True
            return False

        dialog.connect("key-press-event", enter_pin_with_keyboard)
        keys = list("123456789") + ["clear", "0", "back"]
        for index, key in enumerate(keys):
            caption = {"clear": self.tr("清空", "Clear"), "back": self.tr("退格", "Backspace")}.get(key, key)
            button = Gtk.Button.new_with_label(caption)
            button.set_size_request(72, 42)
            button.connect("clicked", press, key)
            keypad.attach(button, index % 3, index // 3, 1, 1)
        redraw()
        dialog.show_all()
        dialog.present()
        accepted = dialog.run() == Gtk.ResponseType.OK
        dialog.destroy()
        if accepted:
            self.show_settings()
        self.set_focus(None)

    def show_settings(self):
        get_os_info = getattr(GLib, "get_os_info", None)
        os_name = get_os_info("PRETTY_NAME") if get_os_info else None
        dialog = Gtk.Dialog(title=self.tr("设备设置", "Device settings"), transient_for=self, modal=True)
        dialog.add_button(self.tr("返回称重", "Back to weighing"), Gtk.ResponseType.CLOSE)
        grid = Gtk.Grid(column_spacing=24, row_spacing=12, margin=20)
        dialog.set_default_size(880, 520)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(grid)
        dialog.get_content_area().pack_start(scroll, True, True, 0)
        diagnostics = self.diagnostic_rows()
        rows = [(title, detail) for title, _, detail in diagnostics]
        network_label = self.tr("活动网络接口", "Active interfaces")
        rows.extend([
            (network_label, ""),
            (self.tr("最后成功心跳", "Last heartbeat"), self.tr("暂无回执", "No receipt")),
            (self.tr("设备编码", "Device ID"), self.device_id),
            (self.tr("现场屏版本", "Display version"), DISPLAY_VERSION),
            (self.tr("操作系统", "Operating system"), os_name or platform.system()),
            (self.tr("内核 / 架构", "Kernel / architecture"), platform.release() + " / " + platform.machine()),
        ])
        for row, (label, value) in enumerate(rows):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            widget = Gtk.Label(label=value, xalign=0)
            grid.attach(widget, 1, row, 1, 1)
            self.detail_labels["network" if label == network_label else label] = widget
        self.refresh_diagnostics()
        grid.attach(Gtk.Label(label="语言 / Language", xalign=0), 0, len(rows), 1, 1)
        language = Gtk.ComboBoxText()
        language.append("zh", "中文")
        language.append("en", "English")
        language.set_active_id("en" if self.english else "zh")
        grid.attach(language, 1, len(rows), 1, 1)
        code = Gtk.Entry(visibility=False, placeholder_text=self.tr("一次性配对码", "One-time pairing code"))
        connect = Gtk.Button(label=self.tr("配对 / 恢复激活", "Pair / resume activation"))
        status = Gtk.Label(xalign=0)
        grid.attach(code, 0, len(rows) + 1, 1, 1)
        grid.attach(connect, 1, len(rows) + 1, 1, 1)
        grid.attach(status, 0, len(rows) + 2, 2, 1)

        def start_pairing(_button):
            value = code.get_text().strip()
            code.set_text("")
            connect.set_sensitive(False)
            status.set_text(self.tr("正在配对", "Pairing"))
            def finish(message, activated):
                if activated:
                    self.heartbeat_rejected = False
                    self.last_heartbeat_sent = None
                    self.last_heartbeat = None
                    self.send_heartbeat()
                    self.background_cards()
                    self.background_sync()
                if dialog.get_visible():
                    status.set_text(message)
                    connect.set_sensitive(True)
                return False
            def run():
                try:
                    pair(self.pref.parent, value)
                    message = self.tr("设备凭证已激活", "Device key activated")
                    activated = True
                except (OSError, ValueError, KeyError):
                    activated = False
                    message = self.tr("配对未完成。可留空重试激活，或申请新配对码。",
                                       "Pairing incomplete. Leave blank to retry activation, or request a new code.")
                GLib.idle_add(finish, message, activated)
            threading.Thread(target=run, daemon=True).start()
        connect.connect("clicked", start_pairing)
        wifi = Gtk.Button(label=self.tr("Wi-Fi 配网", "Wi-Fi setup"))
        wifi.connect("clicked", lambda *_: show_wifi(dialog, self.tr, self.check_network))
        dialog.get_content_area().pack_start(wifi, False, False, 6)
        dialog.show_all()
        dialog.run()
        self.detail_labels.clear()
        selected = language.get_active_id()
        dialog.destroy()
        self.pref.parent.mkdir(parents=True, exist_ok=True)
        self.pref.write_text(selected)
        self.english = selected == "en"
        self.refresh_labels()
        self.display(self.reading, self.instruction)

    def display(self, reading, instruction):
        self.reading, self.instruction = reading, instruction
        self.weight.queue_draw()
        self.prompt.set_text(self.localized_instruction())

    def reset(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.scan_generation += 1
        self.scan_buffer = ""
        self.person = ""
        self.stage = "idle"
        self.has_load = False
        self.loaded_samples = self.empty_samples = 0
        self.current_event_id = None
        self.display("", "PLACE BIN")

    def submit_scan(self):
        self.timer = 0
        code, self.scan_buffer = self.scan_buffer, ""
        if not code:
            return False
        if self.stage not in {"idle", "ready", "invalid", "error"}:
            return False
        if not self.has_load and not is_card_scan(code):
            self.stage = "idle"
            self.display("", "PLACE BIN")
            return False
        self.stage = "checking"
        self.scan_generation += 1
        self.person = ""
        self.display("", "VERIFYING")
        threading.Thread(target=self.verify_scan, args=(code, self.scan_generation), daemon=True).start()
        return False

    def background_cards(self):
        if not self.card_pending and (self.pref.parent / "device-token").is_file():
            self.card_pending = True
            threading.Thread(target=self.sync_cards, daemon=True).start()
        return True

    def sync_cards(self):
        try:
            self.weighing.refresh_cards()
        except Exception as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            print(f"Card sync unavailable: {type(error).__name__}", file=sys.stderr)
        finally:
            self.card_pending = False

    def background_sync(self):
        if not (self.pref.parent / "device-token").is_file():
            return True
        # A slow upload must not delay grants or revocations, and vice versa.
        if not self.qr_pending:
            self.qr_pending = True
            threading.Thread(target=self.sync_qr, daemon=True).start()
        if not self.sync_pending:
            self.sync_pending = True
            threading.Thread(target=self.sync_weighing, daemon=True).start()
        return True

    def sync_qr(self):
        try:
            self.weighing.refresh()
        except (OSError, ValueError, KeyError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            print(f"QR snapshot unavailable: {type(error).__name__}", file=sys.stderr)
        finally:
            self.qr_pending = False

    def sync_weighing(self):
        # Queue upload is independent of QR-cache refresh and the operator screen.
        try:
            self.weighing.sync()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"Outbox sync unavailable: {error}", file=sys.stderr)
        finally:
            GLib.idle_add(self.sync_finished)

    def sync_finished(self):
        self.sync_pending = False
        return False

    def verify_scan(self, code, generation):
        scanned_at = timestamp()
        try:
            if is_card_scan(code):
                identity, mode = self.weighing.verify_card(code)
            else:
                identity, mode = self.weighing.verify(normalize_qr_scan(code))
        except CardPending:
            GLib.idle_add(self.weighing_failed, generation, "PENDING APPROVAL")
            return
        except CardQueued:
            GLib.idle_add(self.weighing_failed, generation, "OFFLINE / QUEUED")
            return
        except urllib.error.HTTPError as error:
            message = {401: "DEVICE NOT AUTHORIZED", 403: "ACCESS DENIED\nTRY AGAIN"}.get(
                error.code, "VERIFICATION FAILED")
            error.close()
            GLib.idle_add(self.weighing_failed, generation, message)
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            GLib.idle_add(self.weighing_failed, generation, "NETWORK UNAVAILABLE")
            return
        except Exception as error:
            print(f"Verification failed: {type(error).__name__}", file=sys.stderr)
            GLib.idle_add(self.weighing_failed, generation, "VERIFICATION FAILED")
            return
        GLib.idle_add(self.weighing_started, generation, identity, mode, scanned_at)

    def record_weighing(self, generation, identity, mode, scanned_at):
        try:
            grams = self.weighing.record(identity, mode, scanned_at,
                                         lambda: generation != self.scan_generation)
        except CycleNeedsRecovery as error:
            print(f'Local commit requires recovery: {type(error).__name__}', file=sys.stderr)
            GLib.idle_add(self.cycle_recovery_required, generation)
            return
        except WeightValidationError as error:
            print(f"Weighing failed: step={error.stage} code={error.code} reason={error}", file=sys.stderr)
            GLib.idle_add(self.weighing_failed, generation,
                          self.WEIGHING_FAILURES.get(error.code, "WEIGHING FAILED"))
            return
        except Exception as error:
            command = getattr(error, "cmd", [])
            step = Path(str(command[0])).name if command else "validation"
            print(f"Weighing failed: {type(error).__name__} step={step} "
                  f"timeout={getattr(error, 'timeout', None)} "
                  f"exit={getattr(error, 'returncode', None)}", file=sys.stderr)
            # Sensor and camera errors are classified at source. Remaining I/O is local storage.
            save_failure = isinstance(error, OSError) or step == "aiscale-edge"
            GLib.idle_add(self.weighing_failed, generation, "SAVE FAILED" if save_failure else "WEIGHING FAILED")
            return
        GLib.idle_add(self.weighing_saved, generation, grams, self.weighing.last_event_id)

    def cycle_recovery_required(self, generation):
        if generation == self.scan_generation:
            self.cycle_needs_clear = True
            self.empty_samples = self.loaded_samples = 0
            self.has_load = False
            self.stage = 'recovering'
            self.display('', 'SAVE FAILED')
        return False

    def weighing_started(self, generation, identity, mode, scanned_at):
        # Serialize the handoff with HID input on the GTK thread. A late answer
        # for a superseded scan must never start a second weighing.
        if generation != self.scan_generation or self.stage != "checking":
            return False
        if not self.has_load:
            return self.weighing_failed(generation, "PLACE BIN")
        self.person = identity["person"]
        self.stage = "weighing"
        self.cycle_needs_clear = True
        self.empty_samples = self.loaded_samples = 0
        self.display("", "WEIGHING")
        threading.Thread(target=self.record_weighing,
                         args=(generation, identity, mode, scanned_at), daemon=True).start()
        return False

    def weighing_failed(self, generation, message):
        if generation == self.scan_generation:
            self.stage = "error" if self.stage == "weighing" else "invalid"
            self.person = ""
            self.display("", message)
            GLib.timeout_add(3000, self.retry_ready, generation)
        return False

    def weighing_saved(self, generation, grams, event_id):
        if generation == self.scan_generation:
            # record() returns only after metadata and JPEG are committed locally.
            self.stage = "success"
            self.cycle_needs_clear = True
            self.empty_samples = self.loaded_samples = 0
            self.current_event_id = event_id
            self.display(f"{grams / 1000:.3f}".rstrip("0").rstrip("."), "SUCCESS")
            self.background_sync()
            GLib.timeout_add(2000, self.prompt_remove_bin, generation)
        return False

    def prompt_remove_bin(self, generation):
        if generation == self.scan_generation and self.stage == "success":
            self.display(self.reading, "REMOVE BIN")
        return False

    def key_pressed(self, window, event):
        if event.keyval in (Gdk.KEY_F1, Gdk.KEY_F2):
            self.settings()
            return True
        if event.keyval == Gdk.KEY_Escape:
            if self.stage not in {"checking", "weighing", "success", "recovering", "clearing"}:
                self.reset()
            return True
        if self.stage in {"weighing", "success", "recovering", "clearing"}:
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab):
            if not self.scan_buffer:
                return False
            if self.timer:
                GLib.source_remove(self.timer)
            self.submit_scan()
            return True
        value = Gdk.keyval_to_unicode(event.keyval)
        if value and chr(value).isprintable():
            if self.stage == "checking":
                # A slow lookup for an unknown card cannot hold up the next local scan.
                self.scan_generation += 1
                self.stage = "ready" if self.has_load else "idle"
            if self.has_load:
                self.stage = "ready"
                self.display("", "SCAN QR / TAP CARD")
            if self.timer:
                GLib.source_remove(self.timer)
            self.scan_buffer += chr(value)
            if len(self.scan_buffer) > 512:
                self.reset()
                return True
            # Some HID readers send no suffix. Finish after their character burst.
            self.timer = GLib.timeout_add(500, self.submit_scan)
            return True
        return False


if __name__ == "__main__":
    FieldScreen().show_all()
    Gtk.main()
