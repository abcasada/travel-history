"""Ninja names OpenAPI components by class name, so two schema classes with the same name in
different apps silently become one component and the generated client gets the wrong type
(item 23's vehicle merge vs item 19's review merge; D-113's enums likewise)."""

from collections import defaultdict

from ninja import Schema


def _subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def test_api_schema_class_names_are_unique():
    import config.api  # noqa: F401  (imports every router, so every schema class)

    modules = defaultdict(set)
    for cls in _subclasses(Schema):
        if cls.__module__.startswith("travel."):
            modules[cls.__name__].add(cls.__module__)
    clashes = {name: sorted(mods) for name, mods in modules.items() if len(mods) > 1}
    assert clashes == {}
