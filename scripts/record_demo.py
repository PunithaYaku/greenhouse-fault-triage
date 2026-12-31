"""Record the demo commands in a real terminal, for the demo video.

    python3 scripts/record_demo.py demo.cast

Starts a shell, types each command, waits for it to finish and saves the output
with its real timing in asciicast v2 format. Nothing is edited or replayed here.
"""

import fcntl
import json
import os
import pty
import select
import struct
import sys
import termios
import time

COMMANDS = (
    "python3 scripts/review_model.py",
    "python3 scripts/demo.py model",
    "python3 scripts/demo.py triage",
    "python3 scripts/demo.py unsafe-output",
    "python3 scripts/demo.py fm-timeout",
)
COLUMNS, ROWS = 104, 46  # tall, so nothing scrolls away
PROMPT = "greenhouse-fault-triage $ "


class Recorder:
    def __init__(self):
        self.pid, self.terminal = pty.fork()
        if self.pid == 0:
            os.environ.update(PS1=PROMPT, TERM="xterm-256color", HISTFILE="/dev/null")
            os.execvp("bash", ["bash", "--norc", "--noprofile", "-i"])
        fcntl.ioctl(self.terminal, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
        self.started, self.events = time.monotonic(), []

    def now(self):
        return round(time.monotonic() - self.started, 3)

    def listen(self, seconds):
        """Collect output for a while, stopping early once nothing more is waiting."""
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            if select.select([self.terminal], [], [], left)[0]:
                data = os.read(self.terminal, 65536).decode(errors="replace")
                self.events.append([self.now(), "o", data])

    def wait_for_prompt(self, seconds=90):
        deadline = time.monotonic() + seconds
        while not (self.events and self.events[-1][2].endswith(PROMPT)):
            if time.monotonic() > deadline:
                raise SystemExit("The command did not finish in time.")
            self.listen(0.05)

    def run(self, command):
        os.write(self.terminal, b"\x0c")  # Ctrl+L clears the screen
        self.listen(0.8)
        self.events.append([self.now(), "m", command])
        for letter in command:
            os.write(self.terminal, letter.encode())
            self.listen(0.045)
        self.listen(0.4)
        os.write(self.terminal, b"\r")
        self.listen(0.2)
        self.wait_for_prompt()
        self.listen(1)


def main():
    recorder = Recorder()
    recorder.wait_for_prompt()
    for command in COMMANDS:
        recorder.run(command)
    header = {"version": 2, "width": COLUMNS, "height": ROWS, "timestamp": int(time.time()),
              "title": "Greenhouse fault triage, live run"}
    with open(sys.argv[1], "w", encoding="utf-8") as target:
        for line in (header, *recorder.events):
            target.write(json.dumps(line) + "\n")
    print(f"Saved {len(recorder.events)} events, {recorder.now():.0f} seconds")


if __name__ == "__main__":
    main()
