"""
The shared deprecation helper and message template (013, Q7).

Every deprecation goes through `warn_deprecated` with an entry in
`DEPRECATIONS`. Each entry's anchor must exist on `docs/deprecations.md`; a
test checks this.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

DOCS_URL = "https://phaakma.github.io/kapipy"

MESSAGE_TEMPLATE = (
    "`{old}` is deprecated since {since} and will be removed in {removal}; "
    "use `{new}` instead. See {docs_url}/deprecations/#{anchor}"
)


@dataclass(frozen=True)
class Deprecation:
    old: str
    new: str
    since: str
    removal: str
    anchor: str
    category: type[Warning] = DeprecationWarning

    @property
    def message(self) -> str:
        return MESSAGE_TEMPLATE.format(
            old=self.old,
            new=self.new,
            since=self.since,
            removal=self.removal,
            docs_url=DOCS_URL,
            anchor=self.anchor,
        )


DEPRECATIONS: dict[str, Deprecation] = {
    d.anchor: d
    for d in [
        Deprecation(
            old="GISK.get",
            new="GISK.content",
            since="0.5.0",
            removal="1.0.0",
            anchor="gisk-get",
        ),
        Deprecation(
            old="kapipy.gis.has_arcgis",
            new="kapipy.backends.available()",
            since="0.5.0",
            removal="1.0.0",
            anchor="has-arcgis",
        ),
        Deprecation(
            old="kapipy.gis.has_geopandas",
            new="kapipy.backends.available()",
            since="0.5.0",
            removal="1.0.0",
            anchor="has-geopandas",
        ),
    ]
}


def warn_deprecated(anchor: str, stacklevel: int = 3) -> None:
    """
    Emit the warning registered under `anchor`.

    Parameters:
        anchor (str): The key in `DEPRECATIONS`, which is also the anchor on
            the Deprecations page.
        stacklevel (int): Passed to `warnings.warn`. The default, 3, points at
            the caller of the deprecated function.
    """

    deprecation = DEPRECATIONS[anchor]
    warnings.warn(deprecation.message, deprecation.category, stacklevel=stacklevel)
