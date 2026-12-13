"""Generate schemas and initial CSS from the same Python contracts used by the service."""

import inspect
import json
from pathlib import Path

from kanava import (
    completed_contracts,
    completion_contracts,
    concordance_contracts,
    contracts,
    glossary_browser,
    glossary_tables,
    model_catalog,
    note_contracts,
    review_contracts,
)
from kanava.appearance import REGISTRY
from kanava.golden import (
    GoldenChoice,
    GoldenControl,
    GoldenReading,
    GoldenReadingChange,
    GoldenReadingRemove,
    GoldenSources,
    GoldenStart,
)

root = Path(__file__).resolve().parent.parent
schema_dir = root / 'schemas'
schema_dir.mkdir(exist_ok=True)


def export(model):
    (schema_dir / (model.__name__ + '.json')).write_text(
        json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2) + '\n'
    )


# The settings requests include their nested types. Keep the storage format private.
export(model_catalog.SaveModels)
export(model_catalog.RefreshModels)
for request in (
    GoldenStart,
    GoldenSources,
    GoldenControl,
    GoldenChoice,
    GoldenReading,
    GoldenReadingChange,
    GoldenReadingRemove,
):
    export(request)
for module in (
    review_contracts,
    concordance_contracts,
    completed_contracts,
    note_contracts,
    contracts,
    completion_contracts,
    glossary_tables,
    glossary_browser,
):
    for _, model in inspect.getmembers(module, inspect.isclass):
        if issubclass(model, contracts.Model) and model.__module__ == module.__name__:
            export(model)
lines = [
    '/* Generated from kanava.appearance.REGISTRY; edit the registry, not this file. */',
    '@layer tokens {',
    ':root {',
]
for parameter in REGISTRY:
    value = str(parameter.default) + (parameter.unit if parameter.type == 'number' else '')
    lines.append(f'  {parameter.css}: {value};')
lines += ['}', '}']
(root / 'frontend/src/styles/defaults.css').write_text('\n'.join(lines) + '\n')
