#!/usr/bin/env python3
"""Local-only start/stop/replay buttons for record_room.py (no web service)."""
import argparse
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from record_room import same_process
from tkinter import messagebox, ttk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.home()/'room-recordings')
    parser.add_argument('--namespace', default='/camera/camera')
    parser.add_argument('--self-test', action='store_true', help='construct window and exit without recording')
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    app = tk.Tk()
    app.title('Private room recordings')
    app.geometry('650x230')
    messages = queue.Queue()
    selected = tk.StringVar()
    status = tk.StringVar(value='Ready. Start creates a new private take; Stop verifies and exports it.')
    busy = False
    active = None
    script = Path(__file__).with_name('record_room.py')

    def refresh():
        nonlocal active
        for statefile in root.glob('*/take.json'):
            try:
                state = json.loads(statefile.read_text())
                if state['status'] in ('starting', 'recording') and same_process(state):
                    active = statefile.parent
                    selected.set(active.name)
            except (OSError, ValueError, KeyError):
                continue
        choices['values'] = sorted((p.parent.name for p in root.glob('*/take.json')), reverse=True)

    def run(command):
        nonlocal busy
        if busy: return
        busy = True
        start.configure(state='disabled')
        stop.configure(state='disabled')
        replay.configure(state='disabled')
        status.set('Working: ' + command[0])
        def worker():
            result = subprocess.run([sys.executable, str(script), *command], text=True, capture_output=True)
            messages.put((command[0], result.returncode, result.stdout, result.stderr))
        threading.Thread(target=worker, daemon=True).start()

    def begin():
        if active is not None:
            messagebox.showinfo('Recording', 'Stop the active take first.')
            return
        run(['start', '--root', str(root), '--namespace', args.namespace, '--export'])

    def finish():
        if active is not None: run(['stop', str(active)])

    def play():
        if selected.get(): run(['replay', str(root/selected.get())])

    def poll():
        nonlocal busy, active
        try:
            command, code, out, error = messages.get_nowait()
            busy = False
            if code:
                status.set(error.strip() or 'Operation failed. Inspect this take’s logs.')
            elif command == 'start':
                active = Path(out.strip().splitlines()[-1])
                selected.set(active.name)
                status.set('Recording: ' + active.name)
            elif command == 'stop':
                active = None
                status.set('Saved, verified and exported. Select a take and Replay MP4.')
            else: status.set('Replay finished.')
            refresh()
        except queue.Empty: pass
        if not busy:
            if active is not None:
                try:
                    state = json.loads((active/'take.json').read_text())
                    if state['status'] in ('ready', 'saved', 'failed'):
                        status.set(state.get('error', state['status']) + ': ' + active.name)
                        active = None
                except (OSError, ValueError): pass
            start.configure(state='normal' if active is None else 'disabled')
            stop.configure(state='normal' if active is not None else 'disabled')
            replay.configure(state='normal' if active is None and selected.get() else 'disabled')
        app.after(200, poll)

    def close():
        if busy or active is not None:
            messagebox.showinfo('Finish recording', 'Stop the recording and wait for export before closing.')
        else: app.destroy()

    ttk.Label(app, text='Recordings stay private on this machine.').pack(pady=8)
    ttk.Label(app, text=str(root)).pack()
    choices = ttk.Combobox(app, textvariable=selected, state='readonly', width=62)
    choices.pack(pady=8)
    row = ttk.Frame(app)
    row.pack()
    start = ttk.Button(row, text='Start new take', command=begin)
    stop = ttk.Button(row, text='Stop and save', command=finish, state='disabled')
    replay = ttk.Button(row, text='Replay MP4', command=play)
    for button in (start, stop, replay): button.pack(side='left', padx=8)
    ttk.Label(app, textvariable=status, wraplength=620).pack(pady=12)
    app.protocol('WM_DELETE_WINDOW', close)
    refresh()
    app.after(200, poll)
    if args.self_test: app.after(300, app.destroy)
    app.mainloop()

if __name__ == '__main__': main()
