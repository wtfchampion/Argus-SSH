# Argus SSH — User Guide and Developer Handoff

Argus SSH is a Python and PyQt6 desktop application for SSH connections, terminal use, SFTP file transfers, and basic Linux server management. This document is intended to help the next developer run the application, understand its code and data flows, and extend it without breaking its security behavior.

Author: wtfchampion
GitHub: https://github.com/wtfchampion
Telegram channel: https://t.me/Champ_Studio

This guide describes the current source, not promised features. The application is not yet a full replacement for MobaXterm. The complete interface, real SSH/SFTP connections, and keyring behavior have not been verified in the review environment; test them with a test account and server before operational use.

## Contents

- [Current Status and Developer Handoff](#handoff)
- [Project Structure and Prerequisites](#files)
- [Installation and Running](#setup)
- [User Guide](#usage)
- [Data and Security](#security)
- [Architecture and Source Map](#architecture)
- [Queue and Signal Contracts](#queue)
- [Remote Helper Protocol](#helper)
- [Extending the Code](#development)
- [Testing and Acceptance Criteria](#testing)
- [Troubleshooting](#troubleshooting)
- [Limitations and Next Priorities](#roadmap)

<a id="handoff"></a>

## 1. Current Status and Developer Handoff

### Existing features

- Add, edit, delete, and search hosts; independent connections in tabs.
- Welcome page and return to it after closing the last tab.
- Midnight, Ocean, and Light themes; terminal font size and persisted window geometry.
- Hover feedback, click ripples, and hand cursors on buttons.
- Basic SSH terminal with pyte, control-key input, copy, and paste.
- SFTP: path navigation, file filtering, folder creation, upload, download, and deletion.
- Transfer progress and human-readable file sizes.
- Compact CPU, RAM, and `/` disk card; Python process list and Run/Stop for `.py` files.
- Host-key verification, credential storage in keyring, and confirmation for sensitive operations.

### Recent changes to preserve

- Snippets have been removed; the related button and class do not exist in the current version. If old About text refers to commonly used commands, do not treat it as evidence that this feature exists.
- The terminal and PTY are fixed at 100 columns and 30 rows. The automatic resizing path (`resize_pty`, `sync_size`, and `resize_timer`) was removed to eliminate a possible cause of repeated refreshes. Resizing the window or changing the font must not change the PTY dimensions.
- The added test file has been removed; the `tests` folder and `tests/test_regressions.py` are not part of the current delivery. Do not treat instructions for running them as available tests.
- Changes should be incremental. The terminal refresh fix still needs confirmation by the user on the target system. Removing resize does not prove that all causes of terminal redraw or flicker have been fixed.

### First task for the next developer

Run the application on the target system and verify a real connection, shell input, window resizing, SFTP transfers, and closing a session. Then investigate the shared-worker limitation and full terminal text replacement. Do not remove host-key verification, keyring, or destructive-operation confirmations to work around errors.

<a id="files"></a>

## 2. Project Structure and Prerequisites

```text
MAIN13.PY           Entry point, host model, main UI, SSH/SFTP, and session management
workspace_ui.py     Shared visual components, welcome page, resource card, and themes
remote_helper.py    Restricted tools for Linux servers
requirements.txt    Client dependency version ranges
Readme.md           User and developer guide
```

`workspace_ui.py` and `remote_helper.py` must be beside `MAIN13.PY` on the client. The helper is read from the client disk and sent over SSH when requested; it does not need to be permanently installed on the server. Old input files and ZIP packages are not authoritative for the current version's behavior.

### Client

Python 3.10 or later and a Qt-compatible desktop environment are required. Current dependencies:

| Package | Version range | Purpose |
|---|---|---|
| PyQt6 | `>=6.5,<7` | UI, signals, timers, and settings |
| paramiko | `>=3.4,<5` | SSH, shell channel, and SFTP |
| pyte | `>=0.8.2,<1` | Terminal output processing |
| keyring | `>=24,<27` | System credential store |

`requirements.txt` is not a lockfile and does not specify exact-version hashes. Windows, Linux, and macOS are common Python/Qt environments, but full support for all of them has not been tested in this version. Linux also requires Qt system libraries and a suitable graphics plugin.

### Server

- Terminal: an SSH service and permission to open a shell/PTY.
- Files: an enabled SFTP subsystem and appropriate account permissions.
- Resources, processes, and Run/Stop: Linux, access to `/proc`, and `python3` on the non-interactive session's `PATH`.

SSH/SFTP may work on a server even when the Linux tools do not. The helper runs with the same permissions as the SSH account and does not elevate privileges automatically.

<a id="setup"></a>

## 3. Installation and Running

Run the commands from the project directory:

```powershell
python -m venv .venv
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python MAIN13.PY
```

In Windows CMD, use `.venv\Scripts\activate.bat` to activate the environment.

Linux/macOS:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
python MAIN13.PY
```

If your system's command is `python3`, use it to create the environment as well. Install and run with the interpreter from the same environment. Run `deactivate` to exit. On case-sensitive filesystems, the filename `MAIN13.PY` must match exactly.

If pip reports a hash error, check the package source, configuration, cache, and error output; do not disable security controls without investigation.

<a id="usage"></a>

## 4. User Guide

### Hosts and connections

- Use `+`, **Add a host**, or `Ctrl+N` to create a host. Name, address, port (1–65535), and username are required; a private-key path is optional.
- Select a host and click **Connect**; double-clicking also starts a connection. `Ctrl+K` focuses search. Search filters by name, address, and username; a hidden selected host cannot be connected to, edited, or deleted.
- On the first connection, independently verify the server key fingerprint with the server administrator. Accept an unknown key only after verification; investigate any unexpected key change.
- Enter a password or key passphrase. **Remember** attempts to save it to keyring after a successful connection; empty input is not saved. For an agent or default keys, continue with an empty input and no key path.
- Each connection opens in its own tab. Closing the tab requests that the worker stop; network operations may take time to finish.

### Terminal

Click the terminal to focus it for input. `Ctrl+Shift+C` copies and `Ctrl+Shift+V` pastes. `Ctrl+C` copies selected text, or sends Ctrl+C to the server if no text is selected. Pasting multiline text or text containing control characters requires confirmation because it may execute a command immediately.

The terminal page is always 100×30; resizing the window only changes the display area. ANSI colors and real scrollback are not implemented, and compatibility with all full-screen applications or Unicode combinations is not guaranteed.

### Remote files

- Enter a path and press Enter. Relative paths are interpreted relative to the server's initial SFTP directory; expansion of `~` is not guaranteed.
- Double-click a folder to open it. **Up**, **Refresh**, and **New folder** are available for navigation and folder creation.
- The file filter only filters the current directory listing; it is not a server-wide search.
- **Upload** and **Download** transfer one file at a time. Uploading over an existing name requires confirmation. **Delete** removes only empty directories; recursive deletion is not available.
- A progress bar does not mean that transfers are parallel or that interrupted transfers can resume. An incomplete file may remain after a failure or cancellation.

### Resources and Python

The resource card requests statistics after connection and then approximately every 5 seconds. `.py` file status is checked approximately every 8 seconds. Slow networks and long transfers can delay results.

- **Run:** After confirmation, runs `python3 -u` non-interactively in the background and appends output to `<filename>.log`. This is not a service manager, and process persistence is not guaranteed.
- **Stop:** After confirmation, sends SIGTERM to visible instances of the same file; sending the signal does not guarantee termination.
- **Processes:** Displays Python processes with manual refresh. Pause, Resume, Stop, and Force kill require confirmation. You may not have permission to control other users' processes.

In **Settings**, you can choose a theme and font size from 8 to 20, delete credentials for the selected host, and open **About**. Window geometry is saved on exit.

<a id="security"></a>

## 5. Data and Security

### Data and settings locations

In the code, `DATA` is `Path.home() / 'Documents' / 'ssh_manager'`. This is not necessarily the operating system's redirected or localized Documents folder.

| Data | Location / contract |
|---|---|
| Host definitions | `~/Documents/ssh_manager/hosts.json`; unencrypted JSON array |
| Accepted server keys | `~/Documents/ssh_manager/known_hosts`; system keys are checked too |
| Theme, font, geometry | `QSettings('ArgusSSH', 'ArgusSSH')`; keys `theme`, `font_size`, and `window_geometry` |
| Password / key passphrase | Active keyring backend, service `Argus SSH` |

A possible `snippets.json` from an earlier version is not used by the current version. Inspect it separately if it may contain sensitive information.

Example host structure; this example contains no credentials:

```json
[
  {
    "name": "Development",
    "host": "192.0.2.10",
    "port": 22,
    "username": "developer",
    "use_key": false,
    "key_path": ""
  }
]
```

`save_hosts()` writes to `hosts.json.tmp`, attempts to set permissions to 0600, and replaces the file with `os.replace`. This does not replace permission checks or guarantee durability during a power failure. If loading hosts fails, list modifications are disabled to prevent overwriting a corrupt file. Not all JSON data is validated as thoroughly as form input; inspect manually edited or migrated data.

### Credential contract

`credential_id(host)` is the SHA-256 hash of the JSON string for this array:

```python
[host.host.lower(), host.port, host.username, host.use_key, host.key_path]
```

The display name is not part of the identifier. Changing this algorithm, including the serialization format, can break access to existing credentials. A hash is not encryption of the host details or protection for the password itself; actual security depends on the keyring backend and system account.

- Do not install a plaintext or insecure backend as a workaround. Windows typically requires Credential Manager, and Linux typically requires an active Secret Service.
- Credentials are saved only after a successful connection and only when the value is non-empty. If **Remember** is unchecked during manual login, the application attempts to delete the previous credential after a successful connection.
- A keyring read error at connection startup currently falls back silently to manual login; save/delete errors show a warning.
- On authentication failure, the application requests login again. A key-passphrase error is not necessarily an `AuthenticationException` in all Paramiko versions, and automatic retry is not guaranteed for every case.
- Before changing the address, port, username, key path/mode, or deleting a host, delete the previous credential from **Settings > Security**. Deleting/editing a host does not guarantee automatic cleanup of its old identifier.
- With a non-empty password, agent and automatic key discovery are disabled so that success using another method cannot cause an invalid password to be saved. With an explicit key, only that path is used. Empty input and no path allow the agent and default keys.

### Host keys and old data

`AskPolicy` displays the SHA-256 fingerprint of an unknown key to the user and saves it only after confirmation. `BadHostKeyException` rejects the connection. For a legitimate key rotation, verify it independently first, then update the relevant entry in the application's or system's `known_hosts`. `AutoAddPolicy` or ignoring a key change is not an acceptable workaround.

`load_hosts()` does not import unknown fields, including old passwords, into the model; this does not mean that passwords are removed from the file or old backups. After making a secure backup, clean them up and change passwords if exposure is possible. Do not log passwords, private keys, passphrases, or sensitive terminal content in error reports or logs.

<a id="architecture"></a>

## 6. Architecture and Source Map

### Suggested reading path

Read `main()`, then `MainWindow`, `connect_host()`/`start_session()`, `Session`, and `SessionWorker.run()`; then read `Terminal`, `remote_tool()`, and `remote_helper.run()`. For appearance, see `workspace_ui.py`. Symbol names are more stable than line numbers.

### `MAIN13.PY` map

| Symbol | Responsibility / development note |
|---|---|
| `DATA`, `HOSTS`, `KNOWN` | Data path contract |
| `describe_error()` | Converts Paramiko/network errors to user-facing messages; an error message does not always determine the exact cause |
| `Host` | Connection definition dataclass; contains no password |
| `load_hosts()`, `save_hosts()` | Read allowed fields and write using a temporary file |
| `HostDialog` | Form and validation for name, address, user, and port |
| `AskPolicy` | Host-key confirmation bridge between network thread and UI using `threading.Event` |
| `SessionWorker(QThread)` | Owns the client, shell, SFTP, and queue loop; location of blocking operations |
| `Terminal(QPlainTextEdit)` | pyte, page replacement, cursor, key mapping, and paste confirmation |
| `remote_tool()` | Loads the helper and runs it with restrictions on a separate SSH channel |
| `ProcessDialog` | Process table and signal requests using PID and start identity |
| `Session` | One session's UI, SFTP, timers, tool requests, and result handling |
| `credential_*()` | Credential identifier contract and keyring access |
| `LoginDialog`, `SettingsDialog` | Login, Remember, appearance, security, and About |
| `apply_appearance()` | Wrapper; implementation is in `workspace_ui.py` |
| `MainWindow` | Host list, welcome page/tabs, re-login, settings, and session lifetimes |
| `main()` | Creates QApplication, applies the theme, shows the window, and starts the event loop |

In `Session`, file paths are stored in `self.path`, Python status in `file_states`, and names to check in `file_names`. `navigate()` and file operations create requests; `show_files()` updates the table and path. `tool_result()` and `tool_error()` handle tool results and pending flags. A file-status result for an old directory must not be applied to a newly selected directory.

### `workspace_ui.py` map

| Symbol | Responsibility |
|---|---|
| `ButtonOverlay` | Animated hover/ripple painting; transparent to mouse events and does not change button geometry |
| `ButtonEffects` | Global button event filter; hand cursor, hover, and click/keyboard ripples |
| `safe_font_size()` | Reads font size with fallback 11 and clamps it to 8–20 |
| `format_bytes()` | Formats B through TiB using a base of 1024 |
| `WelcomePage` | Welcome page; receives add/connect callbacks from `MainWindow` |
| `ResourceCard` | Compact resource bars; `update_stats()` applies animation and `setText()` handles message/error states |
| `apply_appearance()` | Three-theme palette, stylesheet, and installation/update of `ButtonEffects` |

This module should not handle network connections or credential storage. Object names such as `terminal`, `sidebar`, `connectionStatus`, and `resourceCard`, as well as the button `role` property, must match the stylesheet.

### Session lifecycle and resource ownership

```text
MainWindow.connect_host
  ├─ credential_get / LoginDialog
  └─ start_session → Session + tab
       └─ QTimer.singleShot(0, worker.start)
            └─ SessionWorker.run
                 ├─ load known_hosts and connect SSH
                 ├─ AskPolicy ↔ Session.ask_trust in the UI thread
                 ├─ invoke_shell(xterm, 100×30) → connected
                 ├─ attempt SFTP and initial list
                 └─ receive shell + execute actions in order
                      └─ signals → UI
```

Worker startup is deferred to the event loop so signal connections can be completed first. After `connected`, `MainWindow` handles pending credential save/deletion and `Session` starts monitoring.

Failure to open SFTP does not necessarily mean the shell failed. Timers determine when a request is made, not when its result is guaranteed.

`stop()` sets the stop flag and releases the host-key confirmation event. In `finally`, the worker closes SFTP, shell, and client, then emits `closed`.

Closing a tab requests shutdown; final cleanup happens when the worker exits. On application exit, the window waits for all workers. Do not destroy an active `QThread` or stop it forcibly.

All `QWidget`s belong to the UI thread. The worker must return results only through signals; direct access to widgets from the worker is prohibited.

### Terminal: important note for investigating refreshes

Shell output is converted to text using an incremental UTF-8 decoder that replaces invalid bytes. `Terminal.feed()` sends text to `pyte.Stream` and replaces the entire current page with `setPlainText()`. It then displays the cursor using `ExtraSelection` and UTF-16 mapping, and calls `ensureCursorVisible()`.

Therefore, even without resize, frequent output can cause excessive redraws, selection movement, or scrolling. In future investigations, separate this path from resize; measure the number of `feed` calls and output volume without logging sensitive content. Any batching or incremental-rendering optimization must test the cursor, text selection, Unicode, and full-screen commands. Do not reintroduce automatic resize without design, debouncing, and testing on the target system.

<a id="queue"></a>

## 7. Queue and Signal Contracts

Each `Session` has a `SessionWorker.actions` of type `queue.Queue`. Messages are tuples and are processed in order:

| Message | Arguments after type | Behavior |
|---|---|---|
| `send` | `text` | Send UTF-8 to the shell |
| `list` | `path` | Normalize path and retrieve file attributes |
| `mkdir` | `path, refresh_path` | Create folder and enqueue `list` |
| `delete` | `path, is_directory, refresh_path` | Delete file/empty folder and list |
| `upload` | `local_path, remote_path, refresh_path` | `put` and refresh on success |
| `download` | `remote_path, local_path` | `get` |
| `tool` | `action, args_dict` | Run `remote_tool` and emit result/error |

Remote paths are POSIX paths; use `posixpath` to combine them, not the Windows client's `os.path`.

| Signal | Consumer / contract |
|---|---|
| `trust_requested(host, algorithm, fingerprint)` | Display confirmation in the UI and return response through an event |
| `connected()` | Shell is ready; credentials may be saved and session enabled |
| `output(text)` | Input to `Terminal.feed()` |
| `listing(path, entries)` | Each entry is `(name, is_directory, size)` |
| `progress(kind, done, total)` | Negative `done`: hide bar; zero `total`: indeterminate state |
| `tool_result(action, result)` / `tool_error(action, message)` | Result or error from Linux tool |
| `notice(message)` / `failure(message)` | User-friendly status and error |
| `auth_failed()` | Re-login path in `MainWindow` |
| `closed()` and Qt `finished` signal | Connection ended and worker/session lifetime cleanup |

The transfer callback emits progress about every 0.1 seconds or at completion and checks for cancellation when the session is closing. The SFTP channel has a 30-second timeout; immediate cancellation of every operation is not guaranteed.

Concurrency limitation: the tool channel is separate from the shell, but `remote_tool()`, SFTP, and shell reading all run in the same session worker. A slow transfer or tool delays terminal reading and the rest of the queue. `resource_pending` and `status_pending` only prevent duplicate requests of their respective kinds from accumulating; there is no separate transfer queue.

<a id="helper"></a>

## 8. Remote Helper Protocol

`remote_tool(client, action, args)` reads `remote_helper.py` relative to the client source location, base64-encodes it, and runs it with `python3 -c` over a new SSH channel. The command and JSON are protected with `shlex.quote`. Base64 is not security encryption; transport protection comes from SSH, and the helper source must be trusted.

Request:

```json
{"action": "stats", "args": {}}
```

Successful stdout response:

```json
{"ok": true, "result": {"cpu": 12.3, "ram": 45.6, "disk": 67.8}}
```

Error: `{"ok": false, "error": "..."}` with a non-zero exit code. Stdout must contain only the contract JSON; do not add debug messages to it.

The client sets a 10-second timeout when opening a channel session. The tool response collection loop has a 15-second deadline and a 4 MiB combined stdout/stderr limit. These values do not guarantee a maximum duration for the entire operation from start to finish. The channel is closed in `finally`; channel closure should not be treated as guaranteed cancellation on the server.

| Action | Input | Output / behavior |
|---|---|---|
| `stats` | None | Sampled CPU percentage at about 0.2-second intervals, RAM from MemAvailable, and `/` disk |
| `processes` | None | Array `[pid, cpu_text, ram_text, state, command, start]`; CPU is process lifetime average |
| `signal` | `pid, start, signal` | One of pause/resume/stop/force after checking PID identity and Python executable |
| `file_status` | `directory, names` | `{directory, files}`; mapping of names to `[pid, start]` arrays |
| `file_stop` | `directory, name, processes` | Re-checks PID, start time, and path; sends SIGTERM and reports each result as text |
| `run` | `directory, name` | `{pid, log}`; non-interactive execution and append output to log |

### Helper function map

- `identity(pid)`: start-time identity from `/proc/<pid>/stat` to reduce PID-reuse risk.
- `process_list()`: visible processes whose executable name starts with Python, with CPU, RAM, and command.
- `script_path(pid)`: canonical path of a script directly run from the command line and cwd; `-m`, `-c`, and some options/wrappers are not detected.
- `file_status(directory, names)`: matches canonical file paths to processes.
- `cpu_times()`: reads `/proc/stat` without double-counting guest time.
- `run(action, args)`: dispatch and per-operation validation.
- `__main__` block: reads JSON from the argument, builds the response envelope, and sets the exit status.

`Run` uses a `subprocess.Popen` argument array without a shell, `stdin=DEVNULL`, `start_new_session=True`, and append mode for the log. It does not provide interactive stdin, virtual-environment selection, or automatic restart. Do not concatenate user data into shell text in future development.

Process detection depends on `/proc`, permissions, and command-line shape; “Run” does not prove that every possible execution has been detected. Stop may target multiple visible instances of one file. A process stopped with SIGSTOP may need to be resumed before it can handle SIGTERM. Checking PID and start time reduces, but does not eliminate, race conditions.

<a id="development"></a>

## 9. Extending the Code

### Adding a setting

Add the control to `SettingsDialog`, persistence/application to `MainWindow.open_settings()`, and a safe default at the point of use. Account for old QSettings values, invalid types, and out-of-range values. Use `safe_font_size()` for font size.

### Adding an SFTP operation

1. Add the UI form/operation and required confirmation to `Session`.
2. Define the queue tuple and path contract.
3. Perform Paramiko operations in the worker, not the UI thread.
4. Return results and errors through signals; handle connection state, timeout, and refresh.
5. Test Unicode and spaces in names, insufficient permissions, network loss, existing destination files, and closing the session mid-operation.

### Adding a remote tool

Define the action and validation in `remote_helper.run()`, then implement the request and result/error handling in `Session`. Specify JSON, permissions, output limits, and execution time. For periodic requests, check the pending flag and ensure it is cleared on success, error, and session close. Consider request/directory identifiers to prevent stale results from being applied.

### Changing the UI and effects

The main palette and stylesheet are in `workspace_ui.apply_appearance()`. Keep object names and roles in sync. The overlay must not intercept clicks or change button size; the current event filter does not consume events. Test all themes, disabled state, keyboard focus, and buttons created after application startup. The resource card is kept compact to preserve SFTP space.

### Architecture or storage changes

- Do not change the `Host` contract or credential ID without a migration plan.
- Design cleanup of old credential identifiers and rollback behavior for save failures.
- Separating transfers from the shell requires a clear decision about Paramiko ownership, locks, cancellation, and resource closure; sharing a client between threads without a plan is not a ready-made solution.
- Keep each change small and deliver only the necessary files; do not add test files or dependencies to the user package without agreement.

<a id="testing"></a>

## 10. Testing and Acceptance Criteria

### Actual test status

There is no automated test suite in the delivered version. Before the test file was removed, 8 non-GUI tests were reported as passing and 6 GUI tests as failing/unavailable; do not interpret that as a successful test of the current interface. The Qt environment had an EGL issue, and a local attempt showed `undefined symbol: eglQueryString`. Real SSH/SFTP connections, keyring, and visual confirmation on the target system are still required.

### Syntax check

```bash
python -m py_compile MAIN13.PY workspace_ui.py remote_helper.py
```

This command checks syntax only; it does not verify dependencies, GUI, network security, or behavior.

### Test helper without SSH

On a test Linux system, these two read-only requests can be run:

```bash
python remote_helper.py '{"action":"stats","args":{}}'
python remote_helper.py '{"action":"processes","args":{}}'
```

The output should be JSON with `ok: true`; resources and processes refer to the machine where the command is run. The quoting examples are for POSIX shells and may differ in PowerShell/CMD. This does not test SSH or the GUI. The `run`, `signal`, and `file_stop` actions have real effects; use them only with test files and processes.

### Manual release checklist

Use a test account, key, and server; running the application may modify `hosts.json` and `known_hosts` in the local account.

- [ ] Install and start on target Windows and Linux systems; welcome page, Add Host, search, and connect to selected host.
- [ ] All three themes, font sizes 8–20, button feedback, disabled state, keyboard focus, and restored window geometry.
- [ ] Password, encrypted key, agent, incorrect password, re-login, keyring save/delete, and unavailable backend.
- [ ] Accept and reject unknown key; reject changed key; close tab during connection or host-key confirmation.
- [ ] Shell typing, arrows, Ctrl+C, copy/paste and dangerous-text confirmation, Unicode, and cursor.
- [ ] Check repeated refresh with low and high output; resize window and change font without changing PTY from 100×30.
- [ ] SFTP navigation, spaces and Unicode in names, empty/non-empty folders, insufficient permissions, overwrite confirmation, progress, and interrupted transfer.
- [ ] Network loss, close tab during transfer, and exit with multiple sessions; no abandoned active QThread.
- [ ] Run test file, log, quick exit/error, multiple processes, Stop, and signals only on test processes.
- [ ] Missing `python3` or `/proc`, stale result for previous folder, slow network, and long transfer; no flood of warnings.
- [ ] Corrupt JSON, invalid QSettings values, and save failure; do not overwrite corrupt hosts data or store passwords in files/logs.

For future GUI tests, `QT_QPA_PLATFORM=offscreen` may help in a headless environment, but Qt system libraries are still required and a test without a display does not replace visual testing.

<a id="troubleshooting"></a>

## 11. Troubleshooting

| Symptom | What to check |
|---|---|
| `Error reading SSH protocol banner`, `WinError 10038`, or `no existing session` | Connection failure before SSH completed; check address, actual SSH port, network/VPN, firewall, and server. The message alone does not identify a definitive cause. |
| Server key changed | Do not bypass the connection check; independently verify the fingerprint and correct the relevant `known_hosts` entry. |
| Credentials are not saved | Check the system's secure backend, whether Secret Service is running on Linux, and keyring warnings. |
| `ModuleNotFoundError` | Check the interpreter and virtual environment, requirements installation, and that source files are together. |
| EGL or Qt plugin error | Check graphics libraries and Qt/system compatibility; offscreen mode does not remove all EGL dependencies. |
| Shell works but SFTP does not | Check the server's SFTP subsystem and permissions; its failure does not necessarily mean the entire connection failed. |
| Resources or Run/Stop do not work | Check Linux, `/proc`, account permissions, and `python3` on the non-interactive session's `PATH`. |
| Terminal responds slowly during a transfer | The worker processes operations in sequence; a progress bar does not mean transfers have an independent worker. |
| Terminal still flickers / text selection moves | Investigate full replacement in `Terminal.feed()` and output volume separately from resize; confirm the final fix on the target system. |
| Application takes a long time to exit | A worker may be waiting for a network operation/timeout; do not forcibly destroy a QThread. |
| Host list cannot be edited | Fix the `hosts.json` loading error and restart the application; do not delete the original file without a backup. |

<a id="roadmap"></a>

## 12. Limitations and Next Priorities

### Current limitations

The terminal is basic: no colors or real scrollback, fixed page size, and full page replacement; full Unicode and full-screen application compatibility have not been verified. Folder transfer, an independent transfer queue, transfer resume, automatic reconnect, automatic Python restart, and Snippets are not available. Process tools are Linux-oriented and depend on what the account can see in `/proc`. SIGTERM does not guarantee process termination, and the helper is not a service manager.

### Suggested follow-up, not implemented features

- First, confirm refresh behavior and stability on the target system, including real SSH/SFTP and keyring connections.
- Profile the `Terminal.feed()` path and design reduced/incremental rendering; then improve colors, scrollback, and Unicode handling. Restore resize only with independent design and testing.
- Separate shell reading from transfers and the helper, with clear connection ownership, timeouts, cancellation, and safe shutdown.
- With project agreement, add unit tests for storage, credentials, errors, and helper, plus SSH/SFTP integration tests; run CI on Windows and Linux.
- Gradually split the model, UI, credential store, worker, and terminal into small modules; use dependency injection for tests without a network.
- Improve data migration and old-credential cleanup, JSON/QSettings validation, and error reporting that contains no secrets.
- Add versioned packaging, a lockfile, dependency security checks, and installation/release testing.

Constant acceptance criterion for all changes: preserve host-key verification, credential storage in keyring, and confirmation for sensitive operations; never claim something is “tested” without stating the environment and actual result.
