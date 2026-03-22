"""Pytest configuration.

We deliberately do NOT bring up a full Pretix test environment in these
unit tests — that requires a Postgres DB, Redis, and the Pretix package
tree, which is overkill for the security-critical units we want to cover
in CI here. End-to-end integration is exercised in a real Pretix dev
instance against a NodeRails staging app.
"""
import sys
import os

# Make the package importable without an editable install.
_root = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if _root not in sys.path:
    sys.path.insert(0, _root)
