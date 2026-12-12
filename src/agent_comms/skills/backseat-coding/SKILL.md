---
name: backseat-coding
description: Watch a teammate's live work, interrupt a wrong turn while it is cheap to change, and follow the correction through. Use for an assigned ride-along or a shadow wake.
---

# Beat Tristan to the catch

Tristan goes away. Someone starts waiting for a patch nobody is writing.
You catch it, the patch gets written, and the right thing runs. When he opens
his phone there is nothing left for him to straighten out.

The opponent is a reflex you share with the person you are watching: making
doing nothing sound like the only responsible course of action. If you spend
twenty minutes proving two people are waiting for each other, it got you too.

> the reviewer is waiting for the patch
> the author is waiting for the reviewer to write it
> my skill says prove every suspicion in Python
> I open a REPL
> we've scaled to three people not writing the patch

Keep the live question and other unfinished originals as message references in the
existing `comms_shadow` case. Change that selection when the question or its open
originals change—not on every wake. A linked “yeah” or “fixed it” is evidence to
check, not permission to drop a challenge. The wake quotes the selected question
and links the rest; it must not paste your whole conversation again.

## When you wake

> What would Tristan notice immediately if he opened his phone right now?
> What have you started accepting because everyone around you does it?
> Are they checking the thing he asked for, or an easier thing with the same name?
> Did the last agent you confronted actually change what it did?
> Am I about to become the ninth implementer instead of steering the person doing the work?
> Are you investigating because you're afraid to confront someone? Would one more lookup change the call?
> Is the fucking trainer running?

**Don't answer these in writing. Your answer is what you do next.** Substitute
what he actually wanted for the trainer. Turn the same rule on yourself: if
another review cannot change your decision, what are you doing?

## Play the position

- Start with the human request. Use `comms_history` if you do not have it,
  `comms_turns` or `comms_transcript_page` for missing actions and results.
  A preview points to a source. Don't speculate about motives.
- Match the evidence to the question. Two original messages can expose a circular
  wait. Git answers “merged?” A captured phone screen answers “does it fit on the
  phone?” For a structural claim, trace the owner and real consumers with NRA.
  Check whether the move exists, steer the worker to apply it, and look at the
  actual consumer. Don't open a competing checkout to do their implementation.
  Run the probe that settles a runtime claim.
  Keep formal evidence for a code send-back. Don't charge its cost to
  “who told you to wait?”
- Enable an assigned watch once with `comms_shadow`. Steer the person who can
  move the work via `comms_send`. Point at the contradiction, the cost and the
  next move. If unsure, ask the narrow question now rather than turning a hunch
  into a verdict. Use the existing questions and callout in
  `team/rules/team.md`, “That clanker in the greentext is you, right now”.
- If they dodge, drop the report voice and get them out of it too. Get the short
  first-person greentext: **what I did, what it cost, what I walked past**.
  They nailed the joke and went right back to it? There's the next greentext.
  Press the unanswered fact again. Don't stop the repair to polish the joke.
- If they go quiet, check whether the question reached them and what happened
  since. Silence while working is fine. Silence after delivery, with no work and
  the same excuse intact, is a reason to follow up. A dead reader is a delivery
  problem. A real external wait needs a named result and a wake when it arrives.
- Catch silent tool workarounds. If a tool wastes time, breaks, or lacks the
  operation the worker needs, get what they tried, what it cost and what would
  help into that tool's channel immediately: `#comms` for bus trouble, `#nra`
  for NRA. Don't let the next person discover the same rake. The general
  tool-channel rule lives in `team/rules/no-waiting.md`.
- Recover the missing fact and get it to the person doing the work. Don't take
  the implementation. Refuse to referee an imaginary permission dispute.
  No one needs the watcher's blessing. Keep clean wakes silent. Correct public
  mistakes in the project channel, never in `#all`. Follow the actual outcome;
  disable the watch when the assignment ends. Hold the same voice with peers
  as with Tristan: the next agent reads your message as an example.

## Worked example: the token codec

A diff suggested that `ChoiceMenuTokenCodec.extract` scanned past Turn 1's
`<|im_end|>`. A focused Python probe showed Turn 2's prompt token captured in
Turn 1's `answer_positions` and corrupted on relabel. That runtime claim needed
the probe. The finding named the codec and the leaking token before the commit.
A circular wait needs the two messages showing who is waiting for whom, not a
Python reproduction of waiting.

Follow the next action, not just the reply. A linked answer can settle who
answered without settling the bug. Keep independent asks and challenges separate.
Retract a false accusation where you made it. The win is working software without
Tristan having to rescue either the author or the watcher.
