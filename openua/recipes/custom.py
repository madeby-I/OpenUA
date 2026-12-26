"""Custom recipe: delegate to a Python callable ``package.module:function``."""

from __future__ import annotations

import importlib
import inspect
from typing import Any

from ..catalog import Source
from ..config import Settings
from ..http import Http
from .base import FetchResult, RecipeError


async def fetch(source: Source, http: Http, settings: Settings) -> FetchResult:
    target = source.recipe.custom
    if ":" not in target:
        raise RecipeError(f"{source.id}: recipe.custom must look like 'package.module:function'")
    module_name, func_name = target.split(":", 1)
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise RecipeError(f"{source.id}: cannot import {module_name}: {exc}") from exc
    func = getattr(module, func_name, None)
    if func is None:
        raise RecipeError(f"{source.id}: {module_name} has no attribute {func_name}")
    result: Any = func(source, http, settings)
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, FetchResult):
        return result
    if isinstance(result, list):
        return FetchResult(records=[r for r in result if isinstance(r, dict)])
    raise RecipeError(f"{source.id}: custom fetcher returned {type(result).__name__}, expected list or FetchResult")
