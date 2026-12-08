"""
Backends: the libraries kapipy converts query results into.

!!! warning "Provisional"
    This package is provisional until kapipy 1.0. It may change in a 0.x
    minor release, with a changelog note.

For now it holds only `FeatureTable`, the neutral form every backend
converts from. Nothing in kapipy uses it yet.
"""

from ._feature_table import Column, FeatureTable, LOGICAL_TYPES

__all__ = ["Column", "FeatureTable", "LOGICAL_TYPES"]
