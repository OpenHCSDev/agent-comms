## Shared Qt/Textual message readers

Candidate `db9162e61907207da31952fa3fa790ccd36c5b1b`, rebased onto main `13f0e4ac8216d0a3c71e2b7fa8de2ee5a6182108`. **22 changed source files.** The merged sbix, Run-preview/tall-font and phone-sidebar fixes remain on the base; this delta does not carry a second copy.

### One reader family, native painting

- Shared message-reader capabilities own Core observations, bounded view configuration and reader retirement. Qt composes them with its native document objects; Textual composes them with page-owned snapshots and its existing event pump.
- Indexed prepared blocks retain static content. Equal-height publications repaint the affected reader; geometry changes remeasure it. Native wheel input stays inside the targeted reader, leaving its sibling and outer history still.
- Eviction releases only that reader. Execution and other readers survive; reopening replays from the source cut. Width recreation preserves complete styled history. Settings reuse the existing ObjectState and field metadata.
- ApplicationSettings moved intact below its consumers, without a re-export; its holder is now typed. Existing navigator operations are declared on their contract. Managed read acknowledgements retain their original bus; unmanaged sessions use the selected bus.

### Actual combined-source consumer runs

Run `sol-comms-live-surfaces-1360b2c4` exercised this exact head with the read-only Core920964282 runtime and owned library f3455a5 source. Four independent isolated displays; all result JSON and the native frames were read.

- **Qt board: exit0.** 16→8 rows, 340→204px, publication on the same document, independent wheel, retirement/reopen and footer-last. Scratch `inline-message-1797108082174325985`.
- **Qt terminal: exit0.** 7,142 bytes/401 rows per reader; split UTF-8 and red/blue styles retained. Physical wheel stays local; local resume preserves cuts; 611→773→611px recreation retains history. Scratch `inline-message-1797108082174700441`.
- **Plain-st Textual board: exit0.** Preview/restoration, reader-local physical wheel, unchanged outer history, 16→8 rows and independent retirement/reopen. Scratch `tui-message-1797108082174885610`.
- **Plain-st Textual terminal: app exit0; st wrapper exit1.** Every scenario check completed: 7,142 bytes/401 rows each, styled split UTF-8, eviction/replay, local resume, 16→8 bounds and 61→92→61 cells. The script footer records `COMMAND_EXIT_CODE="0"`; st subsequently reports `couldn't read from shell: Input/output error`. This is not presented as an exit0 wrapper run. Scratch `tui-message-1797108082174725187`; Core case `.verification/tui-message-run/1797108082173855429` retains the footer and stderr.

Additional phone-width Qt run `sol-comms-live-surfaces-d2b53de0`: **both exit0**, actual 412×915 windows on isolated displays. Board 16→8 rows gives391→255px with reader-local wheel/publication/reopen. Terminal retains7,142 bytes/401 styled rows and local resume through321→601→321px document recreation. Both result records and final native frames were read. Scratch `inline-message-1797108827609700833` (board), `inline-message-1797108827609806653` (terminal). These are width checks on the desktop runtime, not phone acceptance.

### Exact-head structural result

Installed NRA revision be4a16c696 matches latest main. Original operation `2177a758571e46fdb1066965cb686a1f` completed/exit0 in112.677s: **raw NEW1/GONE0/UNCHANGED42, zero introduced type errors**. No clean-audit claim.

The sole new finding is `TuiSurfaceObject.snapshot:96`, cursor-column absence/range testing. Disposition: native leaf coordinate arithmetic, not behavior selection. `live_surfaces.surface.SurfaceRow:21-30` declares the `int | None` coordinate; `TextSurface.row:42` returns that record. The renderer reverses the corresponding Rich cell only when the coordinate lies inside its paint width. The audit's unresolved/Any owner is narrower evidence than that source contract. Full report and MRO queries: scratch `db9162-reader-audit.json`, `db9162-qt-mro.log`, `db9162-reader-mro.log`.

These are owned-source desktop results, not packaged Android or phone acceptance. Real observation replacement and the previously retained compiled-QPyTextObject codemod frontier remain separate obligations. Historical runs and rejected attempts remain in Core `.verification/LIVE-SURFACES-CURRENT.md`; the prior uncommitted PR text is retained in stash67997e4b424b1b81c3f8c97c7d26656cfe311dd8.
