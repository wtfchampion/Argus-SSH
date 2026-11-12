"""Remote Linux helper. Sent over SSH as source; no server installation required."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time


def identity(pid):
    with open('/proc/%d/stat' % pid, encoding='utf-8') as f:
        text = f.read()
    return text[text.rfind(')') + 2:].split()[19]


def process_list():
    rows = []
    with open('/proc/uptime', encoding='ascii') as f:
        uptime = float(f.read().split()[0])
    with open('/proc/meminfo', encoding='ascii') as f:
        total_kb = int(f.readline().split()[1])
    ticks = os.sysconf('SC_CLK_TCK')
    page_size = os.sysconf('SC_PAGE_SIZE')
    for entry in os.listdir('/proc'):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            executable = os.path.basename(os.readlink('/proc/%d/exe' % pid)).lower()
            if not executable.startswith('python'):
                continue
            with open('/proc/%d/stat' % pid, encoding='utf-8') as f:
                raw = f.read()
            fields = raw[raw.rfind(')') + 2:].split()
            start = fields[19]
            age = uptime - int(start) / ticks
            cpu = 100 * (int(fields[11]) + int(fields[12])) / ticks / age if age > 0 else 0
            ram = 100 * int(fields[21]) * page_size / (total_kb * 1024)
            with open('/proc/%d/cmdline' % pid, 'rb') as f:
                command = f.read(32768).replace(b'\x00', b' ').decode('utf-8', 'replace').strip()
            rows.append([pid, '%.1f' % cpu, '%.1f' % ram, fields[0], command, start])
        except (OSError, IndexError, ValueError):
            continue
    return rows


def script_path(pid):
    """Return a directly executed script path, never -m or -c invocations."""
    exe = os.path.basename(os.readlink('/proc/%d/exe' % pid)).lower()
    if not exe.startswith('python'): return None
    with open('/proc/%d/cmdline' % pid, 'rb') as f:
        argv = [os.fsdecode(x) for x in f.read(65536).split(b'\0') if x]
    i = 1
    while i < len(argv) and argv[i].startswith('-'):
        option = argv[i]
        if option == '--': i += 1; break
        if option.startswith(('-m', '-c', '-W', '-X')): return None
        i += 1
    if i >= len(argv): return None
    cwd = os.readlink('/proc/%d/cwd' % pid)
    return os.path.realpath(os.path.join(cwd, argv[i]))


def file_status(directory, names):
    paths = {os.path.realpath(os.path.join(directory, n)): n for n in names if n.endswith('.py') and '/' not in n}
    found = {n: [] for n in names}
    for entry in os.listdir('/proc'):
        if not entry.isdigit(): continue
        pid = int(entry)
        try:
            path = script_path(pid)
            if path in paths: found[paths[path]].append([pid, identity(pid)])
        except (OSError, IndexError, ValueError): continue
    return {'directory': directory, 'files': found}


def cpu_times():
    with open('/proc/stat', encoding='ascii') as f:
        values = list(map(int, f.readline().split()[1:]))
    # guest time is already included in user/nice; do not count it twice.
    total = sum(values[:8])
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return total, idle


def run(action, args):
    if action == 'file_status':
        return file_status(args['directory'], args['names'])
    if action == 'file_stop':
        target = os.path.realpath(os.path.join(args['directory'], args['name']))
        results = []
        for pid, start in args['processes']:
            try:
                pid = int(pid)
                if pid <= 1 or identity(pid) != str(start) or script_path(pid) != target:
                    raise RuntimeError('PID changed or script no longer matches')
                os.kill(pid, signal.SIGTERM); results.append('%s: SIGTERM sent' % pid)
            except (OSError, RuntimeError, ValueError) as exc: results.append('%s: %s' % (pid, exc))
        return '\n'.join(results)
    if action == 'processes':
        return process_list()
    if action == 'signal':
        pid = int(args['pid'])
        if pid <= 1 or str(identity(pid)) != str(args['start']):
            raise RuntimeError('Process no longer exists or PID was reused; refresh the list.')
        if not os.path.basename(os.readlink('/proc/%d/exe' % pid)).lower().startswith('python'):
            raise RuntimeError('This PID is no longer a Python process; refresh the list.')
        sig = {'pause': signal.SIGSTOP, 'resume': signal.SIGCONT,
               'stop': signal.SIGTERM, 'force': signal.SIGKILL}[args['signal']]
        os.kill(pid, sig)
        return 'Signal sent to PID %d. Refresh to check its state.' % pid
    if action == 'run':
        directory, name = args['directory'], args['name']
        if not name.endswith('.py') or name in ('.', '..') or '/' in name or '\x00' in name:
            raise ValueError('Choose a Python file from the remote file list.')
        if not os.path.isfile(os.path.join(directory, name)):
            raise ValueError('The selected file no longer exists.')
        interpreter = shutil.which('python3')
        if not interpreter:
            raise RuntimeError('python3 was not found on the server.')
        logpath = os.path.join(directory, name + '.log')
        # No shell interpolation: hostile file names are passed as literal arguments.
        with open(logpath, 'ab') as log:
            proc = subprocess.Popen([interpreter, '-u', './' + name], cwd=directory,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True)
        return {'pid': proc.pid, 'log': logpath}
    if action == 'stats':
        before = cpu_times(); time.sleep(.2); after = cpu_times()
        delta = after[0] - before[0]
        cpu = 100 * (1 - (after[1] - before[1]) / delta) if delta > 0 else 0
        mem = {}
        with open('/proc/meminfo', encoding='ascii') as f:
            for line in f:
                key, _, value = line.partition(':')
                if key in ('MemTotal', 'MemAvailable'):
                    mem[key] = int(value.split()[0])
        total = mem['MemTotal']; ram = 100 * (total - mem['MemAvailable']) / total
        disk = shutil.disk_usage('/')
        return {'cpu': round(cpu, 1), 'ram': round(ram, 1), 'disk': round(100 * disk.used / disk.total, 1)}
    raise ValueError('Unknown action')


if __name__ == '__main__':
    try:
        request = json.loads(sys.argv[1])
        print(json.dumps({'ok': True, 'result': run(request['action'], request.get('args', {}))}))
    except Exception as exc:
        print(json.dumps({'ok': False, 'error': str(exc) or type(exc).__name__}))
        sys.exit(1)