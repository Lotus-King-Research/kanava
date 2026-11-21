# Tibetan concordance

Agents, translators, and editors can look for wording variants and observable grammatical cues in the same corpus. The Words pane offers Tibetan concordance under Ask AI. Agents use the native API or CLI.

## Install a corpus revision

Run as the Kanava library owner. Kanava fetches the GitHub repository's default branch, retains the exact checkout, and builds the index in the selected library.

```sh
kanava concordance-index --github Lotus-King-Research/Dzogchen-Corpus --library /path/to/library
kanava agent --no-profile api-get /api/concordance
```

For a hosted account, run the same operation through the server operator CLI. Use a GitHub deploy key with read access to the corpus repository and the server's trusted GitHub host keys.

```sh
python -m kanava.server_cli concordance-sync USER --library library \
  --github Lotus-King-Research/Dzogchen-Corpus \
  --ssh-key /run/kanava-corpus-key --known-hosts /run/kanava-known-hosts
```

Use `--ref` for a fully qualified branch or tag such as `refs/heads/main`, or a full commit SHA. Existing local corpora still use `--corpus /path/to/corpus`, with optional `--repository OWNER/REPO --source-revision SHA` for GitHub citations. A GitHub sync reports the commit, update mode, documents indexed, documents reused and elapsed times. The first sync builds the index. Later syncs compare the pinned Git trees, index added or edited Markdown, and remove deleted contributions. Unchanged Markdown keeps its existing tokens and postings. When adopting an earlier or manually built index, the first sync verifies coverage against the Git checkout and fills any gaps while reusing matching entries.

The index verifies declared Markdown body hashes and retains provenance, including the edition, attribution, and source-page anchors where supplied. Original Tibetan and its Unicode scalar offsets survive normalization. The positional search index uses syllables and shads for surface forms and the pinned Botok dictionary for lemma and particle annotations. Botok coverage counts disclose lines processed without affix splitting and lines available through surface matching only.

The checkout and index are library-local. An incremental refresh stages a copy of the current SQLite index before applying edits, so readers continue using a consistent source revision. Rebuilding replaces the index atomically after a successful build. During a rebuild or after a failed fetch or build, the previous index stays available. Native backups retain cited review excerpts. After a restore, sync the corpus again to recreate the derived index.

## Query the corpus

Use `kanava agent schema ConcordanceQuery` for the request schema and `kanava agent concordance --input query.json` to search. Use `--no-profile` when targeting a local library. The corresponding API operation is `POST /api/concordance/query`.

Provide a fixed source segment by `text_version_id` and `segment_id`, or exact Tibetan in `text`. Optionally quote a `focus` and use `focus_start` for its zero-based scalar offset or `focus_occurrence` for its one-based occurrence. An unfocused wording query starts with the first 40 syllables and marks. Focused queries align the window around the quote. The response identifies the window used.

For a contested reading, outline the alternatives and write a named test for each observable cue. This example asks for variants of the disputed ending and for each of two ways the absences can be written.

```json
{
  "text": "འཁོར་བ་མེད་པར་མྱ་ངན་ལས་འདས་པ་མེད་པ།",
  "focus": "མེད་པར",
  "tests": [
    {"id": "wording", "kind": "witness"},
    {"id": "separate", "kind": "construction", "sequence": [
      {"form": "འཁོར་བ་མེད་པ"}, {"mark": "།"}, {"form": "མྱ་ངན་ལས་འདས་པ་མེད་པ"}
    ]},
    {"id": "linked", "kind": "construction", "sequence": [
      {"form": "འཁོར་བ་མེད་པར"}, {"gap": 2}, {"form": "མྱ་ངན་ལས་འདས་པ་མེད་པ"}
    ]},
    {"id": "separate_with_do", "kind": "construction", "sequence": [
      {"form": "འཁོར་བ་མེད་དོ"}, {"mark": "༔"}, {"form": "མྱ་ངན་ལས་འདས་པ་མེད"}
    ]}
  ]
}
```

- A `witness` test looks for close textual parallels around the focus. Check each hit's provenance before treating it as an edition of the same passage.
- A `construction` test matches ordered atoms. `form` matches complete written syllables. `lemma` and `particle` use Botok annotations. `mark` matches a literal shad. A `gap` skips up to that many syllables and stops at the next shad.
- Use `scope.source_id` for a corpus frontmatter ID, `scope.collection` for a collection, or `scope.work_id` when the corpus supplies a work cross-reference. A plain segment lookup supplies wording and usage tests.

Results return up to five exact Tibetan excerpts shared across tests. Each contains absolute match offsets into the Markdown body, its context offset, observed changes or cues, and a locator with file lines and print information where available. The corpus revision and each test's candidate count and truncation status give the search scope. When a test is broad, narrow it with a distinctive form or a collection. Set `"prefer_independent_usage": true` when a construction test needs examples from a different context. It ranks distinct usages first and marks excerpts containing the target line with `target_line_repeated`. Wording tests keep their original ranking. Omit `limit` for the default five-hit budget. Inspect the excerpt and decide what its wording contributes to the original reading. Patterns for coordination or attachment should anchor both phrases whose relationship is in question.

Use `kanava agent concordance --input query.json --compact` to read smaller evidence packets in an agent session. The compact output keeps the exact excerpts and their order. A hit's zero-based `document` indexes the shared `documents` array. Its `lines` and optional `pages` locate the passage. If `repository_url` is present, the GitHub locator uses that URL, `/blob/`, `source_revision`, the URL-encoded document path, and `#L<first>-L<last>`.

Tests with excerpts retain their `truncated` flag. `tests_without_displayed_hits` groups the remaining test IDs by `match_found` or `no_match`. A `_truncated` suffix marks an incomplete scan. An omitted hit `relation` means `corpus_parallel`.

## Cite a result in external review

Pass a hit's `pin` in the `concordance_pins` array when opening a native review context. The context retains the exact excerpt as source-stage evidence. Cite its delivered `reference_id` in the review decision. A pin from an older index can still be read in a context that already retained it. To add evidence in a new context, look it up on the installed revision.

For compact output, build the same pin using `corpus_revision` from the response, `path` and `sha256` from the referenced document, and the two offsets in the hit's `match_span`. The pin fields are `corpus_revision`, `path`, `document_sha256`, `start`, and `end`.
