"""Packs what the server reads (catalog, views, web, demo, plugin) into the wheel, next to the code.

A clone reads those folders from its root, so an editable install packs nothing.
"""

from __future__ import annotations

from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

BUNDLED = ("catalog", "views", "web", "demo", "plugin")


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version != "editable":
            build_data["force_include"].update({f"{self.root}/{name}": f"openua/bundle/{name}" for name in BUNDLED})
