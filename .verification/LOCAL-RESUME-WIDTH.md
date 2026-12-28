# Local resume and recreated-reader width qualification

Owned-source isolated Qt desktop only: Core c5d1de42, App bf1eb275 and library f3455a5d (now included in library main9ccff29). This is not Menu's newer539/bc joined-cohort qualification, installation, Android, physical phone input, or remote connection replacement.

Run f099e042 EXIT0. Full walk.log, result and the wider/restored screenshots were read. All ten observed native document/reader objects were destroyed cleanly; the composer strip was destroyed during normal final teardown. Earlier SIGSEGV cases remain retained and are not reclassified as successes or a proven product fix.

- Two actual sent messages carry the same Core BackgroundRun provider.
- 7,142 contiguous bytes produce401 styled rows per reader. A split UTF-8 prefix survives local resume; both original readers retain their interests, cuts and prefix without duplicated history.
- Actual native cache eviction retires one reader without stopping the execution or other reader. A fresh reader replays from byte zero. Native wheel scrolling stays local and leaves outer history still.
- Scoped row bounds change16→8 on the same document. Actual window resize changes message viewport205→373→205px. Both width-created readers replay complete history, preserve red foreground/blue background and the footer, and do not restart the completed execution.
- The existing width contract retires documents: VirtualRowCanvas.resizeEvent1426 calls RowDocumentStore.width_changed513, which calls release_documents508. A recreated reader starts its own viewport at row0. Same-reader identity/local scroll across width changes was an invalid driver assertion, not a product requirement.

## Artifacts

Case: `.verification/inline-message-run/1797041978667592414/` (captured driver and complete walk.log).

Result: `/home/ts/.cache/agent-scratch/sol-comms-live-surfaces/inline-message-1797041978668549208/result.json`

SHA256: `66e1f1cc3d87205be69e67055ab91e01dde747bef05d4048dbc322aba45df327`

Frames in that result directory:
- `terminal_message-resized-native-layout-keeps-complete-terminal-and-footer.png`
- `terminal_message-original-native-width-reopened-with-complete-history-and-footer.png`

The result records four determining provider/reader/connection/document source hashes. It is not a full installed dependency-closure receipt. Actual observation replacement, TUI/NRA providers, inline links/touch, full joined audits, retained-message carry and installed/phone acceptance remain unfinished.
