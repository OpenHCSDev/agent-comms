# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 3 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

required pair, giving count 𝑘. Sound one-parent ancestry misses a set 𝐺 with |𝐺 | ≥ 𝑑 ↓ (A), giving at least 𝑘 + 𝑑 ↓ (A). Unwanted ancestry with unit-cost removal instead gives 𝑘 + 𝑑 1 (A) > 𝑘 at a crossing. At 𝑘 = 0, multiple parents need no precedence and leave zero answers outside; a positive sound one-parent gap still adds 𝑑 ↓ .

Crossings and name clashes are independent: required sets can cross with zero name clashes, so 𝑘 and 𝑑 ↓ vary independently (renaming or qualifying provider methods changes the public interface and contract). Inheritance records one inspectable precedence rule 𝑃; a shared resolver can do the same, whereas scattered manual overrides repeat decisions and can drift apart. SQLAlchemy’s filtered component makes this concrete: it has zero retained lookup conflicts and still has an ancestry gap of 520 (Section 5). A second classic objection concerns self-calls (open recursion). Inherited code dispatches self.m() through the final subclass, so it can reach a subclass override [19]. A wrapper delegating to a stored object keeps internal calls on the wrapped object. The next proposition puts both designs side by side on the same scale.

Proposition 4.18 (Subclass or wrapper: count the exceptions) 72 . Fix a code provider exposing nonempty member set 𝐸, one consumer class, and a specified choice 𝑃 (𝑠) ∈ {base, derived} for each call 𝑠 on itself. Inheritance dispatches through the subclass and defaults to derived, giving counts (0, |𝑃 −1 (base)|); a wrapper keeps self-calls on the wrapped object and defaults to base, giving counts (|𝐸|, |𝑃 −1 (derived)|). The coordinates count forwarded members and lookup choices differing from the default; the constructions achieve both optima. The subclass dominates exactly when base lookup choices do not outnumber subclass lookup choices; otherwise the designs are incomparable. One rule may batch several sites but must still determine every lookup choice (Proposition 4.16). Both designs require specifying which version each self-call must call. Leaving those call sites unspecified is what lets a base-class edit break subclasses, which is the fragile-base-class problem [1, 12, 43, 58] (exact derivations and counting-set/callback examples: Supplement §8).

4.6

Changing the implementation groups changes the specification

If no design can beat 𝑑 ↓ for a fixed table, the only move left is to alter the table itself by dropping a required pair or forcing independently changing implementations into one combined provider. That does not solve the original problem; it changes the specification. Corollary 4.19 (Changing the problem is not beating the bound) 73 . Preserving 𝑅 req and its independently changing implementations leaves 𝑑 ↓ unchanged. Changing either, including merging independent implementations, changes the specification: name the required answer or independent change removed. Changing the product may be valid; the original program’s lower bound remains.

Family polymorphism deliberately couples related types so they vary together [27]: choosing a coarser unit of change alters the implementation groups or 𝑅 req , rather than lowering the gap of the original table. Helper classes can bundle outside pairs into rectangles [97], but Theorem 4.6 still fixes the fewest missing pairs.74

4.7

YAGNI is undecidable

Figure 6 proved that when classes are drawn independently and all three crossing regions have positive probability, a crossing arrives with probability approaching one as the codebase grows. Defending a ban on multiple parents with “you aren’t gonna need it” (YAGNI) therefore claims that the program’s requirements will stay tree-shaped at every future version. The next theorem proves no algorithm can check that promise in general.

SLF1-7

SDN18, NHF35-41

BWR3-8, BWR12-18, BWR31-32, SDN13-17, NHF29-30, NHF47-48

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Theorem 4.20 (YAGNI is undecidable) 75 . In a fixed computable two-implementation, three-class requirement-stream language, permanent tree shape is as hard as deciding that a program never halts (co-r.e.-complete): a finite state witnesses each failure, but no procedure certifies exactly all safe generators. Multiple parents derive the required pairs in every state of the same stream.

The reduction is direct: at version 𝑡, simulate program 𝑒 (0) for 𝑡 steps, emitting non-overlapping one-class sets while it is still running and emitting the fixed crossing if it halts. Every snapshot is trivial to check, yet the stream stays tree-shaped forever if and only if 𝑒 (0) never halts (Rice’s theorem gives the broader context [76]). So any sound computable checker (one that never approves an unsafe stream) must reject or leave uncertified some permanently tree-shaped stream, even if another generator for the same sequence is certifiable.76 Meanwhile, forwarding, registries, and adapters supply a crossing’s missing pairs without changing 𝑅 req or restoring native inheritance.

Finite tests cannot certify open-ended behavior either. Passing tests cover only the states they run; test coverage is complete if and only if |𝑉 \ 𝑇 | = 0, which needs a separate proof. Deciding whether even a single-state test is complete over a fixed computable trace family is equally undecidable (co-r.e.-complete; Supplement §4.1). Prepend one tree-shaped snapshot to Theorem 4.20’s stream and test only that first version. The test always passes, and it is complete if and only if every later version stays tree-shaped, which is the exact problem Theorem 4.20 proves undecidable.77

4.8

Every bound in this section is stated for a table 𝑅 req . The table is read off the specification. One snapshot leaves it open: two pieces of code that behave alike today and serve the same classes pass for one provider, and nothing in today’s source tells them apart (Theorem 4.8). The supported changes close it. Call a declaration’s denotation the behavior required of it at every supported state, together with the set of classes that require it.

The specification picks the table

Proposition 4.21 (The spec picks the table) 78 . Fix finitely many declarations and classes, the supported states, and the behavior required at each state. Let every declaration carry one responsibility (Proposition 4.1) and every provider be required by at least one class.

(1) Rows. Two declarations are one provider exactly when their denotations are equal. Every other grouping of declarations either groups only equal denotations or puts two different providers in one group, and a witness pair exists. (2) Columns. A representation that answers every required question at every supported state gives two classes one code only if all their required answers agree at every supported state. With no surplus distinctions, it merges exactly those classes. Any two such representations group the classes identically, and their states correspond one to one, class by class. (3) Entries and counts. Every set of declarations that supplies exactly the required answers encodes the same required sets 𝐴 𝑓 . Every quantity computed from the required sets, 𝑑 ↓ included, takes one value across all choices of one declaration per provider.

Proof sketch. Each declaration has one denotation and different providers have different denotations, so grouping by denotation is the provider partition. A decoder that sees only a code cannot answer differently for two classes sharing that code, and grouping classes by “all required answers agree” is itself a correct representation, so it is the coarsest one. A set supplying exactly the required answers contains a declaration for every provider, and each brings that provider’s required set. □

UND31-38, UND41

UND39

TST1-10

SDN15-17, SDN19-21, SEF2, SEF4, RCN4, RCN7

Tristan Simas

“Which table?” therefore has the same answer as “which changes does the program support?”. Any design that supports the same changes has the same rows, the same entries, and the same 𝑑 ↓ ; with one implementation parent and sound ancestry it supplies at least 𝑑 ↓ pairs outside ancestry or by copies (Theorems 4.6, 4.7). A design with a lower count has changed the specification in a way that can be named: a class and a provider whose required answer differs, or two different providers treated as one (Corollary 4.19). Same table or a named change: there is no third case.79 The specification does not pick the class graph. Different graphs present the same table, and a representation may keep extra distinctions such as layout or source location. None of them enters a count. The measured tables of Section 5 take each provider class as a row. A reader may hold that providers always used together are one unit of change. Merging every group of providers with the same required set grants that for every such group at once, and any further merge changes a named required pair. The certified total moves from 739 to 713, and 18 of the twenty projects still cross (Supplement §9.8.2).

How Large Is the Gap in Real Python Projects?

This section answers four empirical questions on pinned Python projects: Q1. Size. How many required implementation–class pairs does the best sound one-parent hierarchy leave outside inheritance, and in how many projects (Tables 2 and 4; project selection; SQLAlchemy)? Q2. Requiredness. Do real programs actually depend on those recovered pairs, so that omitting one breaks observable behavior (AnyIO omission tests and local refactoring)? Q3. Evolution. Do the pairs missing from a fixed one-parent hierarchy churn from release to release (longitudinal SQLAlchemy audit; strict-insertion audit)? Q4. Sensitivity to specification. How does the gap change under stricter or looser definitions of what is required and what counts as one implementation (public-name contract; separate-method and Closed-C3 inputs; random rewiring and relaxed removal; merged equal-scope providers)? Every count comes from pinned, SHA-256-hashed wheels analyzed by our installable tool. Every reported exact gap is backed by a machine-checked certificate; every solver interval is explicitly labeled as an interval. Section 5.1 summarizes each audit’s fixed input and scope. Our extraction rule fixes the counted pairs before optimization begins. Designs that match checked lower bounds certify exact minima. We record one required pair whenever a class inherits a surviving concrete method body from another class (its code provider). Abstract methods and overridden bodies do not count, and multiple concrete methods from the same provider count as one pair. Together, these recovered requirements form the observed table 𝑅obs .

Requiredness check: AnyIO omission testing. To verify that the recovered outside pairs are genuinely needed by running code rather than dead code, we tested AnyIO by replacing omitted routes with stubs that raise an error. We picked AnyIO by an upfront rule: the smallest archived wheel with an exact gap between 10 and 25. Starting from a passing 3,934-test baseline, we took each of the 21 outside pairs of AnyIO’s certified one-parent repair one at a time, replaced every method for that pair with a failing stub, and ran the full pinned test suite. Every single omission was reached and caught: 21 killed, 0 survived, 0 timed out after exposure, 0 unloadable, and 0 infrastructure failures (an execution marker confirms the suite hit the stub rather than failing earlier). One pilot run ran over seven baseline-suite durations. We discarded that run and reran every omission under a uniform 60-second per-test and 600-second whole-suite timeout without changing project selection, denominator, or mutation operator. We also tested two-route omissions

SDN18, SDN20

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

against both route-specific tests: all 210 pairwise omissions were caught, with both route markers hit in 169 cases (Supplement §9.7). Every measured outside pair is therefore needed by behavior the upstream suite checks. By Theorem 4.13, catching every single-route omission proves the suite exercises all 21 outside pairs.

Using the analyzer on a concrete refactoring decision. Section 1’s local AnyIO refactoring starts from public clients. On Figure 2’s three-class table, the analyzer reports 4 required pairs and exact gap 1, returning both a valid one-parent repair and a matching conflict-packing certificate. Several repairs hit that minimum of 1. Requiring FileReadStream to stay a public ByteReceiveStream picks the repair that keeps ByteReceiveStream as its single parent and forwards three _BaseFileStream members by hand: __init__, aclose, and extra_attributes. Those three members can be kept or omitted in 23 = 8 ways, and all seven incomplete subsets break a client that reads, inspects metadata, and closes the stream. Each forwarded member looks up the provider’s current method at call time, so editing the provider updates the reader without editing the forwarding route. (Capturing the function object at class creation freezes the old method; a dedicated test shows the difference.) Running the unchanged upstream suite in separate processes gives identical per-test outcomes for the native and refactored readers: 3,934 passed, 57 skipped, and 5 expected failures. Another 16 contract tests check the requirement table, method origins and receivers, public membership, and independent provider updates. Private file-base identity checks, migrating live instances, custom MROs, descriptor-kind changes, and cooperative-super extensions lie outside this local contract (Supplement §9.6). Theorem 4.6 minimizes over every sound one-parent design for a fixed table. Dropping or changing a recovered pair in 𝑅obs changes the specification (Corollary 4.19). Dropping requirements does not even guarantee a smaller gap, because removing pairs can expose or create new crossings.

Proposition 5.1 (Deleting requirements can make it worse) 80 . For recovered relations 𝑅 ⊆ 𝑅 req , neither 𝑑 ↓ (𝑅) ≤ 𝑑 ↓ (𝑅 req ) nor 𝑑 ↓ (𝑅) ≥ 𝑑 ↓ (𝑅 req ) holds in general.

Supplement §9.8 gives minimal examples of both directions and their checked gaps.

Public-name contract. Even if we narrow the specification strictly to public methods, requiring every selected public method (including Python dunders) to resolve to its original concrete provider, the 20 audited projects still force 9,590 provider–class pairs, with a certified exact gap of 457 under sound one-parent ancestry (Table 2; Supplement §9.8.1).81 Direct calls, fields, registries, and generated code can hide crossings from syntax-only inspection. Unlike earlier empirical studies that count inheritance usage or inspect fixed hierarchies [25, 91, 92], we compute the exact minimum over every sound one-parent hierarchy that keeps the required pairs.82

Audit inputs and exclusion rules. Table 2 compares five ways of defining the required implementation table. The primary input groups concrete method bodies by their most-derived declaring class; the separate-method input treats each method as independently evolving. For SQLAlchemy’s largest component, the filtered input drops order-sensitive lookups where competing providers define the same method name, while Closed-C3 keeps every locally determined C3 lookup choice. Under the primary rule, a lookup is attributed only when a unique concrete body exists among separate most-derived declarations; competing bodies stay unattributed (Theorem 4.17). Bases outside the parsed wheel, custom MROs, runtime mutation, and descriptors stay outside this extraction, although the formal model covers descriptors (exclusions and input hashes: Supplement §9.8).

DEC7

APC1-2

BWR12, SDN18

Implementation requirements 20 projects, methods grouped by class 20 projects, public-name contract 20 projects, methods separate SQLAlchemy filtered component SQLAlchemy Closed-C3 component

Tristan Simas

Required pairs 12,880 9,590 95,621 4,831 1,173

Minimum outside pairs 3,864–12,276

*Table 2. Optima are certified except the separate-method row: 19 solver-optimal values plus SQLAlchemy’s*

feasible interval. Rows fix different requirements; components are project parts.

How much of the gap carries instance state? The totals in Table 4 keep providers and replicas distinct (Proposition 4.1; Theorems 4.6 and 4.7). In the recorded optimal one-parent designs, 356 of 739 outside pairs (48.2%) come from state-bearing providers: providers that (themselves or via resolved ancestors) declare nonempty __slots__ or assign instance attributes. Stateless default methods (as in Java and C# interfaces) cannot supply instance state. Even if we make every stateless provider free and re-optimize only the state-bearing providers on one sound stateful chain, keeping each implementation together with its state, state-bearing code alone still forces a certified exact gap of 236 outside pairs (Supplement §9.8.2).83

Project selection fixed before optimization. To avoid cherry-picking, we locked the candidate pool, wheel URLs, releases, SHA-256 digests, and selection rule before computing a single gap. From the pinned hugovk/top-pypi-packages ranking’s first 150 non-yanked universal purePython wheels (1 August 2026), 65 projects have at least 50 classes, and 31 show cross-branch concrete-method reuse. (That means a class inherits surviving concrete methods from two or more direct-base branches. Marker bases, abstract-only bases, shared diamond ancestors, unresolved bases, competing concrete providers, and direct overrides do not count.) The primary audit scores all 20 projects with at least four cross-branch classes: 18 of 20 have a strictly positive gap. A census extension then scored all 11 remaining size-qualified projects that have one to three cross-branch classes under the exact same wheels and extraction rule (Table 3). Across the whole frame, at least 24 of 65 projects (36.9%) have a positive gap. The remaining 34 projects with no screened cross-branch class stay unscored, so their gaps are reported as unknown. Lowering the primary threshold from four to three selects 23 projects, 20 of which have a positive gap. Using multiple parents does not automatically create a crossing (pip, with 10 MI classes, and aiobotocore both have gap zero), and unresolved external bases stay unscored (Supplement §9.8). Under a second fixed rule, nine pyapp-kit libraries (601 classes) have an exact gap of 25 (Supplement §9.4).

Searching for hidden forwarding through fields. Syntax alone cannot reliably detect hand-written forwarding across a single-inheritance codebase. Scanning size-qualified wheels that have no locally resolved multiple-parent classes for self.field.m calls flags 23 crossing candidates, and tracing inherited members rejects all 23. As a recall check on that forwarding pattern, the same detector catches all 21 seeded AnyIO forwarding pairs (selection, anchors, and blind spots: Supplement §9.8.5). Tracing inherited routes likewise eliminates the single candidate found across three Apache Commons Java libraries (Supplement §9.8.6).

Inside the largest gaps: first-parent baseline and SQLAlchemy. Replacing each class’s multiple bases with its declared first parent leaves 8,792 pairs outside inheritance across the 20 projects. Finding the best sound one-parent hierarchy cuts that count nearly twelvefold to 739. Of the first-parent

SRA1-2

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Project Cross-branch classes Required pairs Gap boto3 urllib3 setuptools Pygments pytest filelock jsonschema pyasn1 virtualenv google-api-core beautifulsoup4

*Table 3. Census extension: the 11 size-qualified projects below the primary selection threshold. All are scored,*

including zero-gap projects.

Project

cls.

MI

|𝑅 |

𝑑↓

Project

cls.

MI

|𝑅 |

𝑑↓

SQLAlchemy

547†

google-auth

11†

redis

89†

GitPython

anyio fonttools

21†

azure-core aiobotocore

azure-identity

13†

pip

*Table 4. Eight largest source-class gaps and two zero controls; all twenty: Supplement §9.9. MI counts crossbranch concrete-method reuse. Daggers mark Lean-checked components above 10; undaggered totals sum*

components at most 10. Seven certificates cover six primary components (two SQLAlchemy) plus Closed-C3.

debt, 91.6% is removable refactoring excess 𝑒𝐻 ; the other 8.4% (739 pairs) is the irreducible ancestry gap 𝑑 ↓ . SQLAlchemy’s expression hierarchy shows why real codebases cross. In Figure 9, classes independently combine SQL expression operators (ColumnOperators), selectable clauses (FromClause), and execution capability (Executable), creating overlapping class sets without containment. SQLAlchemy’s largest connected component has 223 code providers, 4,831 required pairs, and an exact gap of 520 (out of the project’s total 547). An explicit one-parent hierarchy with outside routes hits 520 at the table level (separate from executable integration), and a Lean-checked LRAT SAT refutation certificate proves no sound one-parent hierarchy can get one pair lower. Even if we group missing pairs into the fewest possible bundles, defined as rectangles of implementations paired with classes needing all of them (the minimum biclique cover [97]), the recorded SQLAlchemy design still needs 59 bundles. A Lean-checked LRAT certificate rules out 58 (other optimal hierarchies may differ; Supplement §9.1). Because each bundle covers missing pairs, enabling bundles independently creates 259 distinct configurations, of which only one is complete (Theorem 4.13).84 Table 5 lists the first five displaced pairs in lexicographic order alongside every concrete method each provider supplies. Any forwarding replacement has to cover all of those methods while the provider stays their source of truth.

HCC1-2

Tristan Simas

*Table 5. Five source-anchored displaced dependencies from the pinned SQLAlchemy repair.*

Implementation provider

Receiving class

Inherited methods

sqlalchemy.dialects.oracle. cx_oracle._OracleNumeric

sqlalchemy.dialects.oracle. cx_oracle._OracleBINARY_ DOUBLE

_cx_oracle_outputtypehandler, bind_processor

sqlalchemy.dialects.oracle. cx_oracle._OracleNumeric

sqlalchemy.dialects.oracle. cx_oracle._OracleBINARY_ FLOAT

_cx_oracle_outputtypehandler, bind_processor

sqlalchemy.dialects. postgresql.named_types. NamedType

sqlalchemy.dialects. postgresql.named_types. DOMAIN

_check_for_name_in_memos

sqlalchemy.dialects.sqlite. base._DateTimeMixin

sqlalchemy.dialects.sqlite. base.DATE

__init__, format_is_text_affinity

sqlalchemy.dialects.sqlite. base._DateTimeMixin

sqlalchemy.dialects.sqlite. base.TIME

format_is_text_affinity

Supply versus method-lookup choices in SQLAlchemy. Filtering out 536 order-sensitive lookups leaves 520 required pairs outside inheritance with zero retained lookup conflicts, confirming that name clashes do not cause the gap. Under the Closed-C3 input, which keeps every locally resolved C3 lookup choice, the component has (𝑘, 𝑑 ↓ ) = (71, 139) across 1,173 required pairs. An explicit design hits this exact bound and Lean certifies it. Switching to one parent keeps every one of those 71 lookup choices and adds 139 outside pairs on top. When SQLAlchemy updated its collection instrumentation to follow Python’s MRO under unpredictable subclass orders [11], that was precedence maintenance, entirely separate from the 520-pair supply gap.

Column Operators

Executable

*Fig. 9. Three crossing SQLAlchemy groups share 53 classes; exclusive regions are 71, 61, and 17, with pair-only regions zero. Regions count classes;*

lookup choices have their own count.

FromClause

Across all 20 primary projects, the source-class gap is 739/12,880 = 5.7%. Adding unrelated tree-shaped classes shrinks that percentage without cutting the 739-pair gap by even one pair (Proposition 4.16), and recovering hidden routes outside ancestry is needed to see the full table (Corollary 4.10).

How missing pairs churn across releases (longitudinal SQLAlchemy). To measure how a one-parent workaround ages, we tracked one policy across 6 pinned SQLAlchemy releases (2.0.0 through 2.0.52): keep each class’s declared first parent and supply every missing pair outside inheritance. Across those 5 release transitions, the set of missing pairs changed at every single transition, totaling 511 additions or deletions. That includes 94 churn edits on pairs that stayed required across the transition. (The edit count and initial gap both equal 511 by coincidence; no theorem equates them.) Over the same span, required pairs grew from 5,515 to 5,813, outside pairs under the first-parent policy grew from 3,418 to 3,591, the exact gap grew from 511 to 547, and removable excess moved from 2,907 to 3,044. This audit measures recurring workaround churn under one fixed policy without guessing why developers made any single edit (trajectories, versions, hashes, and replay: Supplement §9.2).

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Strict-insertion trigger audit. Because strict insertion forces one-parent repair even when every version has gap zero (Theorem 4.14(0)), we preregistered a search across the two zero-gap control projects, pip and aiobotocore. The search covered every qualifying wheel in the 365 days before their pinned releases (commit-locked before extraction). All 8 pip and 22 aiobotocore versions stay tree-shaped. Their 7 and 21 transitions contain no strict-insertion trigger on persisting providers and classes, nor does aiobotocore’s separate-method input. This is a clean null result: these two histories show no strict-insertion example, and they do not classify other histories (protocol and replay: Supplement §9.3). Random rewiring and relaxed supply. Are real Python codebases unusually tangled, or unusually clean? To test this, we randomly rewired which providers each class needs while keeping every class’s provider count and every provider’s class count fixed. Across 20 random samples, verified lower bounds range from 1,522 to 1,568. Every single random sample has a strictly larger gap than the observed 739. Real projects are far more structured than random tables with the same degrees, yet they still cannot escape crossings. Next, we relax exact supply in two ways (Table 6). First, allowing unwanted inherited pairs to be removed at unit cost (the same as forwarding a missing pair) gives a source-class minimum in 646–718 (solver lower bound; checked design upper bound) versus the sound minimum of 739. Second, marking each pair required, forbidden, or tolerated (allowed to be inherited or omitted for free) lowers the gap by at most 𝑡 when 𝑡 omitted pairs are tolerated. The reported lower bounds hold no matter which unrequired classes are tolerated within each provider’s allowance (Supplement §9.9).85 Even when every provider can leak into up to five classes that do not need it, or deleting an unwanted pair costs the same as forwarding a missing one, the gap stays strictly positive. (Supplement §9.5 separately screens pinned MI-to-SI syntax commits.)

Sensitivity all projects SQLAlchemy (dom. comp.) No specification slack (𝑡 = 0) 739–739 520–520 At most one extra consumer per role 390–673 219–500 At most two extra consumers per role 308–632 172–483 At most five extra consumers per role 150–608 75–483 Unit-cost forwarding plus removal 646–718 439–511

*Table 6. Specification and removal sensitivities. Each interval gives a solver lower bound and a checked*

supply-repair upper bound. The SQLAlchemy column tracks its dominant component (base 520 of the 547 full-project gap; full-project unit-cost removal is 465–537). For unit removal cost, the aggregate upper repair contains 686 forwarded pairs and 32 removed pairs.

Changing what counts as one implementation. Grouping methods by declaring class already favors single inheritance. Even if we go further and merge every group of providers needed by the exact same set of classes, declared first parents still leave 8,635 pairs outside inheritance. Oneparent incompleteness still forces a certified floor of 713 (8.3%). Any further merge alters a named implementation–class pair (Theorem 4.8; Corollary 4.19; Supplement §9.8.2). Going the opposite way, letting each method evolve on its own, changes 𝑅 req beyond Proposition 4.1’s fixed class groups. Even pip’s gap jumps from 0 at the class level to 43 (solver-optimal) at the method level. 5.1

Fixed inputs and exactness

Each audit fixes its input before measuring (Table 7), and each count is exact for that input.

TOL4, TOL6

Tristan Simas

Measurement

Fixed input

Python provider gap

preserves the observed provider-bundle map; source-closed classes with unique concrete excludes external bases, descriptors, ambiguous providers providers, custom MROs, and runtime mutation

Python sensitivities

pair costs do not equal source declarations; same extracted map, with method roles, pair method-level and removal sensitivities retain removal, or tolerated over-reach their stated solver intervals

SQLAlchemy Closed-C3

its 71 conflict sites and 139-pair exact gap are infully local 92-provider, 183-consumer subcomdependently certified; bases outside the parsed ponent with 1,173 pairs wheel remain excluded

Result and boundary

measures recurrence under that policy; the SQLAlchemy longitudisix pinned releases under the source-declared source nodes can change, while the growth thenal workaround map first-parent policy orem fixes its nodes

History screen

direct-base syntax in 54 commits

does not recover semantic scopes, forwarding, registries, generated code, or continuity across renames

*Table 7. Fixed inputs, evidence, and boundaries of the inheritance audits.*

The requirement is what the code does. A pair is recorded when a class resolves a concrete method body to that provider, so every recorded pair is behavior of the pinned program. AnyIO’s suite detects the omission of each of its 21 outside pairs and of all 210 pairs of them. A different input is a different specification. Removing a recorded pair changes the specification and must name the pair (Corollary 4.19). The gap of the new relation can be higher or lower (Proposition 5.1). Tolerating 𝑡 recorded pairs lowers it by at most 𝑡, so lowering the certified 739 by 𝑚 requires declaring at least 𝑚 recorded pairs dispensable (Supplement Lemma 9.2). We compute three such specifications. Public lookups alone give gap 457. Merging all providers with identical class sets gives 713. Letting methods change separately gives 3,864–12,276. Bases outside the parsed wheel, custom MROs, runtime mutation, descriptors, and lookups with competing concrete bodies are absent from the relation: they are unscored, and nothing is imputed for them.

Lines and hours price the count. The gap counts required facts. Source lines and working time are prices put on those facts, and the comparison holds for every such price: under any pricing in which outside work costs more than none, multiple parents are strictly cheaper at every crossing (Supplement Theorem 4.2). A price of zero on a required fact removes its cost and leaves the fact. Learning, familiarity, and installed base are prices as well: they enter the adoption comparison as setup and per-update costs (Corollary 6.2; Supplement §4.6) and leave the count unchanged. Python is where both designs are in the source. The theorems hold for every finite required relation; nothing in them is specific to Python. Python lets both designs be read from one program: the multiple-parent design is the code, and the best one-parent design is computed from it. The population is the first 150 non-yanked universal pure-Python wheels of one download ranking on one date with at least 50 classes. Section 3 measures the identity rung outside Python, in Protocol Buffers, 150 TypeScript packages, and the Go standard library. Table 8 places other languages’ mechanisms on the same counts, and Supplement §14 gives each mechanism’s native encoding from its language reference.

Certificates. Each exact gap in Tables 2 and 4 has a checked feasible design and either an exhaustive replay, for components with gap at most ten, or a Lean-checked LRAT refutation of one fewer outside pair. The longitudinal, strict-insertion, and census audits have independent verifiers that

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

reparse the hashed wheels. The project selection rule and the strict-insertion protocol were fixed before their outcomes were computed; the omission study’s one amendment, a timeout, left its selection, denominator, and operator unchanged. The Data-Availability Statement lists what Lean checks.

What is unknown. Four things are unknown and are reported as unknown. The gaps of the 34 unscored size-qualified projects are unmeasured, so 24 of 65 is a lower bound. SQLAlchemy’s separate-method minimum and the relaxed-removal minimum are reported as intervals between a solver lower bound and a checked design; the other 19 separate-method values rest on the solver’s optimality status. The longitudinal audit counts edits and does not infer their causes. The strict-insertion audit covers pip and aiobotocore and finds no trigger; other histories are unclassified.

What This Means for Bans and Design Advice

6.1

Behavioral correctness assumes which implementations are needed

The Liskov substitution principle (LSP) requires every subclass to honor its superclasses’ contracts. Blocking an inherited method that a superclass promised violates LSP, whereas forwarding that preserves behavioral correctness does not.86 Yet behavioral subtyping cannot tell you whether your design pays an ancestry gap. Consider our checked counterexample: start with two code providers that both serve {𝑊 , FR}, so the requirement table fits a tree and has gap zero. Now change the second provider’s required classes to {FR, 𝐵} while leaving the first unchanged. All four required pairs remain behaviorally valid, yet the gap jumps from zero to one because the required class sets now cross (Theorems 4.5 and 6.1). The right response is to split providers into clean roles and inherit the needed ones with multiple parents, rather than inheriting unwanted promised methods and making them raise. Even permitting every runtime behavior leaves the required implementation table 𝑅 req fixed: exact supply still requires 𝑅𝐷 = 𝑅 req .87 For implementation supply alone, classes needing the same providers can share a supply node, and a class needing a subset of those providers can sit above them as a supply parent. Grouping code supply neither decides interface membership nor erases distinct type identities,88 and storage layout leaves that separation intact [18].

Theorem 6.1 (Liskov substitution cannot see the gap) 89 . Exact supply, 𝑅𝐷 = 𝑅 req , and behavioral correctness are separate prerequisites for correct maintenance. Semantic substitution requires that for each required pair, the specification must permit every consumer observation from reachable provider states or histories [47]. Neither implies the other; even complete per-pair checks cannot choose 𝑅 req . Supplement §4.1 gives observation sets; Liskov–Wing’s proof rules remain external.

Checking that every subclass honors its parents’ promises is necessary, and it never determines which implementations each class required in the first place. The two four-pair relations above pass the exact same per-pair behavioral checks; one has gap zero and the other has gap one.

6.2

Is-a and has-a are not opposites

Implementation supply. Inheriting an implementation (𝑜 𝑓 ⪯ 𝑐) supplies it to class 𝑐. Having an implementation does not exclude containing component objects. Treating “is-a” and “has-a” as opposites is therefore a category error. Ancestry and composition can supply the same required pairs, natively or through routes.90

BAP20-25

RCN3, RCN10-11

RCN1-7, SCT18, BWR14, BWR17

BAP1-25, INT8-9

CND1-7

Tristan Simas

Separating contract membership from code supply. Interface membership admits a class to a contract separately from both inherited code and stored component fields. Standard composition advice notes practical limits [12, 31, 49, 69]. For instance, a widely cited OOP tutorial replaces Report’s inheritance from DatabaseServer and Logger with stored fields because a report “is neither” [7]. If a report needs logger code without logger contract identity, the contract table 𝑀 req drops that membership while the code table 𝑅 req keeps the pair (Theorem 4.4). Composition then moves that pair outside inheritance. Dropping a genuinely required contract membership changes the specification even if printed outputs match (Section 2). Without implementation inheritance, all |𝑅 req | pairs sit outside; under the best sound one-parent hierarchy, 𝑑 ↓ pairs still sit outside. Theorem 4.8 counts the required facts broken by an invalid merge, and Proposition 4.18 prices self-call forwarding and lookup choices. Control-flow checks like isinstance and hasattr just move nominal and structural checks into code branches. Same-looking future types can still break hasattr checks (Proposition 3.1), whereas inheriting MixA in Figure 3 derives x.attr1 directly. Forwarding, registries, and adapters supply missing code by hand, whereas independently edited copies can silently drift. Every design must still exclude invalid reachable states.91

6.3

Names and implementation inheritance solve independent problems

Type identity and code supply are completely separate problems. Even when every implementation is inherited natively with gap zero, 𝑚 pairwise confusable record meanings still force 𝑚 − 1 extra identity keys (Theorem 3.2). Going the other way, giving every class its own nominal name does not remove a single implementation crossing. The ℎ × ℎ row–column family needs zero extra identity keys and still forces ℎ(ℎ − 1) outside implementation pairs.92 Because passing tests and ancestry alone hide hand-wired routes, recovering the true table 𝑅 req always requires reading ancestry, removals, and outside routes together (Corollary 4.10).93

6.4

Language features differ in what they derive

Language mechanisms Python classes [74] C++ classes [40] Scala traits [24, 81, 82] Java: classes, interfaces [63] C#: classes, interfaces [53]

Identity nominal nominal nominal nominal nominal

Rust: traits, Deref [78, 80]

nominal

Go: types, embedding [96]

named types

TypeScript [55, 56]

Haskell type classes [52]

Contract membership Stateless supply multiple nominal multiple bases multiple nominal multiple bases multiple nominal multiple traits multiple nominal multiple defaults multiple nominal multiple defaults multiple explicit multiple defaults impls structural; mainmultiple promotions tained seals

structural; mainstructural; erased tained brands nominal types multiple instances

Stateful supply multiple bases multiple bases multiple traits one class chain one class chain one Deref chain [79] multiple embeddings

one chain + mixins

one chain + mixins

multiple defaults

separate data

*Table 8. Language mechanisms in the correct-maintenance partial order (Lemma 2.1; Figure 1). Implementation paths supply state; contract edges admit classes; brands and seals maintain identity evidence. Sharing*

and initialization are specified answers (Section 4.1); layout is a runtime cost. State requirements preserve this order (Supplement Corollary 8.5). Workarounds supply missing facts (Supplement §14).

Table 8 maps widely used languages onto our exact hierarchy, showing where each language forces slop:

92 NHF15, NHF28, EVO17, EVO23-30, EVO40, AVG1-7 BWR58-62 SCT1-9, SCT33-34, OLC1-5, OLC7-8, NPS1-9

BWR12, BWR29-30, BWR37-39, BWR42,

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

• Java, C#, and Rust: Java and C# allow multiple nominal interfaces and stateless default methods, but restrict state-bearing inheritance to one class chain [34, 57]. Rust traits likewise give multiple stateless defaults with one Deref target chain. On our 20 audited Python projects, making every stateless method free still leaves the certified floor of 236 state-bearing outside pairs (Section 5). • Haskell: Type classes provide multiple nominal contracts via superclass constraints and multiple stateless defaults, but carry no inherited instance state [52] (while object encodings complement abstract data types in typed functional languages [17, 68]). • Go and TypeScript: Go allows multiple struct embeddings (subject to selector ambiguity [96]; Theorem 4.4), but its structural interfaces need manual seal methods to block unwanted matches. So Java and Go are incomparable: neither beats the other on every count. TypeScript pairs structural types (needing manual brands for identity) with single-chain implementation inheritance, forcing programmers to write both identity keys and crossing implementations by hand. • Python, C++, Scala, Eiffel, CLOS, and R (S4): These sit on the top rung for both nominal contracts and state-bearing multiple code providers [4, 26, 40, 90]. Three of them (Python, C++, and R) rank in the July 2026 TIOBE top ten [98]. Across every language, specified member-lookup choices stay fixed (Theorem 4.17), and overinheriting with paid removal keeps crossings costly (Theorem 4.11).

6.5
