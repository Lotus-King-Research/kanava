# Appearance verification — 14 September 2026

The 76-parameter registry now drives global, project, editor, reader and publication preference layers. Effective values retain their origin and exact setting/registry references. Each layer stores sparse overrides; resetting a control resumes inheritance. Combined paper/margin constraints are checked across affected projects and views before a global preference is saved.

The Appearance panel provides grouped controls, numeric inputs, inheritance labels, a mixed-script preview, group/all resets, and named presets. Presets can be created, renamed, duplicated, updated, applied, imported and exported. Applying a preset copies a pinned revision; later changes to the preset cannot change already applied values. Project ownership and both preset/settings versions are checked. Unknown retired controls survive portable preference and preset round trips.

Preference saves use compare-and-swap versions and a local recovery copy. On conflict, the user can compare saved and local values, retain only locally changed controls while preserving unrelated remote edits, or choose the saved version. A failed appearance save does not prevent the project text from loading. Manual backups and explicit Save flush appearance and text drafts.

Live changes preserve a logical row anchor after reflow and restore the editing caret or a backwards Tibetan selection when the panel closes. A passage-style control applies heading ranks, citation and colophon formatting through the existing revisioned projection. It does not mutate source characters, segment boundaries or translation pairs. Heading spacing now has visible editor bindings.

Eleven backend appearance tests and seven browser appearance tests pass. The full verification run passed 159 backend tests, 16 browser tests, TypeScript, production build and Ruff. The browser render was inspected with bundled Noto Serif Tibetan and Lora. [Machine-readable evidence](evidence/appearance.json).

The running reference library was restarted without changing its 42 accepted heads, 146-segment manifest or zero human Ready marks. Named presets and preference history are stored in the ordinary immutable artifact graph and pass the backup audit.

Remaining: publication renderer/output bindings, exhaustive supported font/geometry extremes, large-library reflow and responsiveness, and migrations when future schemas introduce different units. Current version-1 preferences are preserved; this does not claim unimplemented future conversion paths.
