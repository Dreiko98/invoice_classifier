"""CLI administrativo; también disponible mediante el wrapper raíz manage.py."""

from .admin_cli import run


if __name__ == "__main__":
    raise SystemExit(run())
