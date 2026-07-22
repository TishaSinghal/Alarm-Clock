"""Enable ``python -m clockcli`` as an alias for the ``clock`` CLI."""

from clockcli.cli import app

if __name__ == "__main__":  # pragma: no cover - trivial dispatch
    app()
