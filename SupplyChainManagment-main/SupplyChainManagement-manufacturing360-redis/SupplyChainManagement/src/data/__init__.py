"""Data-access layer for the manufacturing360 + Redis migration.

Agents and services depend on the repository interfaces in ``src.data.ports`` instead of writing SQL inline.
``src.data.factory`` returns the implementation selected by ``DATA_BACKEND`` (default ``postgres`` = unchanged behaviour).
"""
