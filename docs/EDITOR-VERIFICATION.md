# Continuous editor verification

The paired editor and reader now share a measured, continuous text viewport. A lightweight source-order index supports bounded content requests and direct passage navigation. Focused, composing, dirty, conflicted and selected rows remain attached; idle rows are released outside the viewport. Returning to a released passage reloads its current durable draft. Editor and reader positions use independent versioned library settings and local recovery copies.

Editing history follows the most recent operation across passages. Typing, composition, emphasis, links, applied suggestions and accepted alignment changes can be undone and redone. Undo writes a new draft against the current accepted revision; it cannot remove immutable history or restore a human Ready mark. Canonical JSON property order and the server's resolution of an initially unspecified token snapshot do not create spurious undo operations. In-memory history is bounded to 200 operations per retained passage, 500 operations per edition and 500 passage histories. Reload preserves drafts and accepted history but starts a new undo session.

A shared scalar text model handles native contenteditable block wrappers, placeholder breaks, literal newlines, supplementary-plane characters and Tibetan text. Storage, formatting ranges, selection capture and selection restoration use that same model. Clipboard insertion retains the supplied string directly, including BOM, CRLF, combining sequences and trailing blank lines. Native line wrapping does not become stored text.

Composition defers draft checkpoints and application shortcuts until the composition ends. Enter navigates to the next passage; Shift+Enter inserts a line break. Up/Down cross passages only at the start/end boundary. Undo/redo, emphasis, links and passage navigation also have visible controls. A link dialog returns editing focus before applying its captured selection.

Failed draft saves retain text, marks and mapping context in local recovery. Retryable transport failures are distinguished from revision conflicts. A conflict exposes the acknowledged remote text and an editable rich local copy; saving the user's merged choice appends a new draft. Background refresh preserves active text/selection while refreshing safe metadata. Formatting-only draft changes also invalidate Ready.

## Evidence and limits

- `tests/browser/editor.spec.ts` covers emphasis/save/reload, boundary navigation, synthetic composition, native Chromium composition via DevTools `Input.imeSetComposition`, rich recovery after a failed save, large-document recycling, cross-passage undo, multiline scalar link ranges, accepted-alignment undo/Ready invalidation, two-window conflict merging and first-edit undo after token snapshot acknowledgement and recycling.
- The clipboard browser test supplies an exact clipboard string and compares the retained source, including CRLF/BOM/trailing breaks. It cannot preserve bytes already changed by the operating system before the browser receives clipboard data.
- Backend tests cover independent editor positions after restart, exact bounded editor rows, formatting-only Ready invalidation, rejection of unaccepted formatting and an audited compensating undo draft with unchanged accepted history.
- [Scale evidence](evidence/editor-scale.json) records warm navigation and mounted-row counts for the synthetic 100-project, 20,000-passage, 2,039,998-scalar corpus. This is a browser/editor measurement, not live model throughput or certification of every research/history search.
- [Reference evidence](evidence/reference-editor.json) checks the owner's live source, matching editor rows, distant navigation, selection preservation and reload. [Restart evidence](evidence/editor-restart.json) compares the retained library checkpoint before and after the application update.

Full source/token correction, search/filter workflows, apparatus management, larger history queries, all keyboard commands, real operating-system IME combinations and typography extremes remain in the implementation ledger. These checks do not certify the complete application.

## Application checkpoint

The complete regression run passes 204 Python tests and 35 Playwright tests. TypeScript, the production build, Ruff and whitespace checks pass. Visual inspection covered the synthetic long editor at 1500×1000 and the reference text at 1500×1050. Default editor jumps align the Tibetan glyph range below the sticky toolbar.

The controlled update retained 114 accepted heads, 230 completed processing steps, all 146 source segments and zero Ready marks. The live editor matched all source/target rows, visited passages 1, 50 and 146, retained a Tibetan selection through the Appearance pane and reopened at its saved position. The source hash remained unchanged. At that checkpoint, 57 passages had accepted translations; processing resumed from the retained run.
