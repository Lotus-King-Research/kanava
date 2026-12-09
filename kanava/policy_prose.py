"""Exact prose text and its presentation ranges travel as one merge unit."""


def prose_part(value, key):
    return {'text': value[key], 'marks': value.get('prose_marks', {}).get(key, [])}


def set_prose(value, key, part):
    value[key] = part['text']
    marks = value.setdefault('prose_marks', {})
    if part['marks']:
        marks[key] = part['marks']
    else:
        marks.pop(key, None)
    if not marks:
        value.pop('prose_marks', None)


def semantic_entry(entry):
    result = {
        key: value
        for key, value in entry.items()
        if key not in {'collection_revision', 'collection_id', 'entry_id', 'prose_marks'}
    }
    result['references'] = [
        {key: value for key, value in ref.items() if key != 'passage_marks'}
        for ref in result.get('references', [])
    ]
    return result
