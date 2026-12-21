"""Compile exact policy term matching once for a fixed historical snapshot.

This is a request-scoped optimization: no mutable policy defaults are cached as
historical facts. Matching remains literal, case-sensitive Unicode substring
matching, including overlapping terms and aliases, in collection order.
"""

from __future__ import annotations

import re
from collections import OrderedDict, deque
from copy import deepcopy
from threading import RLock

from .integrity import digest, json_bytes
from .policy_prose import semantic_entry


class PolicyMatcher:
    def __init__(self, snapshot):
        self.entries = deepcopy(snapshot['entries'])
        self.nodes = [{}]
        self.failure = [0]
        self.outputs = [set()]
        terms = set()
        for index, entry in enumerate(self.entries):
            for term in (entry['headword'], *entry['aliases']):
                if not term:
                    continue
                terms.add(term)
                state = 0
                for char in term:
                    child = self.nodes[state].get(char)
                    if child is None:
                        child = len(self.nodes)
                        self.nodes[state][char] = child
                        self.nodes.append({})
                        self.failure.append(0)
                        self.outputs.append(set())
                    state = child
                self.outputs[state].add(index)
        # A bounded literal-only regex rejects nonmatching sources in C.
        # Larger dictionaries retain the full trie path; no terms are omitted.
        prefixes = {}
        for term in sorted(terms):
            prefixes.setdefault(term[:4], []).append(term[4:])
        expression = '|'.join(
            re.escape(prefix) + '(?:' + '|'.join(re.escape(suffix) for suffix in suffixes) + ')'
            for prefix, suffixes in prefixes.items()
        )
        self.gate = (
            re.compile(expression)
            if expression and len(expression) <= 65536 and len(prefixes) <= 128
            else None
        )
        self.suffix_output = [0] * len(self.nodes)
        queue = deque(self.nodes[0].values())
        while queue:
            state = queue.popleft()
            for char, child in self.nodes[state].items():
                queue.append(child)
                fallback = self.failure[state]
                while fallback and char not in self.nodes[fallback]:
                    fallback = self.failure[fallback]
                fallback = self.nodes[fallback].get(char, 0)
                self.failure[child] = fallback
                self.suffix_output[child] = (
                    fallback if self.outputs[fallback] else self.suffix_output[fallback]
                )
        self.semantic_entries = [semantic_entry(entry) for entry in self.entries]
        # What Policies.currency compares: guideline wording is no part of it, so rewording the guidelines
        # leaves remembered and carried translations as current as they were.
        self.static = {
            'baseline': deepcopy(snapshot['baseline']),
            'language': snapshot['target_language'],
            'reference_dictionaries': deepcopy(snapshot.get('reference_dictionaries')),
        }
        self.fingerprints = OrderedDict()
        self.sources = OrderedDict()
        self.lock = RLock()
        self.semantic_key = digest(
            json_bytes({**self.static, 'entries': sorted(self.semantic_entries, key=json_bytes)})
        )

    def matched_indices(self, source):
        if not self.entries or self.gate is not None and self.gate.search(source) is None:
            return ()
        state, matched = 0, set()
        for char in source:
            while state and char not in self.nodes[state]:
                state = self.failure[state]
            state = self.nodes[state].get(char, 0)
            matched.update(self.outputs[state])
            suffix = self.suffix_output[state]
            while suffix:
                matched.update(self.outputs[suffix])
                suffix = self.suffix_output[suffix]
        return tuple(sorted(matched))

    def applicable(self, source):
        return [self.entries[index] for index in self.matched_indices(source)]

    def currency(self, source):
        """Policies.currency of the compiled snapshot for one passage's source."""
        with self.lock:
            if source in self.sources:
                self.sources.move_to_end(source)
                return self.sources[source]
        with self.lock:
            value = self._currency(source)
            self.sources[source] = value
            if len(self.sources) > 32768:
                self.sources.popitem(last=False)
        return value

    def equivalent(self, other, source):
        return self.semantic_key == other.semantic_key or self.currency(source) == other.currency(source)

    def _currency(self, source):
        indices = self.matched_indices(source)
        cached = self.fingerprints.get(indices)
        if cached is not None:
            self.fingerprints.move_to_end(indices)
            return cached
        entries = [self.semantic_entries[index] for index in indices]
        value = digest(json_bytes({**self.static, 'entries': sorted(entries, key=json_bytes)}))
        self.fingerprints[indices] = value
        if len(self.fingerprints) > 512:
            self.fingerprints.popitem(last=False)
        return value
