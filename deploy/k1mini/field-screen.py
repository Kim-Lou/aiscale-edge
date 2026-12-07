#!/usr/bin/python3
"""Standalone GTK weighing display for K1 MINI bench commissioning."""
from pathlib import Path
from datetime import datetime
import urllib.error
import hmac
import platform
import shlex
import socket
import stat
import threading
import subprocess
import sys
import time

from device_pairing import heartbeat, pair
from offline_weighing import Weighing, normalize_qr_scan, timestamp

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

DISPLAY_VERSION = "1.2.1"
HEARTBEAT_SECONDS = 60
HEARTBEAT_TIMEOUT = 300


class FieldScreen(Gtk.Window):
    def __init__(self):
        super().__init__(title="AIScale Edge · 独立称重屏")
        self.set_default_size(900, 500)
        self.fullscreen()
        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.key_pressed)
        self.camera_target = None
        self.camera_reachable = None
        self.camera_pending = False
        self.heartbeat_pending = False
        self.last_heartbeat = None
        self.last_heartbeat_sent = None
        self.heartbeat_rejected = False
        self.timer = 0
        self.scan_buffer = ""
        self.scan_generation = 0
        self.person = ""
        self.stage = "idle"
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(layout)
        self.pref = Path(GLib.get_user_config_dir()) / "aiscale-edge" / "display-language"
        data = Path(GLib.get_user_data_dir()) / "aiscale-edge" / "weighing"
        self.weighing = Weighing(self.pref.parent, data, Path(__file__).resolve().parents[2])
        self.sync_pending = False
        id_file = self.pref.parent / "device-id"
        self.device_id = id_file.read_text().strip() if id_file.is_file() else "—"
        self.english = self.pref.is_file() and self.pref.read_text().strip() == "en"
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        header.set_name("header")
        title_row = Gtk.Box(spacing=12)
        header.pack_start(title_row, False, False, 0)
        self.brand = Gtk.Label()
        self.brand.set_xalign(0)
        self.brand.set_ellipsize(Pango.EllipsizeMode.END)
        title_row.pack_start(self.brand, True, True, 0)
        self.status_strip = Gtk.Box(spacing=8, homogeneous=True)
        header.pack_start(self.status_strip, False, False, 0)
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
        self.settings_button = Gtk.Button()
        self.settings_button.connect("clicked", self.settings)
        title_row.pack_end(self.settings_button, False, False, 0)
        version_label = Gtk.Label(label=f"v{DISPLAY_VERSION}")
        title_row.pack_end(version_label, False, False, 0)
        layout.pack_start(header, False, False, 0)
        self.weight = Gtk.DrawingArea()
        self.weight.set_name("weight")
        self.weight.connect("draw", self.draw_weight)
        layout.pack_start(self.weight, True, True, 0)
        self.prompt = Gtk.Label()
        self.prompt.set_name("prompt")
        self.prompt.set_line_wrap(True)
        self.prompt.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.prompt.set_justify(Gtk.Justification.CENTER)
        layout.pack_start(self.prompt, False, False, 0)
        self.footer = Gtk.Label()
        self.footer.set_name("footer")
        layout.pack_start(self.footer, False, False, 0)
        css = Gtk.CssProvider()
        css.load_from_data(b"""
          window { background: white; color: black; }
          #header { background: black; color: white; padding: 8px 12px; font: bold 16px sans-serif; }
          #prompt { font: bold 28px sans-serif; padding: 8px 12px; }
          #footer { background: #ededed; padding: 8px; font: 16px sans-serif; }
        """)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 600)
        self.refresh_labels()
        self.reset()
        GLib.timeout_add_seconds(3, self.refresh_diagnostics)
        GLib.timeout_add_seconds(HEARTBEAT_SECONDS, self.send_heartbeat)
        GLib.timeout_add_seconds(5, self.background_sync)
        self.background_sync()
        self.send_heartbeat()
        self.set_focus(None)

    def draw_weight(self, widget, context):
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        # Measure the digits and unit together, including the system's fallback font.
        text = widget.create_pango_layout("")
        reading = GLib.markup_escape_text(self.reading)
        text.set_markup(
            f'<span font_family="DS-Digital" weight="bold" size="102400">{reading}</span>'
            '<span font_family="sans-serif" size="25600"> kg</span>', -1)
        _, bounds = text.get_pixel_extents()
        if bounds.width <= 0 or bounds.height <= 0:
            return
        scale = min(width * 0.78 / bounds.width, height * 0.72 / bounds.height)
        context.save()
        context.translate((width - bounds.width * scale) / 2,
                          (height - bounds.height * scale) / 2)
        context.scale(scale, scale)
        context.move_to(-bounds.x, -bounds.y)
        PangoCairo.show_layout(context, text)
        context.restore()

    def tr(self, zh, en):
        return en if self.english else zh

    def refresh_labels(self):
        self.brand.set_text("AIScale Edge     /     " + self.device_id)
        self.settings_button.set_label(self.tr("设置  F2", "Settings  F2"))
        self.footer.set_text(self.tr("请使用扫码器 · Esc 清台", "Scan a QR code · Esc to clear"))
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
            receipt = heartbeat(self.pref.parent)
        except urllib.error.HTTPError as error:
            denied = error.code in (401, 403)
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
            self.last_heartbeat = datetime.fromisoformat(receipt["last_seen_at"]).astimezone()
            self.device_id = receipt["device_id"]
            self.brand.set_text("AIScale Edge     /     " + self.device_id)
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
        for label, (title, status, detail) in zip(self.status_labels, self.diagnostic_rows()):
            label.set_text(title + " " + status)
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
        dialog.get_content_area().add(grid)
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
        prompts = {"请扫码开始称重": "Scan to start weighing", "扫码成功，请称重": "Scan accepted. Place item on scale.",
                   "正在称重，请勿移动物品": "Weighing. Keep the item still.", "重量已锁定": "Weight locked",
                   "称重完成，请移走物品": "Weighing complete. Remove item."}
        prompts.update({"正在核验二维码": "Verifying QR code", "二维码无效或未授权": "QR invalid or not assigned",
                        "云平台连接失败，请重扫": "Cloud unavailable. Scan again.",
                        "设备凭证异常": "Device credential error"})
        text = self.tr(instruction, prompts.get(instruction, instruction))
        self.prompt.set_text((self.person + " · " if self.person else "") + text)

    def reset(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.scan_generation += 1
        self.scan_buffer = ""
        self.person = ""
        self.stage = "idle"
        self.display("0.00", "请扫码开始称重")

    def submit_scan(self):
        self.timer = 0
        code, self.scan_buffer = self.scan_buffer, ""
        if not code:
            return False
        self.stage = "checking"
        self.scan_generation += 1
        self.person = ""
        self.display("0.00", "正在核验二维码")
        threading.Thread(target=self.verify_scan, args=(code, self.scan_generation), daemon=True).start()
        return False

    def background_sync(self):
        if not self.sync_pending and (self.pref.parent / "device-token").is_file():
            self.sync_pending = True
            threading.Thread(target=self.sync_weighing, daemon=True).start()
        return True

    def sync_weighing(self):
        try:
            self.weighing.refresh()
        except (OSError, ValueError, KeyError) as error:
            print(f"QR snapshot unavailable: {type(error).__name__}", file=sys.stderr)
        else:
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
            code = normalize_qr_scan(code)
        except ValueError:
            print(f"Rejected QR input: length={len(code)}", file=sys.stderr)
            GLib.idle_add(self.weighing_failed, generation, "扫码输入不完整，请重扫")
            return
        try:
            identity, mode = self.weighing.verify(code)
        except urllib.error.HTTPError as error:
            message = {401: "设备凭证异常", 403: "二维码无效或未授权"}.get(
                error.code, "云平台连接失败，请重扫")
            GLib.idle_add(self.weighing_failed, generation, message)
            return
        except (OSError, ValueError, KeyError):
            GLib.idle_add(self.weighing_failed, generation, "云平台连接失败，请重扫")
            return
        GLib.idle_add(self.weighing_started, generation, identity["person"])
        try:
            grams = self.weighing.record(identity, mode, scanned_at,
                                         lambda: generation != self.scan_generation)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            print(f"Weighing failed: {type(error).__name__}", file=sys.stderr)
            GLib.idle_add(self.weighing_failed, generation, "采集失败，请检查秤和相机后重扫")
            return
        GLib.idle_add(self.weighing_saved, generation, grams)

    def weighing_started(self, generation, person):
        if generation == self.scan_generation:
            self.person = person
            self.stage = "weighing"
            self.display("0.00", "正在称重，请勿移动物品")
        return False

    def weighing_failed(self, generation, message):
        if generation == self.scan_generation:
            self.stage = "idle"
            self.display("0.00", message)
        return False

    def weighing_saved(self, generation, grams):
        if generation == self.scan_generation:
            self.stage = "done"
            self.display(f"{grams / 1000:.3f}", "已保存到本机，联网自动补传")
            self.background_sync()
        return False

    def key_pressed(self, window, event):
        if event.keyval == Gdk.KEY_F2:
            self.settings()
            return True
        if event.keyval == Gdk.KEY_Escape:
            if self.stage not in {"checking", "weighing"}:
                self.reset()
            return True
        if self.stage in {"checking", "weighing", "done"}:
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
