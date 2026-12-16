#!/usr/bin/env python3
"""Transactional, site-specific hardening for scale001/scale002. Run apply with sudo."""
import fcntl, gzip, json, os, shutil, socket, subprocess, sys, tempfile
from pathlib import Path
STATE=Path('/var/lib/aiscale-security')
RULES=Path('/etc/aiscale-security.nft')
UNIT=Path('/etc/systemd/system/aiscale-firewall.service')
SERVICES=('vsftpd.service','rpcbind.socket','rpcbind.service')

def run(args, check=True):
    return subprocess.run(args,check=check,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)

def save(path, text, mode=0o600):
    path.write_text(text);path.chmod(mode)

def rollback():
    if not (STATE/'pending').exists():return
    run(['systemctl','disable','--now','aiscale-firewall.service'],False)
    run(['nft','delete','table','inet','aiscale_guard'],False)
    for path in (RULES,UNIT):path.unlink(missing_ok=True)
    old=STATE/'hosts.before'
    if old.exists():shutil.copy2(old,'/etc/hosts')
    run(['systemctl','daemon-reload'],False)
    for name, info in json.loads((STATE/'services.json').read_text()).items():
        if not info['enabled'].startswith('masked'):
            run(['systemctl','unmask',name],False)
            if info['enabled']=='enabled':run(['systemctl','enable',name],False)
            elif info['enabled']=='enabled-runtime':run(['systemctl','enable','--runtime',name],False)
        if info['active']=='active':run(['systemctl','start',name],False)
    (STATE/'pending').unlink(missing_ok=True)
    save(STATE/'result','ROLLED BACK\n')
    print('ROLLED BACK: previous SSH settings/services restored; only our firewall table removed.',flush=True)

def firewall_supported():
    try:
        with gzip.open('/proc/config.gz','rt') as stream:config=stream.read().splitlines()
    except OSError:
        return None
    return all(any(line in config for line in (name+'=y',name+'=m'))
               for name in ('CONFIG_NF_TABLES','CONFIG_NF_CONNTRACK'))

def mask_service(name, local, backup):
    run(['systemctl','stop',name])
    run(['systemctl','disable',name],False)
    source=local/name
    if source.is_symlink() and os.readlink(source)=='/dev/null':return
    if source.exists() or source.is_symlink():
        shutil.copy2(source,backup/name,follow_symlinks=False)
        source.unlink()
    run(['systemctl','mask',name])

def services_only():
    host=socket.gethostname()
    if host not in ('scale001','scale002'):raise SystemExit('Wrong target hostname')
    if run(['findmnt','-rn','-t','nfs,nfs4,cifs'],False).stdout.strip():raise SystemExit('Remote mounts present; review RPC first.')
    base=Path('/var/lib/aiscale-service-security');base.mkdir(mode=0o700,exist_ok=True)
    lock=(base/'lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    names=('kickpi-usb-adb.timer','kickpi-usb-adb.service','usb-gadget.service')+SERVICES
    if (base/'result').exists() and (base/'result').read_text().startswith('SERVICES_DISABLED'):
        if all(run(['systemctl','is-active',n],False).stdout.strip()!='active' for n in names) and run(['pgrep','-x','adbd'],False).returncode!=0:
            print('Already disabled; SSH unchanged. No host firewall.');return
        raise SystemExit('Previously disabled services became active; inspect before repeating.')
    backup=Path(tempfile.mkdtemp(prefix='attempt-',dir=base));local=Path('/etc/systemd/system')
    states={name:{'enabled':run(['systemctl','is-enabled',name],False).stdout.strip(),
                  'active':run(['systemctl','is-active',name],False).stdout.strip()} for name in names}
    save(backup/'services.json',json.dumps(states))
    units=backup/'local-units';units.mkdir(mode=0o700)
    shutil.copy2('/etc/hosts',backup/'hosts.before')
    try:
        for name in names:
            if states[name]['enabled'] not in ('not-found',''):mask_service(name,local,units)
        run(['systemctl','daemon-reload'])
        if run(['pgrep','-x','adbd'],False).returncode==0:
            raise RuntimeError('ADB still running; restoring prior services.')
        hosts=Path('/etc/hosts')
        if not any(host in line.split('#',1)[0].split()[1:] for line in hosts.read_text().splitlines()):
            with hosts.open('a') as stream:stream.write('\n127.0.1.1 '+host+'\n')
        save(base/'result','SERVICES_DISABLED; NO_HOST_FIREWALL\n')
        print('FTP/RPC/ADB disabled, including USB ADB. SSH unchanged. Host firewall is NOT enabled.',flush=True)
        print('Backup: '+str(backup),flush=True)
    except BaseException:
        for name,info in states.items():
            if info['enabled'] not in ('not-found','') and not info['enabled'].startswith('masked'):
                run(['systemctl','unmask',name],False)
            saved=units/name
            if saved.exists() or saved.is_symlink():
                (local/name).unlink(missing_ok=True)
                shutil.copy2(saved,local/name,follow_symlinks=False)
        run(['systemctl','daemon-reload'],False)
        for name,info in states.items():
            if info['enabled']=='enabled':run(['systemctl','enable',name],False)
            if info['active']=='active':run(['systemctl','start',name],False)
        shutil.copy2(backup/'hosts.before','/etc/hosts')
        save(base/'result','FAILED; SERVICE_RESTORE_ATTEMPTED\n')
        raise

def apply():
    if firewall_supported() is False:
        raise SystemExit('Vendor kernel lacks NF_TABLES/NF_CONNTRACK. No firewall changes made. Use --services-only for service reduction; this also disables USB ADB while leaving SSH unchanged.')
    host=socket.gethostname()
    if host not in ('scale001','scale002'):raise SystemExit('Wrong target hostname')
    if STATE.exists():raise SystemExit('Existing security state found; inspect before reapplying.')
    if any(p.exists() for p in (RULES,UNIT)):raise SystemExit('Reserved security configuration already exists.')
    if run(['findmnt','-rn','-t','nfs,nfs4,cifs'],False).stdout.strip():raise SystemExit('Remote mounts exist: review RPC dependency first.')
    key=Path('/home/kickpi/.ssh/authorized_keys')
    if not key.is_file() or not key.read_text().strip():raise SystemExit('Missing kickpi authorized keys')
    # Keep vendor holds; refuse broad dependency changes or removals.
    if not shutil.which('nft'):
        plan=run(['apt-get','-s','--no-remove','install','nftables']).stdout
        changes={line.split()[1] for line in plan.splitlines() if line.startswith('Inst ')}
        if changes-{'nftables','libnftables1','libnftnl11'} or any(line.startswith('Remv ') for line in plan.splitlines()):
            raise SystemExit('Unexpected package changes; review APT plan manually.')
        print('Installing nftables tooling only...',flush=True)
        subprocess.run(['apt-get','-y','--no-remove','install','nftables'],check=True)
    existing=run(['nft','list','ruleset']).stdout
    # Do not overwrite or assume compatibility with existing firewall policy.
    if existing.strip():raise SystemExit('Existing nftables rules found; review before adding policy.')
    STATE.mkdir(mode=0o700)
    shutil.copy2(__file__,STATE/'harden.py');(STATE/'harden.py').chmod(0o700)
    shutil.copy2('/etc/hosts',STATE/'hosts.before')
    status={name:{'enabled':run(['systemctl','is-enabled',name],False).stdout.strip(),
                  'active':run(['systemctl','is-active',name],False).stdout.strip()} for name in SERVICES}
    save(STATE/'services.json',json.dumps(status))
    save(STATE/'pending','pending\n')
    run(['systemd-run','--unit=aiscale-security-rollback','--on-active=10m',
         '/usr/bin/python3',str(STATE/'harden.py'),'--rollback'])
    try:
        save(RULES,'''table inet aiscale_guard {
 chain input {
  type filter hook input priority -5; policy drop;
  iifname "lo" accept
  tcp dport { 21, 111, 5555 } counter drop
  udp dport 111 counter drop
  ct state established,related accept
  ct state invalid drop
  meta l4proto { icmp, ipv6-icmp } accept
  udp sport 67 udp dport 68 accept
  udp sport 547 udp dport 546 accept
  tcp dport 22 counter accept
  iifname "end1" ip saddr 192.168.1.64 udp dport 123 counter accept
  counter drop
 }
}
''',0o600)
        run(['nft','--check','--file',str(RULES)])
        save(UNIT,'''[Unit]
Description=AIScale host input firewall (IPv4 and IPv6)
DefaultDependencies=no
After=local-fs.target
Before=network-pre.target
Wants=network-pre.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/aiscale-security.nft
ExecStop=/usr/sbin/nft delete table inet aiscale_guard
[Install]
WantedBy=multi-user.target
''',0o644)
        hosts=Path('/etc/hosts')
        if not any(host in line.split('#',1)[0].split()[1:] for line in hosts.read_text().splitlines()):
            with hosts.open('a') as stream:stream.write('\n127.0.1.1 '+host+'\n')
        run(['systemctl','daemon-reload'])
        run(['systemctl','start','aiscale-firewall.service'])
        for service in SERVICES:run(['systemctl','mask','--now',service])
        run(['systemctl','enable','aiscale-firewall.service'])
        run(['systemctl','stop','aiscale-security-rollback.timer'])
        (STATE/'pending').unlink()
        save(STATE/'result','COMMITTED\n')
        print('COMMITTED: firewall enabled; existing SSH authentication/access unchanged; FTP/RPC masked; network ADB blocked.',flush=True)
    except BaseException:
        rollback()
        raise

if __name__=='__main__':
    action=sys.argv[1] if len(sys.argv)==2 else ''
    if os.geteuid()!=0:raise SystemExit('Use sudo python3 harden.py --apply')
    try:
        if action=='--apply':apply()
        elif action=='--rollback':rollback()
        elif action=='--services-only':services_only()
        else:raise SystemExit('Usage: --apply | --rollback | --services-only')
    except subprocess.CalledProcessError as error:
        raise SystemExit('Command failed: '+str(error.cmd)+'\n'+(error.stderr or '').strip())
    except RuntimeError as error:
        raise SystemExit(str(error))
