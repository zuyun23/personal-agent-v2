"""The invented people, one in each file, found by themselves: whoever adds one adds a file.

All names, numbers and lives in here are made up."""

import pkgutil
from importlib import import_module

from evals.life.script import Person

PEOPLE: tuple[Person, ...] = tuple(
    import_module(f"{__name__}.{module.name}").PERSON for module in pkgutil.iter_modules(__path__)
)
