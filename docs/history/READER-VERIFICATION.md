# Continuous reader verification

The reader presents the complete selected edition as source-ordered logical units. English precedes Tibetan by default; all five publication component layouts are selectable. Headings, verse/prose, citations, colophons and accepted rich marks retain their formatting. Every translated unit exposes Draft or human Ready state, calculated by the same revision/alignment/policy checks as publication capture. Missing translation and KVP content are explicit.

A lightweight ordered index supplies lengths and heading labels. Content requests contain at most 120 passage identities; the browser keeps at most 400 cached content units and mounts measured rows around the viewport. Focused and selected rows remain attached. Fenwick prefix sums support long-distance navigation without measuring the entire document. The sticky toolbar exposes the heading outline, passage jump, component layout, current position and explicit text refresh.

Positions retain source-version identity, segment, component, scalar offset, viewport inset and layout. Versioned SQLite settings survive application restarts. Failed saves remain in browser recovery storage and retry on navigation or reload. Typography uses logical text anchors, including a retained native selection while the Appearance pane has focus. Navigation between reader and editor preserves the active passage; accepted marks also remain visible when no draft projection exists.

## Verification

- Six Python tests cover bounded read windows, exact source/edition ownership, policy-sensitive Ready authority, latest-draft literal searches (including before any accepted head), accepted marks, position conflicts/restart, and absence of publication side effects.
- Browser tests cover all component arrangements, position/layout recovery after reload, direct inline-edit navigation, Tibetan selection and character-position retention through typography changes, pinned selections during distant scrolling, failed-save recovery, persistent empty searches, and segmentation arriving while Reader is open.
- The full regression run passes 202 Python tests and 23 browser tests. TypeScript, production build, Ruff and whitespace checks pass.
- Visual inspection covers the real Tibetan reference at 1500×1050 and the small/large acceptance fixtures at 1500×1000. The sticky toolbar masks rows passing behind it; Tibetan shaping, serif translation text, component order and review labels were inspected.

## Scale and limits of the measurements

The synthetic library contains at least 100 projects. Its long text has 20,000 segments and 2,039,998 source scalar values, with prose, verse and periodic headings. It contains explicitly identified fixture data, never fabricated model evidence. [Scale measurements](evidence/reader-scale.json) record the Apple M1 Max, 64 GB memory, macOS release, warm navigation/search times, per-input time to the next frame, selection response and mounted-row count.

Fixture construction, first load, model execution and resource acquisition are excluded from the warm timings. Literal source/target search uses SQLite matching within the selected edition; this is not certification of every indexed research/memory search. Typing samples exercise one inline editing passage after navigating through the long corpus. At this reader checkpoint the editor still used 50-passage pages. The subsequent [editor verification](EDITOR-VERIFICATION.md) supersedes that limitation with continuous editing, undo and composition checks. Typography extremes remain a separate gate.

Reader text refresh is explicit. Existing selections are preserved during refresh; their passages remain unchanged until released and refreshed. The initial heading index refreshes when reopening the view. Broader search scopes, status filters, automatic revision/index updates, keyboard reader commands and portable workspace/pane preferences remain tracked work. Reading-position settings themselves are in the library; selected workspace view/edition currently use browser preferences.

## Live reference and restart

[Reference evidence](evidence/reference-reader.json) records exact source-range comparison for all 146 units, all five layouts, source hash, accepted translation count and zero Ready marks. This checks the owner's imported Lotsawa text through the running application and normal reading endpoints.

[Restart evidence](evidence/reader-restart.json) records the controlled pause, graceful shutdown, unchanged retained heads/manifests/Ready projections, completed-step preservation and resumed queue. No source or translation text was edited during reader verification. Publication outputs remained immutable; reading created no publication snapshot.
