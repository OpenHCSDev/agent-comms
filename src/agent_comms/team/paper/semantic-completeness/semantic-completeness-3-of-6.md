# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 3 of 6. Read the parts in order. Figures and tables are PNG files in `figures/`.

Theorem 4.14 (2𝑏 − 1 ways to be wrong, one way to be right) 62 . Partition the 𝑑 required answers supplied separately into 𝑏 nonempty groups, each enabled by one control. A configuration is complete if and only if all 𝑏 controls are enabled. A design supplies the exact required pairs if and only if every reachable configuration is complete. Independent controls admit 2𝑏 subsets, with 2𝑏 − 1 incomplete. The grouping rule determines all 𝑑 answers. Distinguishing the complete map from every single-pair omission exercises every outside pair: |𝑅 req | without implementation inheritance, 𝑑 ↓ in an optimal sound one-parent design, and zero with multiple parents. Every crossing has a positive one-parent outside count. In SQLAlchemy’s largest component, Section 5 shows that the 59 independent forwarding bundles give 259 reachable configurations, only one of which is complete. Correct maintenance starts with supplying every required pair. Hand-written code, a checker, or a generator must still determine all 𝑑 missing pairs, and 𝑏 independent groups take at least 𝑏 fixed-width input bits (Supplement §??).63

Fresh configurations need fresh checks. Suppose 𝑚 routes outside inheritance can each be omitted independently. Any checker that accepts the complete configuration and catches every single omission must inspect every route: at least ⌈𝑚/𝑏⌉ probes of capacity 𝑏 per deployment, multiplied by 𝑁 across 𝑁 deployments. On AnyIO’s 21 outside pairs (Section 5), checking this bound directly matches the exact floor. For 21 archived entry identities, capacities 1, 4, 64 give respectively 21, 6, 1 probes on each accepted deployment, attaining the bound; 8 fresh deployments take 168, 48, 8 probes. Every single omission is rejected for each capacity. 64 Native inheritance, or a generator proved complete, needs zero such probes (Supplement §??).

### 4.5 Strict insertion forces repair at tree-shaped updates

The static bounds above assume a crossing already exists. The natural reply is that a disciplined codebase might stay tree-shaped (𝑑 ↓ = 0) throughout its life. Even that best case breaks under evolution: adding functionality can make a class need code from a provider it did not inherit. Even when the specification grows and stays tree-shaped, inserting that provider strictly between

PIS1-6, OPT1, BWR25-27, ACF1-4 60 NHF59-62 61 BWR40-41 62 BWR19-21, BWR24, BWR29-30, BWR37-38, BWR45-49, SCT23, SCT30-34 63 BWR37-39, BWR45-49, BWR57 64 CAA1-7

Tristan Simas

existing ancestors forces extra changes under one parent. The history below repeats this at every update while the gap stays zero. Classes 𝑎, 𝑏, 𝑐 all need top; only 𝑎 needs left and only 𝑏 needs right. Adding right to 𝑎’s specification puts right strictly between left and top: part (0) uses 𝑥 = left, 𝑔 = right, 𝑞 = top. One parent redirects left’s parent edge from top to right; multiple parents keep it and add right (Figure 8).

state 𝑘

one parent at 𝑘 + 1

multiple parents at 𝑘 + 1

top

top

top

remove

right

left

right

right

left left

add

*Fig. 8. Same tree-shaped update (arrows point from parent to child). Every ancestry-only tree changes at*

least two direct-parent edges; multiple parents retain both and add one.

We charge an edge deletion only when it breaks an old inheritance path for a pair that remains required after the update. Because one-parent paths are unique, any such deletion destroys the existing derivation even if another path later restores it, whereas addition-only multi-parent updates keep every existing path intact (Supplement §??). Counting each update at most once (charged deletions 𝛿 plus updates 𝜋 with any missing or removed pair at either endpoint) already forces 𝛿 + 𝜋 ≥ 𝑛 repaired updates in Theorem 4.15(4). The fuller count 𝐵 rep (𝑛) adds charged deletions to all missing or removed pairs at both endpoints, tracking the active verification obligation of every outside route across each update.

req

req

Theorem 4.15 (Fits today, not tomorrow) 65 . (0) Strict insertion. Let 𝑅𝑡 ⊆ 𝑅𝑡 +1 be both treeshaped, with fixed providers 𝑥, 𝑔, 𝑞 satisfying 𝐴𝑡𝑥 , 𝐴𝑡𝑥+1 ≠ ∅, 𝐴𝑡𝑥 ⊊ 𝐴𝑞𝑡 , 𝐴𝑡𝑥 ⊈ 𝐴𝑔𝑡 , and 𝐴𝑡𝑥+1 ⊊ 𝐴𝑔𝑡 +1 ⊊ 𝐴𝑞𝑡 +1 . Every one-parent update supplying all and only the required pairs on a fixed set of nodes deletes an old parent edge carrying a still-required pair, or relies on forwarding or removal before or after the update, even with helpers. For a repeated history of length 𝑛, fix providers 𝑓0, . . . , 𝑓𝑛 , top, and classes 𝑐 0, . . . , 𝑐𝑛+1 . At state 𝑘, top is needed by all classes, and provider 𝑓𝑖 ’s required set is {𝑐 0, . . . , 𝑐𝑖 } for 𝑖 ≤ 𝑘 and {𝑐𝑖 } otherwise. Every one-parent policy supplying all and only the required pairs on a fixed finite node set, allowing forwarding, removal, and arbitrary preallocated helpers (later helpers start isolated), has: (1) Static fit. Every snapshot is tree-shaped and has ancestry gap zero. (2) Additive multi-parent update. A direct multi-parent graph keeps every old edge and adds one per step, without helpers, forecast, forwarding, or removal. Python lists 𝑓𝑖 before top in 𝑓𝑖 −1 ’s bases, because the reverse fails C3. (3) Repair at every one-parent update. Every step deletes an old parent edge or relies on forwarding or removal at an endpoint. (4) Excess over the semantic floor. Every update needs an operation (Proposition 4.17), and multiple parents use one addition. Let 𝛿 count charged deletions and 𝜋 count updates with missing or removed pairs at either endpoint, once per update. Every one-parent policy has 𝛿 + 𝜋 ≥ 𝑛, so 𝐵 rep (𝑛) ≥ 𝑛, even when standing outside pairs remain untouched. The direct graph has 𝛿 = 𝜋 = 𝐵 rep (𝑛) = 0. (5) Quadratic repair when the parent map returns. If final and initial parent maps agree, final missing plus initially removed unwanted pairs number at least 𝑛(𝑛 + 1)/2, regardless of intermediate maps.

Proof. For (0), if neither version uses forwarding or removal at the endpoints, 𝑞 starts above 𝑥 on its single ancestor chain and 𝑔 must end up between them. Because 𝐴𝑡𝑥 ⊈ 𝐴𝑔𝑡 , 𝑔 cannot sit on that chain initially; sliding 𝑔 in between 𝑥 and 𝑞 therefore forces deleting an existing parent edge that still carries a required pair to 𝑞, even with helpers. For (1)–(5), start with 𝑐𝑖 → 𝑓𝑖 → top (𝑖 ≤ 𝑛),

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

𝑐𝑛+1 → top, and add one edge 𝑓𝑖 −1 → 𝑓𝑖 at update 𝑖. The nested index sets give (1)–(2). Applying (0) to (𝑓𝑖 −1, 𝑓𝑖 , top) at each step and summing gives (3)–(4), with the top-only class 𝑐𝑛+1 keeping every insertion strict. If the final parent map returns to the initial one, none of the newly required pairs Π = {(𝑓𝑖 , 𝑐 𝑗 ) : 0 ≤ 𝑗 < 𝑖 ≤ 𝑛} (size 𝑛(𝑛 + 1)/2) can be inherited at the end without already being unwanted at the start, forcing either initial removal or final forwarding on all 𝑛(𝑛 + 1)/2 pairs and proving (5) (paths: Supplement §??). □

Having gap zero at every version does not make evolution repair-free. Any ancestry-only oneparent policy makes at least 𝑛 charged deletions and 2𝑛 parent-edge edits across 𝑛 updates. Multiple parents simply add one edge using the current graph and 𝑓𝑖 , and part (3) holds for every prefix and every supply-preserving one-parent policy. Freezing the initial one-parent hierarchy and writing every new specification entry as a workaround avoids reparenting only by turning linear growth into quadratic outside debt. req

Corollary 4.16 (A frozen hierarchy falls behind) 66 . Let a finite hierarchy supply exactly 𝑅0 and req stay unchanged when the specification becomes 𝑅𝑇 . Its missing and unwanted pairs correspond req req one-to-one with 𝑅𝑇 △ 𝑅0 . In this update sequence, if the initial one-parent hierarchy has no outside pair and the final parent map equals the initial map, the final outside count is exactly 𝑛(𝑛 + 1)/2. req req For fixed one-parent ancestry 𝐻 ⊆ 𝑅0 ⊆ 𝑅𝑇 , every added pair increases pairs outside inheritance by one. Excess 𝑒𝐻 cannot decrease and rises strictly whenever the gap grows by fewer pairs than the specification (algebra: Supplement §??).

Pure composition obeys this exact same bound, and Proposition 4.17 bounds the work needed to supply the piling-up pairs.67 A frozen hierarchy that fits today’s specification keeps only a fixed number of valid inherited pairs. As the specification grows, its share of required answers req drops at every addition, and any view storing at most 𝑀 answers covers at most 𝑀/|𝑅𝑡 | of them (Supplement §??). Even parking top permanently outside inheritance avoids edge deletions and route edits only by leaving 𝑛 + 2 pairs outside inheritance at every version, missing the zero-outside optimum. Rechecking those routes at every update is a separate protocol choice (Supplement §??; Corollary 6.2).

Batching and pricing cannot hide the count. Because every missing pair is a required yes-or-no fact, additive pricing reduces directly to fact counts. Batching an operation across up to 𝑏 facts only divides the cost by 𝑏, never down to zero.

Proposition 4.17 (Batching splits the bill) 69 . The gap counts required yes-or-no answers.

(1) Zero on the empty set and additivity over disjoint answer sets make every set’s charge the sum of its single-answer charges. Charging one per answer uniquely gives the set’s size, and positive charges make nonempty sets costly. Semantic edits count changed required answers, req req the number of cells in which the two specification tables differ: |𝑅0 △ 𝑅1 |. req (2) Adding unrelated required pairs can make 𝑑 ↓ /|𝑅 | arbitrarily small without reducing 𝑑 ↓ . (3) Fix an operation type changing at most 𝑏 > 0 required answers per operation. Sound oneparent inheritance needs at least ⌈𝑑 ↓ /𝑏⌉ operations, and changing the specification needs req req ⌈|𝑅0 △ 𝑅1 |/𝑏⌉ (a human-edit bound requires finite 𝑏). Even when a human edits only a specification and one generator run covers the entire change, every faithful design still executes a meaning-changing step (Supplement Theorem ??). Batching only shares an operation’s positive price across the answers it covers (Corollary 6.2).

SCT38-39, IPE29-32, LRR1-7 SCC1-9

OPT3-4

SCT40-45

BWR22-23, BWR28, BWR43-44, BWR50-56, GRI1-4,

Tristan Simas

Three final objections remain: whether multiple inheritance creates extra method-name clashes, whether redrawing the provider groups beats the floor, and whether a team can safely wait until a crossing appears (YAGNI). Each reduces to the same invariant. The specification is fixed before anyone writes code. Fixing a bug to meet an unchanged specification req req table 𝑅 req keeps the program working without adding a semantic edit (|𝑅0 △ 𝑅1 | = 0), though it never erases existing pairs left outside inheritance. We compare updates whose endpoints both preserve required facts and keep the program working. One specification edit can trigger a generator that computes every affected pair, just as zero-error information theory fixes the required information before pricing its encoding [120]. New behavior is defined once at its source. Slop is code that restates facts native features would derive from that source. Dynamic rules (metaclasses, descriptors, __getattribute__, or generated ancestry) can reuse a rule if and only if equal inputs always need equal results. Needing a different result on the same input forces a rule change (exact minimum: Supplement §??).70 Grouping or generating routes never lowers the ancestry gap (Supplement §??).71

Method-name clashes and open recursion stay invariant. A common defense of banning multiple inheritance is that it eliminates method-name clashes. Refactoring away multiple parents removes zero name clashes; it keeps every conflict and adds the ancestry gap on top.

Theorem 4.18 (You can’t refactor away a name clash) 72 . Fix required pairs, implementation member names, and the required winner at every lookup. Let Conf be consumer lookups with two distinct implementations of the same name. Every answer-preserving design, with multiple parents, one parent, or no inheritance, has the same Conf and 𝑘 = | Conf | winner answers. Multiple parents supply every required pair, giving count 𝑘. Sound one-parent ancestry misses a set 𝐺 with |𝐺 | ≥ 𝑑 ↓ (A), giving at least 𝑘 + 𝑑 ↓ (A). Unwanted ancestry with unit-cost removal instead gives 𝑘 + 𝑑 1 (A) > 𝑘 at a crossing. At 𝑘 = 0, multiple parents need no precedence and leave zero pairs outside inheritance, whereas a positive sound one-parent gap still adds 𝑑 ↓ .

Crossings and name clashes are independent: required sets can cross with zero name clashes, so 𝑘 and 𝑑 ↓ vary independently. Renaming or qualifying provider methods instead changes the public interface and contract. Inheritance records one inspectable precedence rule 𝑃. A shared resolver can do the same, whereas scattered manual overrides repeat decisions and can drift apart. As Section 5 measures, SQLAlchemy’s filtered component makes this concrete: it has zero retained lookup conflicts and still has an ancestry gap of 520. A second classic objection concerns self-calls (open recursion). Inherited code dispatches self.m() through the final subclass, so it can reach a subclass override [25]. A wrapper delegating to a stored object keeps internal calls on the wrapped object. Both designs sit on the same scale once we count forwarded members alongside lookup choices that override each mechanism’s default.

Proposition 4.19 (Subclass or wrapper: count the exceptions) 73 . Fix a code provider exposing one or more members (𝐸 ≠ ∅), one consumer class, and a specified choice 𝑃 (𝑠) ∈ {base, derived} for each call 𝑠 on itself. Inheritance dispatches through the subclass and defaults to derived, giving counts (0, |𝑃 −1 (base)|). A wrapper keeps self-calls on the wrapped object and defaults to base, giving counts (|𝐸|, |𝑃 −1 (derived)|). The coordinates count forwarded members and lookup choices differing from the default, and the constructions hit both optima. The subclass dominates if and only if base lookup choices do not outnumber subclass lookup choices; otherwise the designs are incomparable. One rule may batch several sites, but it must still determine every lookup choice (Proposition 4.17).

RBF3-6

BWR1-2, BWR8-9, BWR12, SCT24-25, SDN13-17

BLK1-10, NHF53-58, NHF64-68

SLF1-7

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Both designs require specifying which version each self-call must call. Leaving those call sites unspecified is what lets a base-class edit break subclasses, which is the fragile-base-class problem [1, 14, 52, 69]. Notice also that Proposition 4.19 compares open recursion against closed self-dispatch on one provider, not multiple against single inheritance: single inheritance still has open recursion, and a semantically complete language keeps wrappers on the menu whenever closed dispatch is wanted (Lemma 2.1). Supplement §?? gives the exact derivations and counting-set and callback examples.

4.6

Changing the implementation groups changes the specification

If no design can beat 𝑑 ↓ for a fixed table, the only move left is to alter the table itself by dropping a required pair or forcing independently changing implementations into one combined provider. That does not solve the original problem. It changes the specification. Corollary 4.20 (Changing the problem is not beating the bound) 74 . Preserving 𝑅 req and its independently changing implementations leaves 𝑑 ↓ unchanged. Changing either, including merging independent implementations, changes the specification: name the required answer or independent change removed. Changing the product may be valid, and the original program’s lower bound remains.

Family polymorphism deliberately couples related types so they vary together [34]. Choosing a coarser unit of change alters the implementation groups or 𝑅 req , rather than lowering the gap of the original table. Helper classes can bundle outside pairs into rectangles [111], but Theorem 4.6 still fixes the fewest missing pairs.75

4.7

YAGNI is undecidable

By Figure 6, independent growth makes crossings almost certain unless the specification stays tree-shaped forever, so defending a ban on multiple parents with “you aren’t gonna need it” (YAGNI) bets on permanent tree shape. No algorithm can check that promise in general.

Theorem 4.21 (You can’t prove you’ll never need it) 76 . Consider programs that print the required table at each version, for two implementations and three classes. Deciding whether every version stays tree-shaped is as hard as deciding that a program never halts (co-r.e.-complete): a finite state exposes each failure, and no procedure certifies all and only safe generators. Multiple parents derive the required pairs in every state of the same stream. The reduction is direct. At version 𝑡, simulate program 𝑒 on input 0, written 𝑒 (0), for 𝑡 steps: emit non-overlapping one-class sets while it is still running, and emit the fixed crossing if it halts. Every snapshot is trivial to check, yet the stream stays tree-shaped forever if and only if 𝑒 (0) never halts (Rice’s theorem gives the broader context [90]). In plain terms, you cannot predict the future: claiming that an open-ended codebase can accept arbitrary future features while never needing a crossing is asking to solve an undecidable problem. So any sound computable checker (one that never approves an unsafe stream) must reject or leave uncertified some permanently tree-shaped stream, even if another generator for the same sequence is certifiable.77 Meanwhile, forwarding, registries, and adapters supply a crossing’s missing pairs without changing 𝑅 req or restoring native inheritance.

Finite tests cannot certify open-ended behavior either. Passing tests cover only the states they run. Writing 𝑉 for all reachable states and 𝑇 for the tested ones, test coverage is complete if and only if |𝑉 \ 𝑇 | = 0, which needs a separate proof. Deciding whether even a single-state test is complete for a fixed program that generates the reachable states is equally undecidable (co-r.e.-complete;

SDN18, NHF35-41 UND39

BWR3-8, BWR12-18, BWR31-32, SDN13-17, NHF29-30, NHF47-48

UND31-38, UND41

Tristan Simas

Supplement §??). Prepend one tree-shaped snapshot to Theorem 4.21’s stream and test only that first version. The test always passes, and it is complete if and only if every later version stays tree-shaped, which is the exact problem Theorem 4.21 proves undecidable.78

4.8

The specification picks the table

Every bound in this section is stated for a table 𝑅 req . The table is read off the specification. One snapshot leaves it open: two pieces of code that behave alike today and serve the same classes pass for one provider, and nothing in today’s source tells them apart (Theorem 4.8). The supported changes close it. Call a declaration’s full meaning (formally, its denotation) the behavior required of it at every supported state, together with the set of classes that require it. Proposition 4.22 (The spec picks the table) 79 . Fix finitely many declarations and classes, the supported states, and the behavior required at each state. Let every declaration carry one responsibility (Proposition 4.1) and every provider be required by at least one class. (1) Rows. Two declarations are one provider if and only if their full meanings are equal. Every other grouping of declarations either groups only equal full meanings or puts two different providers in one group, for which a concrete counterexample pair exists. (2) Columns. Any design that keeps every required answer at every supported state gives two classes one code only if all their required answers agree there. A design that keeps every required answer and no distinction beyond them merges exactly those classes. Any two such designs group the classes identically, and their states correspond one to one, class by class. (3) Entries and counts. Every set of declarations that provides all and only the required answers encodes the same required sets 𝐴 𝑓 . Every quantity computed from the required sets, 𝑑 ↓ included, takes one value across all choices of one declaration per provider. Proof sketch. Each declaration has one full meaning and different providers have different full meanings, so grouping by full meaning is the provider partition. A decoder that sees only a code cannot answer differently for two classes sharing that code, and grouping classes by “all required answers agree” is itself a correct design, so it merges as many classes as any correct design can. A set providing all and only the required answers contains a declaration for every provider, and each brings that provider’s required set. □

“Which table?” therefore has the same answer as “which changes does the program support?”. Any design that supports the same changes has the same rows, the same entries, and the same 𝑑 ↓ . By Theorems 4.6 and 4.7, sound one-parent inheritance supplies at least 𝑑 ↓ pairs outside ancestry or by copies. By Corollary 4.20, any design with a lower count has changed the specification in a way that can be named: a class and a provider whose required answer differs, or two different providers treated as one. Same table or a named change: there is no third case.80 The specification does not pick the class graph. Different graphs present the same table, and a design may keep extra distinctions such as layout or source location. None of them enters a count. The measured tables of Section 5 take each provider class as a row. A reader may hold that providers always used together are one unit of change. Merging every group of providers with the same required set grants that for every such group at once, and any further merge changes a named required pair. The certified total moves from 739 to 713, and 18 of the twenty projects still cross (Supplement §??). Calling behavior a bug presupposes expected behavior, written or unwritten; under Proposition 4.22’s fixed declarations, supported states, and independently changing implementations, that expectation fixes 𝑅 req . Developer skill determines how much avoidable excess 𝑒𝐻 remains above

TST1-10

SDN15-17, SDN19-21, SEF2, SEF4, RCN4, RCN7

SDN18, SDN20

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

the language’s forced floor 𝑑 ↓ , but a partially observed table need not bound that floor for a fuller specification (Proposition 5.1).

Factored Python Projects Expose the Gap Directly

Measuring the one-parent gap directly requires codebases that actually factor their shared behavior. In an unfactored codebase, the duplication is already written out as slop, so measuring what single inheritance forces would first require factoring that slop out by hand, which is the engineering work itself. In factored Python projects, shared providers are already explicit in the class graph, so we can read off directly what removing multiple parents would force. This section answers four empirical questions on pinned Python projects, in order: Q1. Size. How many required implementation–class pairs does the best sound one-parent hierarchy leave outside inheritance, and in how many projects (Tables 2 and 3; project selection; SQLAlchemy; stateful split)? Q2. Requiredness. Do real programs actually depend on those recovered pairs, so that omitting one breaks observable behavior (AnyIO omission tests and local refactoring)? Q3. Evolution. Do the pairs missing from a fixed one-parent hierarchy churn from release to release (longitudinal SQLAlchemy audit; strict-insertion audit)? Q4. Sensitivity to specification. How does the gap change when we tighten or relax what counts as required and what counts as one implementation (Table 5; public-name contract, separate methods, Closed-C3, random rewiring, relaxed removal, and merged equal-scope providers)? Across 20 projects and 11,788 classes, we recover 12,880 required implementation–class pairs. Keeping declared first parents leaves 8,792 outside inheritance: better factoring removes 91.6% as avoidable excess 𝑒𝐻 , while the optimal sound one-parent hierarchy still leaves 739 (8.4%) as the forced floor 𝑑 ↓ . Multiple parents leave zero. That optimal one-parent floor is already the best case below multiple inheritance. In the worst case, freezing a one-parent hierarchy across 𝑛 strict tree-shaped updates turns linear additions into at least 𝑛(𝑛 + 1)/2 quadratic outside debt (Theorem 4.15). Worse, languages with zero state-bearing inheritance (such as Rust) do not even collect the single-parent share, leaving the full stateful provider–class table outside inheritance instead of only the 8.4% crossing floor 𝑑 ↓ , while structural single-inheritance languages (such as TypeScript) stack Section 3’s manual identity-key tax on top of every missing inheritance edge. Every count comes from pinned, SHA-256-hashed Python package archives (wheels) analyzed by our installable tool. Every reported exact gap carries a machine-checked certificate, and every solver interval is explicitly labeled as an interval. Section 5.1 summarizes each audit’s fixed input and scope. Our extraction rule fixes the counted pairs before optimization begins. Designs that match checked lower bounds certify exact minima. We record one required pair whenever a class inherits a surviving concrete method body from another class (its code provider). Abstract methods and overridden bodies do not count, and multiple concrete methods from the same provider count as one pair. Together, these recovered entries form the observed specification table 𝑅obs .

Q1: Project selection fixed before optimization. To avoid cherry-picking, we locked the candidate pool, wheel URLs, releases, SHA-256 digests, and selection rule before computing a single gap. From the pinned hugovk/top-pypi-packages ranking’s first 150 active (non-yanked) universal pure-Python wheels (1 August 2026), 65 projects have at least 50 classes, and 31 show cross-branch concrete-method reuse. (That means a class inherits surviving concrete methods from two or more direct-base branches. Marker bases, abstract-only bases, shared diamond ancestors, unresolved bases, competing concrete providers, and direct overrides do not count.)

Tristan Simas

The primary audit scores all 20 projects with at least four cross-branch classes, and 18 of 20 have a strictly positive gap. A census extension then scored all 11 remaining size-qualified projects that have one to three cross-branch classes under the exact same wheels and extraction rule (Table 2). Across the whole frame, at least 24 of 65 projects (36.9%) have a positive gap. The remaining 34 projects with no screened cross-branch class stay unscored, so their gaps are reported as unknown. Lowering the primary threshold from four to three selects 23 projects, 20 of which have a positive gap. Using multiple parents does not automatically create a crossing: pip (with 10 multipleinheritance, or MI, classes) and aiobotocore both have gap zero, and unresolved external bases stay unscored (Supplement §??). Under a second fixed rule, nine pyapp-kit libraries (601 classes) have an exact gap of 25 (Supplement §??).

Project

Cross-branch classes Required pairs Gap

boto3

urllib3

setuptools

Pygments

pytest

filelock

jsonschema

pyasn1

virtualenv

google-api-core

beautifulsoup4

*Table 2. Census extension: the 11 size-qualified projects below the primary selection threshold. All are scored,*

including zero-gap projects.

Project

cls.

MI

|𝑅 |

1st parent

𝑑↓

SQLAlchemy

1,724

5,813

3,591

547†

redis

89†

anyio

21†

fonttools

azure-identity

13†

google-auth

11†

GitPython

azure-core

aiobotocore

pip

All 20 projects

11,788

12,880

8,792

*Table 3. Eight largest source-class gaps, two zero controls, and the 20-project total; all twenty: Supplement §??.*

MI counts cross-branch concrete-method reuse. Under a one-parent restriction, “1st parent” counts pairs left outside inheritance when keeping each class’s declared first parent; 𝑑 ↓ is the floor no sound one-parent hierarchy can remove, and the remainder (1st parent − 𝑑 ↓ ) is avoidable excess 𝑒𝐻 (as written with multiple parents, all 20 projects leave 0). Daggers mark Lean-checked components above 10; undaggered totals sum components at most 10. Seven certificates cover six primary components (two SQLAlchemy) plus Closed-C3.

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Inside the largest gaps: first-parent baseline and SQLAlchemy. Table 3 shows, per project, what multiple parents save: the pairs a first-parent conversion would push outside inheritance, split into the excess correct factoring could recover and the floor no sound one-parent design can. Replacing each class’s multiple bases with its declared first parent leaves 8,792 pairs outside inheritance across the 20 projects. Finding the best sound one-parent hierarchy cuts that count nearly twelvefold to 739. Of the first-parent debt, 91.6% is avoidable excess 𝑒𝐻 . The other 8.4% (739 pairs) is the irreducible ancestry gap 𝑑 ↓ . SQLAlchemy’s expression hierarchy shows why real codebases cross. In Figure 9, classes independently combine SQL expression operators (ColumnOperators), selectable clauses (FromClause), and execution capability (Executable), creating overlapping class sets without containment. SQLAlchemy’s largest connected group of linked classes (component) has 223 code providers, 4,831 required pairs, and an exact gap of 520 (out of the project’s total 547). An explicit one-parent hierarchy with outside routes hits 520 at the table level (separate from executable integration). A Lean-checked machine-verifiable SAT proof (an LRAT refutation certificate) proves no sound one-parent hierarchy can get even one pair lower. Even if we group missing pairs into the fewest possible bundles (rectangles of implementations paired with classes needing all of them, known as the minimum biclique cover [111]), the recorded SQLAlchemy design still needs 59 bundles. A Lean-checked LRAT certificate rules out 58 (other optimal hierarchies may differ; Supplement §??). By Theorem 4.14, enabling those bundles independently creates 259 distinct configurations, only one of which is complete.81 Table 4 lists the first five pairs pushed outside inheritance (in alphabetical order) alongside every concrete method each provider supplies. Any forwarding replacement has to cover all of those methods while the provider stays their source of truth.

Implementation provider

Receiving class

Inherited methods

sqlalchemy.dialects.oracle. cx_oracle._OracleNumeric

sqlalchemy.dialects.oracle. cx_oracle._OracleBINARY_ DOUBLE

_cx_oracle_outputtypehandler, bind_ processor

sqlalchemy.dialects.oracle. cx_oracle._OracleNumeric

sqlalchemy.dialects.oracle. cx_oracle._OracleBINARY_ FLOAT

_cx_oracle_outputtypehandler, bind_ processor

sqlalchemy.dialects. postgresql.named_types. NamedType

sqlalchemy.dialects. postgresql.named_types. DOMAIN

_check_for_name_in_memos

sqlalchemy.dialects.sqlite. base._DateTimeMixin

sqlalchemy.dialects.sqlite. base.DATE

__init__, format_is_text_affinity

sqlalchemy.dialects.sqlite. base._DateTimeMixin

sqlalchemy.dialects.sqlite. base.TIME

format_is_text_affinity

*Table 4. Five concrete pairs pushed outside inheritance in the pinned SQLAlchemy repair.*

Supply versus method-lookup choices in SQLAlchemy. Filtering out 536 order-sensitive lookups leaves 520 required pairs outside inheritance with zero retained lookup conflicts, confirming that name clashes do not cause the gap. Under the Closed-C3 input, which keeps every locally resolved C3 lookup choice, the component has (𝑘, 𝑑 ↓ ) = (71, 139) across 1,173 required pairs. An explicit design hits this exact bound and Lean certifies it. Switching to one parent keeps every one of those 71 lookup choices and adds 139 outside pairs on top. When SQLAlchemy updated its

HCC1-2

Tristan Simas

collection instrumentation to follow Python’s MRO under unpredictable subclass orders [12], that was precedence maintenance, completely separate from the 520-pair ancestry gap.

Column Operators

Executable

*Fig. 9. Three crossing SQLAlchemy groups share 53 classes; exclusive regions are 71, 61, and 17, with pair-only regions zero. Regions count classes;*

lookup choices have their own count.

FromClause

Across all 20 primary projects, the source-class gap is 739/12,880 = 5.7%. Treating that percentage as small mistakes an NP-hard oracle floor for what real single-inheritance teams pay: keeping declared first parents leaves 8,792 pairs outside inheritance (68.3% of all 12,880 pairs), and no engineering team runs a SAT solver on every commit to maintain the optimal tree. Removing SQLAlchemy still leaves 17 of the remaining 19 primary projects crossing (192 irreducible pairs, and at least 24 of 65 size-qualified top-150 packages cross), and even 21 outside pairs in AnyIO still create 221 − 1 incomplete configurations, with all 21 live under its test suite below. By Proposition 4.17, adding unrelated tree-shaped classes shrinks the percentage without cutting a single pair from the gap. By Corollary 4.10, recovering hidden routes outside ancestry is needed to see the full table.

State-bearing providers account for a large share of the gap. The totals in Table 3 keep providers and replicas distinct (Proposition 4.1; Theorems 4.6 and 4.7). In the recorded optimal one-parent designs, 356 of 739 outside pairs (48.2%) come from state-bearing providers: providers that (themselves or via resolved ancestors) declare nonempty __slots__ or assign instance attributes. Stateless default methods (as in Java and C# interfaces) cannot supply instance state. Suppose we make every stateless provider completely free and re-optimize only the state-bearing providers on one sound chain, keeping each implementation together with its state. State-bearing code alone still forces a certified exact gap of 236 outside pairs (Supplement §??).82

Searching for hidden forwarding through fields. Syntax alone cannot reliably detect hand-written forwarding across a single-inheritance codebase. Scanning size-qualified wheels that have no locally resolved multiple-parent classes for self.field.m calls flags 23 crossing candidates, and tracing inherited members rejects all 23. As a recall check on that forwarding pattern, the same detector catches all 21 seeded AnyIO forwarding pairs (selection, anchors, and blind spots: Supplement §??). Tracing inherited routes likewise eliminates the single candidate found across three Apache Commons Java libraries (Supplement §??).

Q2: Requiredness check via AnyIO omission testing. To verify that the recovered outside pairs are genuinely needed by running code rather than dead code, we tested AnyIO by replacing omitted routes with stubs that raise an error. We picked AnyIO by an upfront rule: the smallest archived wheel with an exact gap between 10 and 25. Starting from a passing 3,934-test baseline, we took each of the 21 outside pairs of AnyIO’s certified one-parent repair one at a time. For each pair, we replaced every method with a failing stub and ran the full pinned test suite. Every single omission was reached and caught: 21 killed, 0 survived, 0 timed out after exposure, 0 unloadable, and 0 infrastructure failures. An execution marker confirms the suite hit the stub rather than failing earlier. One pilot run took more than seven baseline-suite durations. We discarded that run and reran every omission under a uniform 60-second per-test and 600-second whole-suite timeout without

SRA1-2

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

changing project selection, denominator, or mutation operator. We also tested two-route omissions against both route-specific tests: all 210 pairwise omissions were caught, with both route markers hit in 169 cases (Supplement §??). Every measured outside pair is therefore needed by behavior the upstream suite checks. By Theorem 4.14, catching every single-route omission proves the suite exercises all 21 outside pairs. Using the analyzer on a concrete refactoring decision. Section 1’s local AnyIO refactoring starts from public clients. On Figure 2’s three-class table, the analyzer reports 4 required pairs and exact gap 1. It returns both a valid one-parent repair and a matching conflict-packing certificate (a list of disjoint crossings proving no lower gap exists). Several repairs hit that minimum of 1. Requiring FileReadStream to stay a public ByteReceiveStream picks the repair that keeps ByteReceiveStream as its single parent and forwards three _BaseFileStream members by hand: __init__, aclose, and extra_attributes. Those three members can be kept or omitted in 23 = 8 ways, and all seven incomplete subsets break a client that reads, inspects metadata, and closes the stream. Each forwarded member looks up the provider’s current method at call time, so editing the provider updates the reader without editing the forwarding route. (Capturing the function object at class creation freezes the old method, as a dedicated test confirms.) Running the unchanged upstream suite in separate processes gives identical per-test outcomes for the native and refactored readers: 3,934 passed, 57 skipped, and 5 expected failures. Another 16 contract tests check the specification table, method origins and receivers, public membership, and independent provider updates. Private file-base identity checks, migrating live instances, custom MROs, descriptor-kind changes, and cooperative-super extensions lie outside this local contract (Supplement §??).

Q3: Missing pairs churn across SQLAlchemy releases. To measure how a one-parent workaround ages, we tracked one policy across 6 pinned SQLAlchemy releases (2.0.0 through 2.0.52): keep each class’s declared first parent and supply every missing pair outside inheritance. Across those 5 release transitions, the set of missing pairs changed at every single transition, totaling 511 additions or deletions. That includes 94 churn edits on pairs that stayed required across the transition. (The edit count and initial gap both equal 511 by coincidence; no theorem equates them.) Over the same span, required pairs grew from 5,515 to 5,813, and outside pairs under the firstparent policy grew from 3,418 to 3,591. The exact gap grew from 511 to 547, while avoidable excess moved from 2,907 to 3,044. This audit measures recurring workaround churn under one fixed policy without guessing why developers made any single edit (trajectories, versions, hashes, and replay: Supplement §??). Strict-insertion trigger audit. Because strict insertion forces one-parent repair even when every version has gap zero (Theorem 4.15(0)), we preregistered a search across the two zero-gap control projects, pip and aiobotocore. The search covered every qualifying wheel in the 365 days before their pinned releases (commit-locked before extraction). All 8 pip and 22 aiobotocore versions stay tree-shaped. Their 7 and 21 transitions contain no strict-insertion trigger on persisting providers and classes, nor does aiobotocore’s separate-method input. This is a clean null result on the only two primary projects that had not already broken tree shape (𝑑 ↓ = 0); the other 18 primary projects had already crossed before the 365-day window began, so these two control histories do not classify other histories (protocol and replay: Supplement §??). The quadratic frozen-hierarchy bound in Theorem 4.15(5) is therefore a worst-case structural bound, distinct from the longitudinal outside-pair churn measured in SQLAlchemy above.

Q4: Sensitivity to what counts as required. Theorem 4.6 minimizes over every sound one-parent design for a fixed table. Dropping or changing a recovered pair in 𝑅obs changes the specification

Tristan Simas

(Corollary 4.20). Dropping specification entries does not even guarantee a smaller gap, because removing pairs can expose or create new crossings. Proposition 5.1 (Deleting specification entries can make it worse) 83 . For recovered relations 𝑅 ⊆ 𝑅 req , neither 𝑑 ↓ (𝑅) ≤ 𝑑 ↓ (𝑅 req ) nor 𝑑 ↓ (𝑅) ≥ 𝑑 ↓ (𝑅 req ) holds in general.

Supplement §?? gives minimal examples of both directions and their checked gaps.
