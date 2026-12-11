"""Release an identified child, prepare its terminal, and exec without changing PID."""

import ctypes
import fcntl
import os
import signal
import sys
import termios


def main() -> None:
    release_fd, error_fd, launcher, handoff, identity_fd, terminal_fd = map(int, sys.argv[1:7])
    command = sys.argv[7:]
    if handoff:
        ready_r, ready_w = os.pipe()
        resident = os.fork()
        if resident:
            os.close(ready_w)
            ready = os.read(ready_r, 1)
            os.close(ready_r)
            if ready != b"R":
                os._exit(126)
            os.write(identity_fd, str(resident).encode())
            os.close(identity_fd)
            os._exit(0)
        os.close(ready_r)
        os.setsid()
        os.write(ready_w, b"R")
        os.close(ready_w)
    os.close(identity_fd)
    if launcher:
        # PR_SET_PDEATHSIG survives exec and binds the child to its launcher.
        if ctypes.CDLL(None, use_errno=True).prctl(1, 9):
            os.write(error_fd, str(ctypes.get_errno()).encode())
            os._exit(126)
        if os.getppid() != launcher:
            os._exit(126)
    go = os.read(release_fd, 1)
    os.close(release_fd)
    if go != b"G":
        sys.exit(126)
    os.set_inheritable(error_fd, False)
    try:
        if terminal_fd >= 0:
            fcntl.ioctl(terminal_fd, termios.TIOCSCTTY, 0)
            os.tcsetpgrp(terminal_fd, os.getpgrp())
            # A background launcher may ignore these; its terminal jobs must not.
            for number in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGPIPE,
                           signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU):
                signal.signal(number, signal.SIG_DFL)
            signal.pthread_sigmask(signal.SIG_SETMASK, ())
        os.execvpe(command[0], command, os.environ)
    except OSError as error:
        os.write(error_fd, str(error.errno).encode())
        os._exit(126)


if __name__ == "__main__":
    main()
