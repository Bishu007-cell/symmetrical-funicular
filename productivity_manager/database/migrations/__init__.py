"""Database migrations package."""

from .manager import run_safe_migrations

__all__ = ["run_safe_migrations"]
