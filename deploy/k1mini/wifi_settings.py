"""PIN-gated Wi-Fi setup using NetworkManager's native credential editor."""
import os
from pathlib import Path
import subprocess
import threading


def saved_wifi():
    result = subprocess.run(['nmcli', '-t', '--escape', 'no', '-f', 'UUID,TYPE,NAME',
                             'connection', 'show'], capture_output=True, text=True,
                            timeout=8, check=True)
    profiles = []
    for line in result.stdout.splitlines():
        fields = line.split(':', 2)
        if len(fields) == 3 and fields[1] == '802-11-wireless':
            profiles.append((fields[0], fields[2]))
    return profiles


def connect_wifi(uuid):
    # UUID is selected from NetworkManager, never shell-interpolated; no passwords in argv/logs.
    if uuid not in {key for key, _ in saved_wifi()}:
        raise ValueError('Wi-Fi profile no longer exists')
    subprocess.run(['nmcli', '--wait', '30', 'connection', 'up', 'uuid', uuid],
                   capture_output=True, text=True, timeout=35, check=True)


def show_wifi(parent, tr, on_changed):
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk, GLib
    dialog = Gtk.Dialog(title=tr('Wi-Fi 配网', 'Wi-Fi setup'), transient_for=parent, modal=True)
    dialog.set_default_size(580, 260)
    dialog.add_button(tr('返回', 'Back'), Gtk.ResponseType.CLOSE)
    box = dialog.get_content_area()
    box.set_spacing(12)
    box.set_border_width(16)
    hint = Gtk.Label(label=tr('添加或修改网络后，刷新列表并连接。密码由系统网络管理器保存。',
                             'Add or edit a network, then refresh and connect. NetworkManager stores passwords.'))
    hint.set_line_wrap(True)
    box.add(hint)
    row = Gtk.Box(spacing=12)
    box.add(row)
    add = Gtk.Button(label=tr('添加网络', 'Add network'))
    manage = Gtk.Button(label=tr('管理网络', 'Manage networks'))
    refresh = Gtk.Button(label=tr('刷新', 'Refresh'))
    for button in (add, manage, refresh): row.add(button)
    chooser = Gtk.ComboBoxText()
    box.add(chooser)
    connect = Gtk.Button(label=tr('连接所选 Wi-Fi', 'Connect selected Wi-Fi'))
    box.add(connect)
    status = Gtk.Label(xalign=0)
    status.set_line_wrap(True)
    box.add(status)
    alive = [True]
    busy = [False]

    def finish(profiles, error, connecting):
        if not alive[0]: return False
        busy[0] = False
        for button in (add, manage, refresh): button.set_sensitive(True)
        if connecting:
            status.set_text(tr('Wi-Fi 已连接，正在检查互联网。', 'Wi-Fi connected. Checking Internet.') if not error else
                            tr('连接失败。请检查信号、系统授权和已保存的密码，再重试。',
                               'Connection failed. Check signal, system authorization and saved password, then retry.'))
            on_changed()
        else:
            chooser.remove_all()
            for uuid, name in profiles: chooser.append(uuid, name)
            if profiles: chooser.set_active(0)
            status.set_text(tr('读取网络失败。', 'Cannot read networks.') if error else
                            tr('请选择网络；没有记录时请先添加。', 'Select a network, or add one first.'))
        chooser.set_sensitive(True)
        connect.set_sensitive(chooser.get_active_id() is not None)
        return False

    def run(connecting=False):
        if busy[0]: return
        uuid = chooser.get_active_id()
        if connecting and not uuid: return
        busy[0] = True
        for widget in (add, manage, refresh, chooser, connect): widget.set_sensitive(False)
        status.set_text(tr('连接中…', 'Connecting…') if connecting else tr('读取中…', 'Loading…'))
        def work():
            profiles, error = [], False
            try:
                if connecting: connect_wifi(uuid)
                else: profiles = saved_wifi()
            except (OSError, ValueError, subprocess.SubprocessError): error = True
            GLib.idle_add(finish, profiles, error, connecting)
        threading.Thread(target=work, daemon=True).start()

    def edit(_button, create):
        env = dict(os.environ)
        bus = Path('/run/user') / str(os.getuid()) / 'bus'
        if bus.exists(): env.setdefault('DBUS_SESSION_BUS_ADDRESS', 'unix:path=' + str(bus))
        try:
            subprocess.Popen(['nm-connection-editor', '--type', '802-11-wireless',
                              '--create' if create else '--show'], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            status.set_text(tr('在系统窗口填写网络名称和 Wi-Fi 安全性，保存后返回刷新。',
                               'Set the network name and Wi-Fi security in the system window; save, then refresh.'))
        except OSError:
            status.set_text(tr('缺少系统配网组件 network-manager-gnome。',
                               'Missing system component: network-manager-gnome.'))
    add.connect('clicked', edit, True)
    manage.connect('clicked', edit, False)
    refresh.connect('clicked', lambda *_: run())
    connect.connect('clicked', lambda *_: run(True))
    dialog.show_all()
    run()
    dialog.run()
    alive[0] = False
    dialog.destroy()
