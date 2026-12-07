"""Argus SSH: a small, security-conscious SSH and SFTP desktop client."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import posixpath
import queue
import shlex
import stat
import sys
import threading
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import paramiko
import pyte
from PyQt6.QtCore import Qt, QThread, QTimer, QSettings, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QKeySequence, QTextCursor, QFontDatabase, QShortcut
from PyQt6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTabWidget,
    QTableWidget, QTableWidgetItem, QToolBar, QVBoxLayout, QWidget, QHeaderView, QTextEdit, QCheckBox, QComboBox, QSpinBox,
    QStackedWidget, QProgressBar)
from workspace_ui import WelcomePage, ResourceCard, safe_font_size, format_bytes
from workspace_ui import apply_appearance as workspace_appearance

DATA = Path.home() / 'Documents' / 'ssh_manager'
HOSTS = DATA / 'hosts.json'
KNOWN = DATA / 'known_hosts'


def load_app_icon():
    bundle_dir = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
    icon_path = bundle_dir / 'logo.png'
    icon = QIcon(str(icon_path))
    if icon.isNull():
        raise FileNotFoundError(f'Application icon not found or invalid: {icon_path}')
    return icon


# Paramiko logs transport tracebacks itself; report them through the UI instead.
_transport_log = logging.getLogger('paramiko.transport')
_transport_log.addHandler(logging.NullHandler())
_transport_log.propagate = False


def describe_error(error):
    detail = str(error) or type(error).__name__
    lower = detail.lower()
    if isinstance(error, paramiko.BadHostKeyException):
        return ('The server host key has changed. Connection refused for your safety. '
                'Verify the new key with your administrator.\n\nDetails: ' + detail)
    if isinstance(error, paramiko.AuthenticationException):
        return 'Authentication failed. Check your username, password or private key.\n\nDetails: ' + detail
    if 'banner' in lower or '10038' in lower or 'no existing session' in lower:
        return ('SSH connection was interrupted before the session was established. '
                'Check the network, VPN, server address and SSH port, then retry.\n\nDetails: ' + detail)
    if isinstance(error, (TimeoutError, OSError, paramiko.SSHException)):
        return 'SSH / network error. Check the connection and server settings.\n\nDetails: ' + detail
    return detail

@dataclass
class Host:
    name: str = ''
    host: str = ''
    port: int = 22
    username: str = ''
    use_key: bool = False
    key_path: str = ''


def load_hosts():
    if not HOSTS.exists():
        return []
    data = json.loads(HOSTS.read_text(encoding='utf-8'))
    if not isinstance(data, list):
        raise ValueError('Host file must contain a list')
    allowed = {f.name for f in fields(Host)}
    return [Host(**{k: v for k, v in item.items() if k in allowed}) for item in data]


def save_hosts(hosts):
    DATA.mkdir(parents=True, exist_ok=True)
    temp = HOSTS.with_suffix('.json.tmp')
    try:
        with open(temp, 'w', encoding='utf-8') as f:
            json.dump([asdict(h) for h in hosts], f, ensure_ascii=False, indent=2)
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, HOSTS)
    finally:
        if temp.exists():
            temp.unlink()


class HostDialog(QDialog):
    def __init__(self, parent, host=None):
        super().__init__(parent)
        self.setWindowTitle('Host settings')
        h = host or Host()
        form = QFormLayout(self)
        self.name = QLineEdit(h.name); self.address = QLineEdit(h.host)
        self.port = QLineEdit(str(h.port)); self.user = QLineEdit(h.username)
        self.key = QLineEdit(h.key_path if h.use_key else '')
        self.key.setPlaceholderText('Optional; leave blank for password / SSH agent')
        row = QHBoxLayout(); row.addWidget(self.key)
        browse = QPushButton('Browse…'); row.addWidget(browse)
        browse.clicked.connect(self.browse)
        for label, widget in [('Name', self.name), ('Address', self.address), ('Port', self.port), ('Username', self.user)]:
            form.addRow(label, widget)
        form.addRow('Private key', row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.validate); buttons.rejected.connect(self.reject); form.addRow(buttons)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose private key')
        if path: self.key.setText(path)

    def validate(self):
        try:
            port = int(self.port.text())
            if not 1 <= port <= 65535: raise ValueError()
            if not self.name.text().strip() or not self.address.text().strip() or not self.user.text().strip(): raise ValueError()
        except ValueError:
            QMessageBox.warning(self, 'Invalid host', 'Enter a name, address, username and a port from 1 to 65535.')
            return
        self.accept()

    def host(self):
        key = self.key.text().strip()
        return Host(self.name.text().strip(), self.address.text().strip(), int(self.port.text()), self.user.text().strip(), bool(key), key)


class AskPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, worker): self.worker = worker
    def missing_host_key(self, client, hostname, key):
        fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
        self.worker.answer = False
        self.worker.trust_event.clear()
        self.worker.trust_requested.emit(hostname, key.get_name(), 'SHA256:' + fingerprint)
        while not self.worker.trust_event.wait(.2):
            if self.worker.stopping: raise paramiko.SSHException('Connection cancelled')
        if not self.worker.answer: raise paramiko.SSHException('Host key was not accepted')
        DATA.mkdir(parents=True, exist_ok=True)
        client.get_host_keys().add(hostname, key.get_name(), key)
        client.save_host_keys(str(KNOWN))


class SessionWorker(QThread):
    trust_requested = pyqtSignal(str, str, str)
    connected = pyqtSignal()
    output = pyqtSignal(str)
    listing = pyqtSignal(str, list)
    tool_result = pyqtSignal(str, object)
    tool_error = pyqtSignal(str, str)
    notice = pyqtSignal(str)
    failure = pyqtSignal(str)
    auth_failed = pyqtSignal()
    progress = pyqtSignal(str, object, object)
    closed = pyqtSignal()

    def __init__(self, host, secret):
        super().__init__()
        self.host, self.secret = host, secret
        self.actions = queue.Queue()
        self.stopping = False
        self.trust_event = threading.Event()
        self.answer = False
        self.has_failed = False

    def stop(self):
        self.stopping = True
        self.trust_event.set()

    def run(self):
        client = paramiko.SSHClient(); sftp = None; shell = None
        try:
            client.load_system_host_keys()
            DATA.mkdir(parents=True, exist_ok=True)
            if KNOWN.exists(): client.load_host_keys(str(KNOWN))
            else: KNOWN.touch(mode=0o600)
            client.set_missing_host_key_policy(AskPolicy(self))
            args = dict(hostname=self.host.host, port=self.host.port, username=self.host.username,
                        timeout=10, banner_timeout=15, auth_timeout=20, allow_agent=True, look_for_keys=True)
            if self.host.use_key and self.host.key_path:
                args['key_filename'] = os.path.expanduser(self.host.key_path)
                args['allow_agent'] = False; args['look_for_keys'] = False
                if self.secret: args['passphrase'] = self.secret
            elif self.secret:
                args['password'] = self.secret
                args['allow_agent'] = False; args['look_for_keys'] = False
            client.connect(**args)
            client.get_transport().set_keepalive(30)
            self.secret = ''
            if self.stopping: return
            shell = client.invoke_shell(term='xterm', width=100, height=30)
            shell.settimeout(1)
            self.connected.emit()
            try:
                sftp = client.open_sftp()
                sftp.get_channel().settimeout(30)
                self.actions.put(('list', '.'))
            except Exception as e: self.notice.emit('SFTP unavailable: ' + str(e))
            import codecs
            decoder = codecs.getincrementaldecoder('utf-8')('replace')
            while not self.stopping:
                if shell.recv_ready():
                    data = shell.recv(65536)
                    if not data: break
                    self.output.emit(decoder.decode(data))
                if shell.closed or shell.exit_status_ready(): break
                try: action = self.actions.get(timeout=.03)
                except queue.Empty: continue
                kind, *args = action
                try:
                    if kind == 'send': shell.sendall(args[0].encode('utf-8'))
                    elif kind == 'tool':
                        try:
                            self.tool_result.emit(args[0], remote_tool(client, args[0], args[1]))
                        except Exception as e:
                            self.tool_error.emit(args[0], str(e))
                    elif sftp is None: raise RuntimeError('SFTP is unavailable')
                    elif kind == 'list':
                        path = sftp.normalize(args[0]); entries = sftp.listdir_attr(path)
                        self.listing.emit(path, [(a.filename, stat.S_ISDIR(a.st_mode or 0), a.st_size or 0) for a in entries])
                    elif kind == 'mkdir': sftp.mkdir(args[0]); self.actions.put(('list', args[1]))
                    elif kind == 'delete':
                        (sftp.rmdir if args[1] else sftp.remove)(args[0]); self.actions.put(('list', args[2]))
                    elif kind in ('upload', 'download'):
                        last_progress = 0.0
                        def progress(done, total):
                            nonlocal last_progress
                            if self.stopping:
                                raise InterruptedError('Transfer cancelled while closing the session')
                            now = time.monotonic()
                            if done == total or now - last_progress >= .1:
                                self.progress.emit(kind, done, total)
                                last_progress = now
                        try:
                            if kind == 'upload':
                                sftp.put(args[0], args[1], callback=progress)
                                self.actions.put(('list', args[2]))
                            else:
                                sftp.get(args[0], args[1], callback=progress)
                            self.notice.emit(kind.capitalize() + ' complete')
                        finally:
                            self.progress.emit(kind, -1, 0)
                except Exception as e: self.failure.emit(describe_error(e))
        except paramiko.AuthenticationException:
            if not self.stopping:
                self.has_failed = True
                self.auth_failed.emit()
        except Exception as e:
            if not self.stopping:
                self.has_failed = True
                self.failure.emit(describe_error(e))
        finally:
            self.secret = ''
            if sftp:
                try: sftp.close()
                except Exception: pass
            if shell:
                try: shell.close()
                except Exception: pass
            client.close(); self.closed.emit()


class Terminal(QPlainTextEdit):
    send = pyqtSignal(str)
    def __init__(self):
        super().__init__()
        self.screen = pyte.Screen(100, 30); self.stream = pyte.Stream(self.screen)
        self.setReadOnly(True); self.setUndoRedoEnabled(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)); self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText('Connecting…')
        self.setToolTip('Click here to type. Arrow keys control the remote cursor; Ctrl+Shift+C copies and Ctrl+Shift+V pastes.')

    def feed(self, text):
        self.stream.feed(text)
        self.setPlainText('\n'.join(self.screen.display))
        cursor = self.textCursor()
        block = self.document().findBlockByNumber(self.screen.cursor.y)
        cursor.setPosition(block.position())
        # Qt uses UTF-16 positions, while pyte columns include wide-character cells.
        line = ''.join(self.screen.buffer[self.screen.cursor.y][x].data
                       for x in range(self.screen.cursor.x))
        cursor.setPosition(block.position() + len(line.encode('utf-16-le')) // 2)
        self.setTextCursor(cursor)
        # Read-only text widgets have no insertion caret, so paint the remote cursor.
        cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(QColor('#e5e7eb'))
        selection.format.setForeground(QColor('#111827'))
        self.setExtraSelections([selection]); self.ensureCursorVisible()

    def keyPressEvent(self, event):
        key = event.key(); mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier and mods & Qt.KeyboardModifier.ShiftModifier:
            if key == Qt.Key.Key_C: self.copy(); return
            if key == Qt.Key.Key_V: self.paste(); return
        if event.matches(QKeySequence.StandardKey.Copy) and self.textCursor().hasSelection():
            self.copy(); return
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste(); return
        if mods & Qt.KeyboardModifier.ControlModifier:
            if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
                self.send.emit(chr(key - Qt.Key.Key_A + 1)); return
        mapping = {Qt.Key.Key_Return:'\r', Qt.Key.Key_Enter:'\r', Qt.Key.Key_Backspace:'\x7f',
                   Qt.Key.Key_Tab:'\t', Qt.Key.Key_Escape:'\x1b', Qt.Key.Key_Up:'\x1b[A',
                   Qt.Key.Key_Down:'\x1b[B', Qt.Key.Key_Right:'\x1b[C', Qt.Key.Key_Left:'\x1b[D',
                   Qt.Key.Key_Delete:'\x1b[3~', Qt.Key.Key_Home:'\x1b[H', Qt.Key.Key_End:'\x1b[F',
                   Qt.Key.Key_PageUp:'\x1b[5~', Qt.Key.Key_PageDown:'\x1b[6~'}
        text = mapping.get(key, event.text())
        if text: self.send.emit(text)

    def paste(self):
        text = QApplication.clipboard().text()
        if any(ord(c) < 32 or ord(c) == 127 for c in text):
            if QMessageBox.question(self, 'Paste into remote shell',
                    'This clipboard text contains multiple lines or control characters.\n'
                    'Pasting may execute commands immediately. Continue?',
                    defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        self.send.emit(text)

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu()
        menu.addSeparator(); menu.addAction('Paste to remote shell', self.paste)
        menu.exec(event.globalPos())
        menu.deleteLater()


def remote_tool(client, action, args):
    """Run a bounded helper on a separate SSH channel without using the interactive shell."""
    import time
    source = (Path(__file__).resolve().parent / 'remote_helper.py').read_bytes()
    encoded = base64.b64encode(source).decode('ascii')
    request = json.dumps({'action': action, 'args': args}, ensure_ascii=True)
    code = "import base64;exec(compile(base64.b64decode('%s'),'<argus-helper>','exec'))" % encoded
    command = 'python3 -c ' + shlex.quote(code) + ' ' + shlex.quote(request)
    transport = client.get_transport()
    if not transport or not transport.is_active(): raise RuntimeError('SSH connection is closed.')
    channel = transport.open_session(timeout=10)
    try:
        channel.exec_command(command)
        out = bytearray(); err = bytearray(); deadline = time.monotonic() + 15
        while True:
            if channel.recv_ready(): out.extend(channel.recv(65536))
            if channel.recv_stderr_ready(): err.extend(channel.recv_stderr(65536))
            if len(out) + len(err) > 4 * 1024 * 1024: raise RuntimeError('Remote tool output exceeded 4 MiB.')
            if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready(): break
            if time.monotonic() >= deadline: raise TimeoutError('Remote tool timed out.')
            time.sleep(.02)
        status = channel.recv_exit_status()
        try: response = json.loads(out.decode('utf-8'))
        except (ValueError, UnicodeError):
            raise RuntimeError('Remote helper failed (requires Linux and python3): ' + err.decode('utf-8', 'replace')[:1000])
        if status or not response.get('ok'): raise RuntimeError(response.get('error', 'Remote helper failed.'))
        return response['result']
    finally: channel.close()


class ProcessDialog(QDialog):
    def __init__(self, session):
        super().__init__(session); self.session = session
        self.setWindowTitle('Remote Python processes'); self.resize(900, 500)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Linux Python processes visible to this account. Signals may require permission.'))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['PID', 'CPU %', 'RAM %', 'State', 'Command'])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers); layout.addWidget(self.table)
        row = QHBoxLayout(); layout.addLayout(row)
        for text, action in [('Refresh', None), ('Pause', 'pause'), ('Resume', 'resume'), ('Stop (TERM)', 'stop'), ('Force kill', 'force')]:
            button = QPushButton(text); row.addWidget(button)
            if action is None: button.clicked.connect(lambda: self.session.request_tool('processes'))
            else: button.clicked.connect(lambda checked=False, a=action: self.signal_process(a))

    def populate(self, rows):
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for col, value in enumerate(row[:5]):
                item = QTableWidgetItem(str(value))
                if col == 0: item.setData(Qt.ItemDataRole.UserRole, str(row[5]))
                self.table.setItem(index, col, item)

    def signal_process(self, action):
        item = self.table.item(self.table.currentRow(), 0)
        if not item: return
        if QMessageBox.question(self, 'Confirm signal', f'{action} Python PID {item.text()}?', defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        self.session.request_tool('signal', {'pid': int(item.text()), 'start': item.data(Qt.ItemDataRole.UserRole), 'signal': action})


class Session(QWidget):
    def __init__(self, host, secret, parent=None):
        super().__init__(parent)
        self.path = '.'; self.worker = SessionWorker(host, secret); self.closing = False; self.is_connected = False
        self.file_states = {}; self.status_pending = False; self.file_names = []
        layout = QVBoxLayout(self); layout.setContentsMargins(18, 14, 18, 14); layout.setSpacing(12)
        self.status = QLabel('Connecting…'); self.status.setTextFormat(Qt.TextFormat.PlainText); self.status.setObjectName('connectionStatus'); layout.addWidget(self.status)
        split = QSplitter(); layout.addWidget(split, 1)
        self.terminal = Terminal(); self.terminal.setObjectName('terminal')
        terminal_panel = QWidget(); terminal_layout = QVBoxLayout(terminal_panel); terminal_layout.setContentsMargins(0, 0, 0, 0)
        terminal_heading = QLabel('SSH TERMINAL  /  ' + host.name); terminal_heading.setTextFormat(Qt.TextFormat.PlainText)
        terminal_heading.setObjectName('sectionTitle'); terminal_layout.addWidget(terminal_heading)
        terminal_layout.addWidget(self.terminal, 1); split.addWidget(terminal_panel)
        panel = QWidget(); side = QVBoxLayout(panel); side.setContentsMargins(0, 0, 0, 0); side.setSpacing(6); split.addWidget(panel); split.setSizes([620, 480])
        split.setStretchFactor(0, 3); split.setStretchFactor(1, 2)
        heading = QLabel('REMOTE FILES'); heading.setObjectName('sectionTitle'); side.addWidget(heading)
        self.path_label = QLineEdit(); self.path_label.setPlaceholderText('Waiting for SFTP…')
        self.path_label.setToolTip('Enter an absolute path or a path relative to the server home, then press Enter')
        self.path_label.returnPressed.connect(lambda: self.navigate(self.path_label.text()))
        side.addWidget(self.path_label)
        self.file_search = QLineEdit(); self.file_search.setPlaceholderText('Filter files…')
        self.file_search.textChanged.connect(self.filter_files); side.addWidget(self.file_search)
        bar = QHBoxLayout(); side.addLayout(bar)
        for label, callback in [('Up', self.up), ('Refresh', self.refresh), ('New folder', self.mkdir)]:
            b = QPushButton(label); b.clicked.connect(callback); bar.addWidget(b)
        self.files = QTableWidget(0, 3); self.files.setHorizontalHeaderLabels(['Name', 'Size', 'Python'])
        self.files.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.setAlternatingRowColors(True); self.files.verticalHeader().setVisible(False)
        self.files.verticalHeader().setDefaultSectionSize(42); self.files.setShowGrid(False)
        self.files.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.files.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.files.cellDoubleClicked.connect(self.open_entry); side.addWidget(self.files, 1)
        bar2 = QHBoxLayout(); side.addLayout(bar2)
        for label, callback in [('Upload', self.upload), ('Download', self.download), ('Delete', self.delete)]:
            b = QPushButton(label); b.clicked.connect(callback); bar2.addWidget(b)
        processes = QPushButton('Processes'); processes.clicked.connect(self.processes); bar2.addWidget(processes)
        self.resource_label = ResourceCard(); side.addWidget(self.resource_label)
        self.transfer_progress = QProgressBar(); self.transfer_progress.hide(); side.addWidget(self.transfer_progress)
        self.resource_pending = False
        self.process_dialog = None
        self.terminal.send.connect(self.send_input)
        self.worker.progress.connect(self.show_progress)
        panel.setEnabled(False); self.file_panel = panel
        self.splitter = split
        split.setCollapsible(0, False); split.setCollapsible(1, False)
        self.worker.trust_requested.connect(self.ask_trust)
        self.worker.connected.connect(lambda: self.on_connected(host))
        self.worker.output.connect(self.terminal.feed); self.worker.listing.connect(self.show_files)
        self.worker.tool_result.connect(self.tool_result); self.worker.tool_error.connect(self.tool_error)
        self.worker.notice.connect(self.status.setText); self.worker.failure.connect(self.error)
        self.worker.closed.connect(self.on_closed)
        self.file_timer = QTimer(self); self.file_timer.setInterval(8000); self.file_timer.timeout.connect(self.refresh_file_status)
        self.resource_timer = QTimer(self); self.resource_timer.setInterval(5000); self.resource_timer.timeout.connect(self.refresh_resources)
        QTimer.singleShot(0, self.worker.start)

    def navigate(self, path):
        if self.is_connected and not self.closing and path.strip():
            self.worker.actions.put(('list', path.strip()))

    def filter_files(self, text):
        for row in range(self.files.rowCount()):
            item = self.files.item(row, 0)
            if item:
                self.files.setRowHidden(row, text.casefold() not in item.text().casefold())

    def show_progress(self, kind, done, total):
        if done < 0:
            self.transfer_progress.hide(); return
        self.transfer_progress.show()
        self.transfer_progress.setRange(0, 1000 if total else 0)
        if total: self.transfer_progress.setValue(int(done * 1000 / total))
        self.transfer_progress.setFormat(f'{kind.title()} · {format_bytes(done)} / {format_bytes(total)}')

    def request_tool(self, action, args=None):
        if not self.is_connected or self.closing or not self.worker.isRunning():
            QMessageBox.warning(self, 'Remote tools', 'The SSH session is not connected.'); return
        self.worker.actions.put(('tool', action, args or {}))

    def run_file(self, name):
        path = posixpath.join(self.path, name)
        processes = self.file_states.get(name)
        if processes is None: return
        if processes:
            if QMessageBox.question(self, 'Stop Python', f'Send SIGTERM to {len(processes)} visible instance(s) of {path}?', defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.request_tool('file_stop', {'directory': self.path, 'name': name, 'processes': processes})
        elif QMessageBox.question(self, 'Run Python', f'Run {path} in the background?\nOutput will be appended to {path}.log.', defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.request_tool('run', {'directory': self.path, 'name': name})

    def refresh_file_status(self):
        if not self.is_connected or self.closing or self.status_pending or not self.file_names: return
        self.status_pending = True
        self.request_tool('file_status', {'directory': self.path, 'names': self.file_names[:]})

    def update_file_buttons(self):
        for row in range(self.files.rowCount()):
            item = self.files.item(row, 0)
            if not item: continue
            name, isdir = item.data(Qt.ItemDataRole.UserRole)
            if isdir or not name.endswith('.py'): continue
            states = self.file_states.get(name)
            button = QPushButton('Checking…' if states is None else ('■ Stop' if states else '▶ Run'))
            button.setEnabled(states is not None and self.is_connected)
            button.setProperty('role', 'danger' if states else 'accent')
            button.setToolTip('Based on visible directly executed Python processes; refreshes every 8 seconds.')
            button.clicked.connect(lambda checked=False, n=name: self.run_file(n))
            self.files.setCellWidget(row, 2, button)

    def processes(self):
        if self.process_dialog is None:
            self.process_dialog = ProcessDialog(self)
        self.process_dialog.show(); self.process_dialog.raise_(); self.request_tool('processes')

    def refresh_resources(self):
        if not self.is_connected or self.closing or not self.worker.isRunning() or self.resource_pending: return
        self.resource_pending = True
        self.request_tool('stats')

    def tool_result(self, action, result):
        if self.closing: return
        if action == 'file_status':
            self.status_pending = False
            if result['directory'] == self.path:
                self.file_states = result['files']; self.update_file_buttons()
            else: self.refresh_file_status()
        elif action == 'file_stop':
            QMessageBox.information(self, 'Stop Python', str(result)); self.refresh_file_status()
        elif action == 'run':
            QMessageBox.information(self, 'Started', f"Process launched with PID {result['pid']}.\nLog: {result['log']}\nLaunch does not guarantee the script continues running.")
            self.refresh()
        elif action == 'processes' and self.process_dialog is not None: self.process_dialog.populate(result)
        elif action == 'signal':
            QMessageBox.information(self, 'Process', str(result)); self.request_tool('processes')
        elif action == 'stats':
            self.resource_pending = False
            self.resource_label.update_stats(result)

    def tool_error(self, action, message):
        if action == 'stats':
            self.resource_pending = False
            self.resource_label.setText('◉  HOST RESOURCES\nUnavailable: ' + message)
            return
        if action == 'file_status':
            self.status_pending = False; self.file_states = {}; self.update_file_buttons()
            self.status.setText('Python status unavailable: ' + message); return
        if not self.closing: QMessageBox.warning(self, 'Remote tool: ' + action, message)

    def on_connected(self, host):
        self.is_connected = True
        self.file_panel.setEnabled(True)
        self.file_timer.start(); self.resource_timer.start(); self.refresh_resources()
        self.status.setText('Connected: ' + host.username + '@' + host.host)
        self.terminal.setFocus()

    def on_closed(self):
        self.is_connected = False
        self.file_panel.setEnabled(False); self.transfer_progress.hide()
        self.file_timer.stop(); self.resource_timer.stop(); self.resource_pending = False
        self.resource_label.setText('◉  HOST RESOURCES\nDisconnected')
        self.file_states = {}; self.update_file_buttons()
        self.status.setText('Connection failed — see error details above' if self.worker.has_failed else 'Disconnected')

    def send_input(self, text):
        if self.is_connected and not self.closing and self.worker.isRunning():
            self.worker.actions.put(('send', text))

    def ask_trust(self, host, algorithm, fingerprint):
        if self.closing:
            self.worker.answer = False; self.worker.trust_event.set(); return
        answer = QMessageBox.question(self, 'Verify server identity',
            f'Unknown server: {host}\nKey: {algorithm}\nFingerprint: {fingerprint}\n\n'
            'Verify this fingerprint with your server administrator using another channel. Trust this key?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        self.worker.answer = answer == QMessageBox.StandardButton.Yes and not self.closing
        self.worker.trust_event.set()

    def error(self, msg):
        self.status.setText('Error: ' + msg)
        if not self.closing: QMessageBox.warning(self, 'SSH / SFTP error', msg)
    def refresh(self): self.worker.actions.put(('list', self.path))
    def up(self): self.worker.actions.put(('list', posixpath.dirname(self.path) or '/'))
    def show_files(self, path, entries):
        self.path = path; self.path_label.setText(path)
        self.file_states = {}; self.file_names = [n for n, d, size in entries if not d and n.endswith('.py')]
        entries.sort(key=lambda x: (not x[1], x[0].lower()))
        self.files.clearContents(); self.files.setRowCount(len(entries))
        for row, (name, isdir, size) in enumerate(entries):
            item = QTableWidgetItem(('📁 ' if isdir else '') + name)
            item.setData(Qt.ItemDataRole.UserRole, (name, isdir)); self.files.setItem(row, 0, item)
            self.files.setItem(row, 1, QTableWidgetItem('—' if isdir else format_bytes(size)))
        self.filter_files(self.file_search.text())
        self.update_file_buttons(); self.refresh_file_status()
    def selected(self):
        row = self.files.currentRow()
        item = self.files.item(row, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item and not self.files.isRowHidden(row) else None
    def open_entry(self, row, column):
        name, isdir = self.files.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if isdir: self.worker.actions.put(('list', posixpath.join(self.path, name)))
    def mkdir(self):
        name, ok = QInputDialog.getText(self, 'New folder', 'Folder name:')
        if ok and name and name not in ('.', '..') and '/' not in name:
            self.worker.actions.put(('mkdir', posixpath.join(self.path, name), self.path))
    def upload(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Upload file')
        if path:
            remote = posixpath.join(self.path, Path(path).name)
            if QMessageBox.question(self, 'Upload', f'Upload to {remote}? An existing file may be overwritten.', defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.worker.actions.put(('upload', path, remote, self.path))
    def download(self):
        entry = self.selected()
        if not entry or entry[1]: return
        path, _ = QFileDialog.getSaveFileName(self, 'Save file', entry[0])
        if path: self.worker.actions.put(('download', posixpath.join(self.path, entry[0]), path))
    def delete(self):
        entry = self.selected()
        if not entry: return
        if QMessageBox.question(self, 'Delete', f'Delete {entry[0]}? Directories must be empty.', defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.worker.actions.put(('delete', posixpath.join(self.path, entry[0]), entry[1], self.path))
    def shutdown(self):
        self.closing = True; self.worker.stop()


def credential_id(host):
    data = json.dumps([host.host.lower(), host.port, host.username, host.use_key, host.key_path], ensure_ascii=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def credential_get(host):
    import keyring
    return keyring.get_password('Argus SSH', credential_id(host))


def credential_set(host, secret):
    import keyring
    keyring.set_password('Argus SSH', credential_id(host), secret)


def credential_delete(host):
    import keyring
    if keyring.get_password('Argus SSH', credential_id(host)) is not None:
        keyring.delete_password('Argus SSH', credential_id(host))


class LoginDialog(QDialog):
    def __init__(self, parent, host, retry=False):
        super().__init__(parent); self.setWindowTitle('SSH authentication')
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(('Authentication failed. Enter the updated secret.\n' if retry else '') + host.username + '@' + host.host))
        layout.addWidget(QLabel('Private key passphrase (optional):' if host.use_key else 'Password (optional for SSH agent / default keys):'))
        self.secret = QLineEdit(); self.secret.setEchoMode(QLineEdit.EchoMode.Password); layout.addWidget(self.secret)
        self.remember = QCheckBox('Remember securely in the system credential store'); self.remember.setChecked(True); layout.addWidget(self.remember)
        layout.addWidget(QLabel('Saved only after successful connection. Blank is not saved.'))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent); self.setWindowTitle('Settings • Argus SSH'); self.resize(500, 360)
        layout = QVBoxLayout(self); tabs = QTabWidget(); layout.addWidget(tabs)
        appearance = QWidget(); form = QFormLayout(appearance)
        self.theme = QComboBox(); self.theme.addItems(['Midnight', 'Ocean', 'Light'])
        self.theme.setCurrentText(parent.settings.value('theme', 'Midnight'))
        self.font = QSpinBox(); self.font.setRange(8, 20); self.font.setValue(safe_font_size(parent.settings))
        form.addRow('Theme', self.theme); form.addRow('Terminal font size', self.font); tabs.addTab(appearance, 'Appearance')
        security = QWidget(); sec = QVBoxLayout(security)
        info = QLabel('Passwords and key passphrases use the system credential store, not hosts.json.\nRemove the saved credential for the selected host:'); info.setWordWrap(True); sec.addWidget(info)
        forget = QPushButton('Forget selected host credential'); forget.clicked.connect(parent.forget_credential); sec.addWidget(forget); sec.addStretch(); tabs.addTab(security, 'Security')
        about = QWidget(); ab = QVBoxLayout(about)
        title = QLabel('ARGUS SSH'); title.setObjectName('aboutTitle'); ab.addWidget(title)
        text = QLabel('A workspace for managing your remote servers. Connect securely over SSH, work in an interactive terminal, browse and transfer files with SFTP, monitor host resources, manage Python processes, and keep frequently used commands close at hand.')
        text.setWordWrap(True); ab.addWidget(text)
        creator = QLabel('Created by <b>wtfchampion</b><br><br>GitHub: <a href="https://github.com/wtfchampion">github.com/wtfchampion</a><br>Telegram channel: <a href="https://t.me/Champ_Studio">t.me/Champ_Studio</a>')
        creator.setTextFormat(Qt.TextFormat.RichText); creator.setOpenExternalLinks(True); creator.setWordWrap(True); ab.addWidget(creator); ab.addStretch(); tabs.addTab(about, 'About')
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)


def apply_appearance(app, theme):
    workspace_appearance(app, theme)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle('Argus SSH'); self.setWindowIcon(load_app_icon()); self.resize(1300, 800)
        self.settings = QSettings('ArgusSSH', 'ArgusSSH')
        self.sessions = []; self.hosts = []; self.load_failed = False
        try: self.hosts = load_hosts()
        except Exception as e:
            self.load_failed = True
            QTimer.singleShot(0, lambda message=str(e): QMessageBox.critical(self, 'Could not load hosts', message + '\nThe original file was not changed.'))
        split = QSplitter(); self.setCentralWidget(split)
        side = QWidget(); side.setObjectName('sidebar'); side.setMinimumWidth(240)
        side_layout = QVBoxLayout(side); side_layout.setContentsMargins(16, 18, 12, 16); side_layout.setSpacing(10)
        hosts_heading = QLabel('YOUR HOSTS'); hosts_heading.setObjectName('sectionTitle'); side_layout.addWidget(hosts_heading)
        self.host_search = QLineEdit(); self.host_search.setPlaceholderText('Search hosts…  Ctrl+K')
        self.host_search.textChanged.connect(self.filter_hosts); side_layout.addWidget(self.host_search)
        self.list = QListWidget(); side_layout.addWidget(self.list); self.list.itemDoubleClicked.connect(self.connect_host)
        self.list.currentRowChanged.connect(self.update_connect_action)
        row = QHBoxLayout(); side_layout.addLayout(row)
        for label, fn in [('+', self.add), ('Edit', self.edit), ('Delete', self.remove)]:
            b = QPushButton(label); b.clicked.connect(fn); row.addWidget(b)
        self.host_count = QLabel(); self.host_count.setObjectName('muted'); side_layout.addWidget(self.host_count)
        split.addWidget(side)
        self.tabs = QTabWidget(); self.tabs.setTabsClosable(True); self.tabs.tabCloseRequested.connect(self.close_tab)
        self.workspace = QStackedWidget()
        self.welcome = WelcomePage(self.add, self.connect_host)
        self.workspace.addWidget(self.welcome); self.workspace.addWidget(self.tabs)
        split.addWidget(self.workspace); split.setSizes([275, 1025])
        split.setCollapsible(0, False); split.setCollapsible(1, False)
        self.main_splitter = split
        toolbar = QToolBar('Connection'); toolbar.setMovable(False); self.addToolBar(toolbar)
        logo = QLabel(); logo.setPixmap(self.windowIcon().pixmap(24, 24)); toolbar.addWidget(logo)
        brand = QLabel('◈  ARGUS SSH'); brand.setObjectName('brand'); toolbar.addWidget(brand)
        self.connect_action = toolbar.addAction('Connect', self.connect_host); self.connect_action.setEnabled(False)
        toolbar.addAction('Settings', self.open_settings)
        self.search_shortcut = QShortcut(QKeySequence('Ctrl+K'), self)
        self.search_shortcut.activated.connect(self.host_search.setFocus)
        self.new_shortcut = QShortcut(QKeySequence('Ctrl+N'), self); self.new_shortcut.activated.connect(self.add)
        self.statusBar().showMessage('Ready  ·  Select a host to begin  |  Ctrl+K Search  |  Ctrl+N New host')
        geometry = self.settings.value('window_geometry')
        if geometry: self.restoreGeometry(geometry)
        self.reload()
    def update_connect_action(self, row):
        if hasattr(self, 'connect_action'):
            self.connect_action.setEnabled(0 <= row < len(self.hosts) and not self.list.isRowHidden(row))

    def open_settings(self):
        d = SettingsDialog(self)
        if d.exec():
            self.settings.setValue('theme', d.theme.currentText()); self.settings.setValue('font_size', d.font.value())
            apply_appearance(QApplication.instance(), d.theme.currentText())
            for s in self.sessions:
                font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont); font.setPointSize(d.font.value())
                s.terminal.setFont(font)

    def forget_credential(self):
        i = self.list.currentRow()
        if i < 0: QMessageBox.information(self, 'Credentials', 'Select a host first.'); return
        try:
            credential_delete(self.hosts[i]); QMessageBox.information(self, 'Credentials', 'Saved credential removed, if present.')
        except Exception as e: QMessageBox.warning(self, 'Credential store unavailable', str(e))

    def filter_hosts(self, text):
        for row, host in enumerate(self.hosts):
            match = text.casefold() in f'{host.name} {host.username} {host.host}'.casefold()
            self.list.setRowHidden(row, not match)
        self.update_connect_action(self.list.currentRow())

    def reload(self):
        selected = self.list.currentRow()
        self.list.clear()
        for h in self.hosts:
            self.list.addItem(f'{h.name}\n{h.username}@{h.host}:{h.port}')
        self.host_count.setText(f'{len(self.hosts)} saved host(s)  ·  Stored on this device')
        self.list.setCurrentRow(min(selected, len(self.hosts) - 1))
        self.filter_hosts(self.host_search.text())
    def persist(self):
        if self.load_failed:
            QMessageBox.warning(self, 'Save disabled', 'Fix the host file and restart before editing.'); return False
        try: save_hosts(self.hosts); self.reload(); return True
        except Exception as e: QMessageBox.critical(self, 'Save failed', str(e)); return False
    def add(self):
        if self.load_failed: return
        d = HostDialog(self)
        if d.exec():
            self.hosts.append(d.host())
            if not self.persist(): self.hosts.pop()
    def edit(self):
        i = self.list.currentRow()
        if i < 0 or self.list.isRowHidden(i) or self.load_failed: return
        d = HostDialog(self, self.hosts[i])
        if d.exec():
            old = self.hosts[i]; self.hosts[i] = d.host()
            if not self.persist(): self.hosts[i] = old
    def remove(self):
        i = self.list.currentRow()
        if i < 0 or self.list.isRowHidden(i) or self.load_failed: return
        if QMessageBox.question(self, 'Remove host', 'Remove this saved host?', defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            old = self.hosts.pop(i)
            if not self.persist(): self.hosts.insert(i, old)
    def connect_host(self):
        i = self.list.currentRow()
        if i < 0 or self.list.isRowHidden(i): return
        host = self.hosts[i]
        secret = None
        try: secret = credential_get(host)
        except Exception: pass  # A missing/unavailable keyring is explained if saving is requested.
        if secret is None:
            self.prompt_login(host); return
        self.start_session(host, secret, None)

    def prompt_login(self, host, retry=False):
        d = LoginDialog(self, host, retry)
        if d.exec(): self.start_session(host, d.secret.text(), d.remember.isChecked())

    def start_session(self, host, secret, remember):
        s = Session(host, secret, self); self.sessions.append(s)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont); font.setPointSize(safe_font_size(self.settings))
        s.terminal.setFont(font)
        self.workspace.setCurrentWidget(self.tabs)
        self.tabs.setCurrentIndex(self.tabs.addTab(s, host.name))
        pending = [secret if remember else '']
        def connected():
            value = pending.pop() if pending else ''
            if remember is False:
                try: credential_delete(host)
                except Exception as e: QMessageBox.warning(self, 'Credential store unavailable', 'Could not remove the previous saved credential.\n\n' + str(e))
            if value:
                try: credential_set(host, value)
                except Exception as e: QMessageBox.warning(self, 'Could not save credential', 'Connected, but the system credential store is unavailable. The password was not saved.\n\n' + str(e))
        def failed():
            pending.clear()
            if s.closing: return
            # Leave the previous stored secret until a new one is successfully verified.
            QTimer.singleShot(0, lambda: self.retry_auth(s, host))
        s.worker.connected.connect(connected); s.worker.auth_failed.connect(failed)
        s.worker.finished.connect(lambda: self.cleanup(s))

    def retry_auth(self, session, host):
        if session.closing: return
        index = self.tabs.indexOf(session)
        if index >= 0: self.close_tab(index)
        self.prompt_login(host, retry=True)
    def cleanup(self, session):
        if session.closing and session in self.sessions:
            self.sessions.remove(session); session.deleteLater()
    def close_tab(self, index):
        if index < 0: return
        s = self.tabs.widget(index); self.tabs.removeTab(index); s.shutdown()
        if self.tabs.count() == 0: self.workspace.setCurrentWidget(self.welcome)
        if not s.worker.isRunning(): self.cleanup(s)
    def closeEvent(self, event):
        for s in self.sessions: s.shutdown()
        if any(s.worker.isRunning() for s in self.sessions):
            event.ignore(); self.setEnabled(False); self.statusBar().showMessage('Closing connections…')
            QTimer.singleShot(200, self.close); return
        self.settings.setValue('window_geometry', self.saveGeometry())
        event.accept()


def main():
    app = QApplication(sys.argv); app.setStyle('Fusion')
    app.setWindowIcon(load_app_icon())
    settings = QSettings('ArgusSSH', 'ArgusSSH')
    apply_appearance(app, settings.value('theme', 'Midnight'))
    window = MainWindow(); window.show(); return app.exec()

if __name__ == '__main__': sys.exit(main())