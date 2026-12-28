## Provider identity and reader-local viewports

Two new modules extend the already-merged shared ANSI/history/damage/reader-scope library; no second extraction or terminal implementation.

- `SurfaceProvider[Context]` declares opening a native projection. `RecordProvider[Context, Record]` composes record reading and the existing `RecordSurface` update, leaving authority/lifetime with the supplied context.
- `SurfaceViewport` and `BoundedSurfaceViewport` own reader-local bounds and fractional scrolling. They never mutate or stop the underlying resource. Native toolkit painting and scheduling stay at consumers.
- Core5530/App2597 use these exact capabilities for terminal and retained-board messages. Actual source desktop consumers ae83469c and3cfd21f2 EXIT0, including independent readers/wheel, retirement/reopen, same-document scoped bounds and footer-last. Existing retained history/style/damage are reused unchanged.
- This is the continuation after library1 merged, on the existing branch/root. No package installation, activation, full diff-audit or phone acceptance. The separate new resume attempt5ed7e1ad fails in the App composer and reaches no width verdict; it is not counted as library acceptance.
- Detailed source/result hashes and all retained failures: Core `.verification/LIVE-SURFACES-CURRENT.md`. Required source publication joins through Menu, not a competing integration.
