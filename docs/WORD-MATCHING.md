# Word matching

Word matching links each English word to the Tibetan words it translates. It is a project setting: on by default, and on for every existing project.

## Where it is set

| | App | API | CLI |
| --- | --- | --- | --- |
| At setup | New project → **Word matching** (beside Include Word translation) | `POST /api/projects` with `word_matching: false` | `kanava agent translate … --no-word-matching` (or `prepare`) |
| Later | Settings → Processing → **Word matching** | `PATCH /api/projects/{id}/pipeline` `{operation_id, stage: "word_matching", enabled}` | `kanava agent pipeline PROJECT --set word_matching off --operation-id ID` (`on` to switch back) |

It is not an automation stage: **Fully automatic** leaves it alone. `GET /api/projects/{id}/pipeline` reports it with the stages. The project record stores it only when off, so existing project records are unchanged.

## When it is off

- **Accepting.** A passage is accepted without word links. Links that validate are kept; any others are dropped, and none are required. A passage without its word grouping gets it locally when accepted. The accepted change records `word_matching: off`.
- **Drafts.** A saved draft is complete without links, so no passage shows *alignment needs review*.
- **Ready.** Unchanged: a human decision only. In the app, **Mark Ready** on an edited passage first accepts the edit.
- **Translation.** The model is told to return no word links, and a translation is never retried or held back for its links.
- **Word linking.** Nothing is queued automatically. Waiting automatic requests finish without a model call. An editor can still ask for links on one passage.
- **Imported English.** Accepted as it stands, without any model call ([IMPORTED-ACCEPTANCE.md](IMPORTED-ACCEPTANCE.md)).
- **Publishing, backups and new source versions.** A revision accepted without links publishes, restores and carries across a source checkpoint like any other.

Policy checks, AI review and every other completion requirement are unchanged.

## Switching it back on

Links are required again from the next edit. Passages already accepted without links keep none, and nothing is queued to add them; a passage gets links when it is next edited, or when an editor asks for them.
