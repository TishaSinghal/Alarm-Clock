"""clockcli — a CLI alarm clock with a client-daemon architecture.

The package is split into a thin CLI *client* (:mod:`clockcli.cli`) and a
long-lived *daemon* (:mod:`clockcli.daemon`) that owns scheduling and sound.
They communicate over a Unix domain socket using a small JSON protocol
(:mod:`clockcli.ipc`).  Everything below the daemon is plain, testable engine
code with an injected time source (:mod:`clockcli.clock`).
"""

__version__ = "0.1.0"

APP_NAME = "clockcli"
