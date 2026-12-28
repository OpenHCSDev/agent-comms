# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 4 of 6. Read the parts in order. Figures and tables are PNG files in `figures/`.

Public-name contract and audit inputs. We also narrowed the specification strictly to public methods, requiring every selected public method (including Python dunders, double-underscore special methods such as __init__) to resolve to its original concrete provider. Even under that stricter rule, the 20 audited projects still require 9,590 provider–class pairs, with a certified exact gap of 457 under sound one-parent ancestry (Table 5; Supplement §??).84 Direct calls, fields, registries, and generated code can hide crossings from syntax-only inspection. Unlike earlier empirical studies that count inheritance usage or inspect fixed hierarchies [32, 106, 107], we compute the exact minimum over every sound one-parent hierarchy that keeps the required pairs.85 Table 5 compares five ways of defining the required implementation table. The primary input groups concrete method bodies by their most-derived declaring class, whereas the separate-method input treats each method as changing independently. For SQLAlchemy’s largest component, the filtered input drops order-sensitive lookups where competing providers define the same method name, while Closed-C3 keeps every locally determined C3 lookup choice. Under the primary rule, a lookup counts only when one unique concrete body exists among separate most-derived declarations. Competing bodies stay uncounted (Theorem 4.18). Bases outside the parsed wheel, custom MROs, runtime mutation, and descriptors stay outside this extraction, although the formal model covers descriptors (exclusions and input hashes: Supplement §??).

Implementation specification

20 projects, methods grouped by class

12,880

20 projects, public-name contract

9,590

20 projects, methods separate

95,621

3,864–12,276

SQLAlchemy filtered component

4,831

SQLAlchemy Closed-C3 component

1,173

Required pairs

Minimum outside pairs

*Table 5. Optima are certified except the separate-method row: 19 solver-optimal values plus SQLAlchemy’s*

feasible interval. Rows fix different specifications; components are project parts.

Random rewiring and relaxed inheritance. Are real Python codebases unusually tangled, or unusually clean? To test this, we randomly rewired which providers each class needs while keeping every class’s provider count and every provider’s class count fixed. Across 20 random samples, verified lower bounds range from 1,522 to 1,568. Every single random sample has a strictly larger gap than the observed 739. Real projects are far more structured than random tables with the same degrees, yet they still cannot escape crossings. Next, we relax the exact-inheritance rule in two ways (Table 6). First, allowing unwanted inherited pairs to be removed at unit cost (the same as forwarding a missing pair) gives a source-class minimum in 646–718 (solver lower bound; checked design upper bound) versus the sound minimum of 739. Second, marking each pair required, forbidden, or tolerated (allowed to be inherited or omitted for free) lowers the gap by at most 𝑡 when 𝑡 omitted pairs are tolerated. The reported lower

DEC7

APC1-2

BWR12, SDN18

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

bounds hold no matter which unrequired classes are tolerated within each provider’s allowance (Supplement §??).86 Even when every provider can leak into up to five classes that do not need it, or deleting an unwanted pair costs the same as forwarding a missing one, the gap stays strictly positive. (Supplement §?? separately screens pinned multiple-to-single-inheritance commits.)

Sensitivity

No specification slack (𝑡 = 0)

all projects SQLAlchemy (largest comp.) 739–739

520–520

At most one extra consumer per provider

390–673

219–500

At most two extra consumers per provider

308–632

172–483

At most five extra consumers per provider

150–608

75–483

Unit-cost forwarding plus removal

646–718

439–511

*Table 6. Specification and removal sensitivities. Each interval gives a solver lower bound and a checked repair*

upper bound. The SQLAlchemy column tracks its largest component (base 520 of the 547 full-project gap; full-project unit-cost removal is 465–537). For unit removal cost, the aggregate upper repair contains 686 forwarded pairs and 32 removed pairs.

Changing what counts as one implementation. Grouping methods by declaring class already favors single inheritance. Even if we go further and merge every group of providers needed by the exact same set of classes, declared first parents still leave 8,635 pairs outside inheritance. Oneparent incompleteness still forces a certified floor of 713 (8.3%). Any further merge alters a named implementation–class pair (Theorem 4.8; Corollary 4.20; Supplement §??). Going the opposite way, letting each method evolve on its own, changes 𝑅 req beyond Proposition 4.1’s fixed class groups. Even pip, which has gap 0 when methods are grouped by class, jumps to gap 43 (solver-optimal) when individual methods can change independently.

5.1

Fixed inputs and exactness

Each audit fixes its input before measuring (Table 7), and each count is exact for that input.

Measurement

Fixed input

Python provider gap

preserves the observed provider-to-class table; classes whose parents live inside the package, excludes external bases, descriptors, ambiguous with unique concrete providers providers, custom MROs, and runtime mutation

Python sensitivities

pair costs do not equal source declarations; same extracted map, with separate methods, method-level and removal sensitivities retain pair removal, or tolerated extra classes their stated solver intervals

SQLAlchemy Closed-C3

its 71 conflict sites and 139-pair exact gap are infully local 92-provider, 183-consumer subcomdependently certified; bases outside the parsed ponent with 1,173 pairs wheel remain excluded

Result and boundary

measures recurrence under that policy; the SQLAlchemy longitudisix pinned releases under the source-declared source nodes can change, while the growth thenal workaround map first-parent policy orem fixes its nodes

History screen

direct-base syntax in 54 commits

does not recover semantic scopes, forwarding, registries, generated code, or continuity across renames

*Table 7. Fixed inputs, evidence, and boundaries of the inheritance audits.*

TOL4, TOL6

Tristan Simas

The specification is what the code does. A library’s specification is decided by its maintainers, implicitly or explicitly. When a team ships a codebase like AnyIO as stable, users should expect correctness, so its shipped behavior is the specification the team stands behind. A pair is recorded when a class resolves a concrete method body to that provider, reading off required pairs without assuming they cross. If they fit a tree, the gap is zero; if they cross, the team’s own shipped design already exceeds every one-parent hierarchy.87 AnyIO’s suite detects the omission of each of its 21 outside pairs and of all 210 pairs of them.88 These counts are also conservative, not a worst case. Studied codebases could often be factored further with multiple inheritance, and unflagged codebases may simply be underfactored rather than free of crossings.89 A different input is a different specification. Removing a recorded pair changes the specification and must name the pair (Corollary 4.20). By Proposition 4.22, taking one row per provider class (or per equal-scope group) encodes the assumption that those providers can evolve independently, and any coarser merge asserts they never will. The gap of the new table can be higher or lower (Proposition 5.1). Tolerating 𝑡 recorded pairs lowers it by at most 𝑡, so lowering the certified 739 by 𝑚 requires declaring at least 𝑚 recorded pairs dispensable (Supplement Lemma ??). We compute three such specifications. Public lookups alone give gap 457. Merging all providers with identical class sets gives 713. Letting methods change separately gives 3,864–12,276. Bases outside the parsed wheel, custom MROs, runtime mutation, descriptors, and lookups with competing concrete bodies are absent from the table: they are unscored, and nothing is imputed for them.

Lines and hours price the count. The gap counts required facts. Source lines and working time are prices put on those facts. By Corollary 4.13 (proved in Supplement Theorem ??), under any pricing where outside work costs more than none, multiple parents stay strictly cheaper at every crossing. A price of zero on a required fact removes its cost and leaves the fact. Learning, migration, and familiarity are prices too: they enter the adoption comparison as finite setup 𝐾𝑎 , while only irreducible per-update overhead that persists after learning enters 𝑟 𝑎 (Corollary 6.2; Supplement §??), without changing the count.

Python is where both designs are in the source. The theorems hold for every finite required table; nothing in them is specific to Python. Python lets both designs be read from one program: the multiple-parent design is the code, and the best one-parent design is computed from it. The population is the first 150 non-yanked universal pure-Python wheels of one download ranking on one date with at least 50 classes. Section 3 measures the identity rung outside Python, in Protocol Buffers, 150 TypeScript packages, and the Go standard library. Table 8 places other languages’ features on the same counts, and Supplement §?? gives each feature’s native encoding from its language reference.

Certificates. Each exact gap in Tables 5 and 3 has a checked feasible design and either an exhaustive replay, for components with gap at most ten, or a Lean-checked LRAT refutation of one fewer outside pair. The longitudinal, strict-insertion, and census audits have independent verifiers that reparse the hashed wheels. The project selection rule and the strict-insertion protocol were fixed before their outcomes were computed; the omission study’s one amendment, a timeout, left its selection, denominator, and operator unchanged. The Data-Availability Statement lists what Lean checks.

Open boundaries and unmeasured cases. Four things are unknown and are reported as unknown. The gaps of the 34 unscored size-qualified projects are unmeasured, so 24 of 65 is a lower bound. SQLAlchemy’s separate-method minimum and the relaxed-removal minimum are reported as

NHF7, NHF13, NHF63

BWR20

BWR12, SDN20

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

intervals between a solver lower bound and a checked design; the other 19 separate-method values rest on the solver’s optimality status. The longitudinal audit counts edits and does not infer their causes. The strict-insertion audit covers pip and aiobotocore and finds no trigger; other histories are unclassified.

6.1

The Liskov substitution principle (LSP) requires every subclass to honor its superclasses’ contracts. Blocking an inherited method that a superclass promised violates LSP, whereas forwarding that preserves behavioral correctness does not.90 Yet behavioral subtyping cannot tell you whether your design pays an ancestry gap. Consider our checked counterexample: start with two code providers that both serve {𝑊 , FR}, so the specification table fits a tree and has gap zero. Now change the second provider’s required classes to {FR, 𝐵} while leaving the first unchanged. By Theorems 4.5 and 6.1, all four required pairs remain behaviorally valid, yet the gap jumps from zero to one because the required class sets now cross. The right response is to split independent implementations into separate providers and inherit the needed ones with multiple parents, rather than inheriting unwanted promised methods and making them raise. Even permitting every runtime behavior leaves the required implementation table 𝑅 req fixed: exact coverage still requires 𝑅𝐷 = 𝑅 req .91 For sharing code alone, classes needing the same providers can share a base class, and a class needing a subset of those providers can sit above them as a parent. Grouping shared code neither decides interface membership nor erases distinct type identities,92 and storage layout leaves that separation intact [24].

Feature Bans Fail Whenever Removal Forces Slop Behavioral correctness assumes which implementations are needed

Theorem 6.1 (Liskov substitution cannot see the gap) 93 . Supplying all and only the required pairs (𝑅𝐷 = 𝑅 req ) and behavioral correctness are separate prerequisites for correct maintenance. Behavioral subtyping requires that, for each required pair, the specification allows everything the consumer can observe from the provider [57]. Neither implies the other, and even complete per-pair checks cannot choose 𝑅 req . Supplement §?? gives observation sets, while Liskov–Wing’s proof rules remain external.

Checking that every subclass honors its parents’ promises is necessary, and it never determines which implementations each class required in the first place. The two four-pair relations above pass the exact same per-pair behavioral checks. One has gap zero and the other has gap one.

6.2

Inheriting code. Inheriting an implementation (𝑜 𝑓 ⪯ 𝑐) gives it to class 𝑐. Having an implementation does not stop a class from containing component objects. Treating “is-a” and “has-a” as opposites is therefore a category error. Inheritance and composition can supply the same required pairs, natively or through routes.94 Composition is not the opposite of inheritance. Multiple inheritance is native composition of independent implementations: it lets a class compose several shared providers simultaneously without manual forwarding, while stored fields remain free for runtime component objects. At the mechanism level, a class in Python is just a namespace dictionary of name-to-declaration pairs (methods and attributes) together with an ordered list of ancestor classes (type(name, bases, namespace)). Banning multiple inheritance simply says you may inherit from at most one dictionary and must re-declare every remaining key-value pair by hand instead of composing multiple existing dictionaries natively. Using classes does not automatically prevent slop: wrapper and helper classes

Is-a and has-a are not opposites

BAP20-25

RCN3, RCN10-11

RCN1-7, SCT18, BWR14, BWR17

BAP1-25, INT8-9

CND1-7

Tristan Simas (a) Single inheritance + wrappers (classitis)

(b) Multiple inheritance (flat composition)

FileStream

FileStream

Buffered

Retryable

Logged

forward

BufferedFileStream

Buffered native inheritance edges (zero forwarding)

forward Retryable

RetryableBufferedFileStream

class Stream(FileStream, Buffered, Retryable, Logged)

forward LoggedRetryableBufferedFileStream

Logged

3 wrapper classes, 3 outside-pair layers, compound name

0 wrapper classes, 0 outside pairs, 4 orthogonal providers

*Fig. 10. Classitis is a symptom of single inheritance, not of inheritance itself. (a) Restricting inheritance*

to one parent chain forces stacked wrapper classes with compound names and manual forwarding links (dashed) for each added provider; arbitrarily many helper wrappers never lower the outside-pair floor (Theorem 4.6). (b) Multiple inheritance breaks the compound name back into orthogonal providers declared once and composed directly in one base list, eliminating both the wrapper classes and the outside pairs (Proposition 4.2).

can themselves be slop, and banning multiple inheritance breeds “classitis,” the proliferation of forwarding wrappers, adapters, and compound-named helper classes often blamed on objectoriented programming (Figure 10). Adding arbitrarily many helper classes under single inheritance never lowers the outside-pair floor (Theorem 4.6). Yet nominal classes with multiple inheritance remain necessary to reach zero slop (Proposition 4.2): orthogonal providers are declared once and composed directly in a base list instead of spawning wrapper classes for every combination.

Separating contract membership from shared code. Interface membership admits a class to a contract separately from both inherited code and stored component fields. Standard composition advice notes practical limits [14, 39, 59, 82]. For instance, a widely cited OOP tutorial replaces Report’s inheritance from DatabaseServer and Logger with stored fields because a report “is neither” [7]. If a report needs logger code without logger contract identity, the contract table 𝑀 req drops that membership while the code table 𝑅 req keeps the pair (Theorem 4.4). Composition then moves that pair outside inheritance. Dropping a genuinely required contract membership changes the specification even if printed outputs match (Section 2). Without implementation inheritance, all |𝑅 req | pairs sit outside. Under the best sound one-parent hierarchy, 𝑑 ↓ pairs still sit outside. Theorem 4.8 counts the required facts broken by an invalid merge, and Proposition 4.19 prices self-call forwarding and lookup choices. Control-flow checks like isinstance and hasattr just move nominal and structural checks into code branches. Same-looking future types can still break hasattr checks (Proposition 3.1), whereas inheriting MixA in Figure 3 derives x.attr1 directly. Forwarding, registries, and adapters supply missing code by hand, whereas independently edited copies can silently drift. Every design must still exclude invalid reachable states.95 Enums create the same split: switching on an enum tag forces every consumer to branch on which variant it received and keep variant-specific logic outside the type boundary. Even a methodbearing enum is just a restricted, non-extensible class hierarchy with normal inheritance stripped out. Representing the family as an abstract base class with one subclass per variant (sealed when closed enumeration is needed) keeps each variant’s behavior on the variant itself and lets variants participate in normal inheritance, without inventing a second, weaker mechanism.

BWR58-62

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

6.3

Type identity and shared code are completely separate problems. By Theorem 3.2, even when every implementation is inherited natively with gap zero, 𝑚 record meanings that can each look identical to every other still force 𝑚 − 1 extra identity keys. Going the other way, giving every class its own nominal name does not remove a single implementation crossing. The ℎ × ℎ row–column family needs zero extra identity keys and still forces ℎ(ℎ − 1) outside implementation pairs.96 Because passing tests and ancestry alone hide hand-wired routes, Corollary 4.10 shows that recovering the true table 𝑅 req always requires reading ancestry, removals, and outside routes together.97 Slop is the redundant code itself; the slop tax is the ongoing cost of carrying it: writing it, tracking the extra outside state, and repairing it on every change (Theorem 4.3, Corollary 6.2). That tracking cost is an information-theoretic lower bound, not a vague psychological claim: any maintainer, human or automated, must track and inspect every un-derived outside route to distinguish what the program actually implements, and on crossing families such as ℎ × ℎ that outside state grows quadratically under single inheritance instead of vanishing.98

Names and implementation inheritance solve independent problems

6.4

Language features differ in what they derive

Language features

Identity

Contract membership

Stateless supply

Stateful supply

Python classes [87]

nominal

multiple nominal

multiple bases

multiple bases

C++ classes [49]

nominal

multiple nominal

multiple bases

multiple bases

Scala traits [31, 95, 96]

nominal

multiple nominal

multiple traits

multiple traits

Java: classes, interfaces [75]

nominal

multiple nominal

multiple defaults

one class chain

C#: classes, interfaces [64]

nominal

multiple nominal

multiple defaults

one class chain

Rust: traits, Deref [92, 94]

nominal

multiple explicit impls

multiple defaults

one Deref chain [93]

Go: types, embedding [110]

named types

structural; maintained seals

multiple promotions multiple embeddings

TypeScript [66, 67]

structural; maintained brands

structural; erased

one chain + mixins

one chain + mixins

Haskell type classes [62]

nominal types

multiple instances

multiple defaults

separate data

*Table 8. Language features in the correct-maintenance partial order (Lemma 2.1; Figure 1). Implementation*

paths supply state; contract edges admit classes; brands and seals maintain identity keys. Sharing and initialization are specified answers (Section 4.1); layout is a runtime cost. State specifications preserve this order (Supplement Corollary ??). Workarounds supply missing facts (Supplement §??).

Table 8 maps widely used languages onto our exact hierarchy, separating languages that force slop on missing rungs from those that sit on the complete top rung. Our main empirical benchmark compares against optimal nominal single inheritance, the strongest rung below multiple parents: freezing even that one-parent hierarchy can turn 𝑛 strict insertions into at least 𝑛(𝑛 + 1)/2 quadratic outside debt (Theorem 4.15), while languages below that rung drop further by giving up stateful inheritance altogether or stacking structural typing’s identity-key tax on top: • Java, C#, and Rust: Java and C# allow multiple nominal interfaces and stateless default methods, but restrict state-bearing inheritance to one class chain [42, 68]. Rust traits likewise give multiple stateless defaults with one Deref target chain. On our 20 audited Python projects, making every stateless method free still leaves the certified floor of 236 state-bearing outside pairs (Section 5).

NHF15, NHF28, EVO17, EVO23-30, EVO40, AVG1-7 97 BWR12, BWR29-30, BWR37-39, BWR42, SCT1-9, SCT33-34, OLC1-5, OLC7-8, NPS1-9 98 ARI1, OLC1-5, SCT54, SCT55

Tristan Simas

The irony in Rust is especially sharp: the borrow checker goes to great lengths to eliminate memory-safety bugs, yet banning stateful inheritance forces teams into manual field duplication, forwarding boilerplate, and macro-generated copies, expanding the exact surface area where duplicated state invariants can silently drift out of sync. • Haskell: Type classes provide multiple nominal contracts via superclass constraints and multiple stateless defaults, but carry no inherited instance state [62]. In typed functional languages, object encodings instead complement abstract data types [23, 81]. • Go and TypeScript: Go allows multiple struct embeddings, subject to same-name field or method ambiguity [110] (Theorem 4.4). However, promoted methods bind the embedded receiver rather than dispatching through the outer struct, matching Proposition 4.19’s wrapper default rather than open-recursion inheritance. Its structural interfaces still need manual seal methods to block unwanted matches, so Java and Go are incomparable: neither beats the other on every count. TypeScript pairs structural types (needing manual brands for identity) with single-chain implementation inheritance, dropping two independent rungs at once and paying both the identity-key tax and the single-inheritance floor plus quadratic frozen-hierarchy debt. • Python, C++, Scala, Eiffel, CLOS, and R (S4): These sit on the top rung for both nominal contracts and state-bearing multiple code providers, forcing zero hand-written links for identities, memberships, or shared code [4, 33, 49, 104]. Three of them (Python, C++, and R) rank in the July 2026 TIOBE top ten [112]. Across every language, specified member-lookup choices stay fixed (Theorem 4.18), and overinheriting with paid removal keeps crossings costly (Theorem 4.12).

6.5

Language bans fail on their own terms

Language-design rationales. Banning a feature shrinks the menu of designs from D to D ′ ⊆ D. For the structural counts (𝑂𝑡 (𝐷), 𝐵 rep (𝐷)), untouched designs keep their exact old counts because nothing about them changed. For user time and money 𝑐, they keep their old cost whenever the language implementation absorbs the feature’s complexity once without taxing untouched designs (Corollary 6.3). By Lemma 2.1, shrinking a menu can never lower the cheapest price on it, not even summed across whole ecosystems. Writing 𝜎 (D) for the design a team picks from menu D, a ban can save money (𝑐 (𝜎 (D ′ )) < 𝑐 (𝜎 (D))) only if a cheaper design 𝑑 ′ = 𝜎 (D ′ ) in D was already rejected. That means the original choice failed to minimize cost on D, and whenever 𝜎 (D) survives the ban, it violates Sen’s Property 𝛼 [98].99 Over a sequence of updates 𝜎1 (D), 𝜎2 (D), . . . , any team that learns to approach the best design in D (lim𝑡 →∞ 𝑐 (𝜎𝑡 (D)) = min D 𝑐) beats a ban that cuts out the true optimum (min D ′ 𝑐 > min D 𝑐) after a finite ramp-up. Under fixed costs, a ban stays cheaper in the long run only if something permanently blocks learning, locking in a per-update mistake cost above the ban’s penalty min D ′ 𝑐 − min D 𝑐.100 Dropping the only built-in derivation just hands the work back to programmers. Any ban defended on safety grounds must name the exact invalid states it rules out automatically that code would otherwise have to reject. Two other common defenses of bans fail just as cleanly. First, “you will not need the feature” either drops required answers, changing the specification (Corollary 4.20), or bets on a permanent tree-shape promise no algorithm can check in general (Theorem 4.21).101 Second, trading a feature for a real safety guarantee only buys what that guarantee actually needs. Dropping general recursion buys termination; dropping multiple parents buys nothing for

OPT23-24 100 OPT25-26 101 Python’s debate over assignment expressions shows the same pattern. Resisting new syntax left developers using for y in [expr] workarounds under “No new syntax needed” [47] until Python 3.8 added := [3]. Python 3.9 still had to optimize the old workaround [85], and pinned CPython now contains 140 non-test standard-library assignment expressions [84] (Supplement §??).

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

the developer. Dhall, a configuration language whose programs always terminate, drops general recursion to guarantee termination without per-program proofs [29, 91], yet its anonymous records and type-synonym names [28] still leave it on Section 3’s structural rung. Termination changes none of those counts. Complete code sharing is just a finite declaration graph with ancestry lookup (Proposition 4.2), which any terminating language can carry directly. Indeed, Lean 4, which checks every proof in this paper, enforces termination while letting structures and type classes extend multiple parents [22, 54, 55]. By contrast, banning multiple parents removes crossing derivations, leaves every lookup conflict intact (Theorem 4.18), and forces strict-insertion repairs (Theorem 4.15). None of the Java, Go, or Rust design rationales measures any comparison or proves any automatic safety exclusion [42, 53, 109]; indeed, the official Rust book justifies omitting inheritance by citing over-bundled parent classes (avoidable factoring excess 𝑒𝐻 ) and the inflexibility of single inheritance itself [53]. Worse, reaching semantic completeness does not require reinventing language design: C++, Eiffel, and CLOS already sat on the top rung in the 1980s, and adding native multiple-parent derivation to Java, Go, or Rust is a conservative, backwards-compatible extension (Corollary 6.3). Single inheritance does not eliminate the diamond problem; it forces manual wiring for every multi-parent gap whether a collision exists or not, whereas multiple inheritance isolates manual work to actual collisions (Theorem 4.18). Multiple-inheritance languages handle those collisions directly rather than banning multi-parent derivation. Python’s C3 linearization resolves most collisions automatically with one deterministic, order-preserving global rule, and rejects inconsistent parent orders instead of guessing. Even when a single global rule does not express the right semantics for a specific collision, you do not have to fall back to repeating manual fixes. A class-, attribute-, or method-specific resolution rule can be defined once on a shared ancestor, metaclass, or lookup hook (Supplement Table ??), so subclasses inherit the automated rule too.102 Because metaclasses are themselves classes, the same mechanism applies recursively at higher abstraction levels whenever recurring resolution patterns justify amortizing them. None of this is unnatural. Even in biology, inheritance is not strictly a tree: hybridization and gene sharing form DAGs, and forcing them into a single-parent tree makes shared traits look like independent duplicates, just as single inheritance forces duplicate forwarding in code. And when two biological parents supply competing values for the same trait, nature does not rely on one universal collision rule for every gene: different traits use different rules, such as dominant and recessive genes or blending, and those rules are themselves inherited. Any remaining comprehension or MRO-reasoning cost is not priced at zero: learning the rules is a finite setup cost 𝐾𝑎 , and only an irreducible per-update overhead that persists after learning can enter 𝑟 𝑎 in Corollary 6.2, where defending a ban requires showing 𝑟 𝑎 ≥ 𝑞 against the forced workaround bill. By Lemma 2.1, a ban lowers cost only if practitioners never learn to pick a cheaper design already on the menu. Banning multiple inheritance to protect junior developers therefore bets that teams cannot learn, while billing every experienced engineer and every future release a permanent slop tax instead. Every cost argument for a ban therefore makes a claim about every future version, and each reads that claim off the present: the gap is zero today (Theorem 4.15), the tests pass today (Corollary 4.10), two providers look identical today (Theorem 4.8), the feature goes unused today (Theorem 4.21), or practitioners misuse it today (Corollary 6.2). Maintenance happens across versions, so none of those five observations settles the future. The claim that switching costs more than an existing workaround is absent from this list because it does not argue for a ban. It concedes that the restricted design costs more and disputes only the cost of migrating to the feature. With the feature available, a team that chooses not to migrate simply keeps its existing design at the same cost (Corollary 6.3).

RBF1, RBF3, RBF4

Tristan Simas

So the burden of proof is one-sided. Allowing multiple parents needs zero forecast: every oneparent design stays on the menu at its exact old structural counts and (with native complexity absorbed by the language implementation) its old operating cost. By Lemma 2.1, the best design can never get worse. Defending a ban needs an impossible forecast. Staying restricted beats switching at horizon 𝑛 only if cumulative workaround costs stay below switch costs (𝑞 𝐵 rep (𝑛) ≤ 𝐾𝑎 + 𝑟 𝑎 𝑛) across every horizon the codebase lives to. Its defender has to bound every future specification change, even though checking permanent tree shape is undecidable (Theorem 4.21) and finding the nearest tree for one finite table is already NP-hard.103 Formalizing the Blub paradox. Graham’s Blub paradox observes an asymmetry along any power continuum [43]: looking down, programmers immediately see what weaker languages lack; looking up, they mistake unfamiliar features for unnecessary complexity. Critics have long dismissed Blub as taste because every general-purpose language is Turing-complete. Figure 1 turns that essay into a theorem. Replace raw expressiveness with maintenance counts (𝑂𝑡 , 𝐵 rep ), and the hierarchy becomes strict and machine-checked. Looking down from your rung, missing derivations show up as obvious boilerplate. Looking up, your own wrappers, delegation helpers, and manual tags have hardened into “normal idioms,” so the feature that deletes them looks gratuitous. By Lemma 2.1, stepping up never removes a single design from your current rung. Staying down keeps billing 𝑑 ↓ > 0 and 𝐵 rep (𝑛) ≥ 𝑛 whether you notice the bill or not.104 Popularity proves neither lower cost nor automatic safety. It also makes preference and usability studies self-reinforcing: banning a feature removes it from tooling, curricula, and daily practice, inflating upfront unfamiliarity (𝐾𝑎 ), so surveying developers inside ecosystems that already banned the feature measures the effect of the ban rather than an intrinsic cost of the feature.

6.6

The workaround is a subscription

A naive decision ledger misses the recurring cost. A decision ledger that counts the one-time switch cost 𝐾 and ignores the workarounds it deletes makes switching always look bad, no matter how expensive repairs get. Count the workarounds, and switching wins after ⌊𝐾/𝑞⌋ + 1 updates on Theorem 4.15’s evolution sequence for every positive repair price 𝑞 > 0, with zero assumptions about programmer psychology (Supplement §??). Take our checked pair of programs: one treeshaped and one crossing, with identical passing runs and identical ancestry. A ledger that rewards only visible output ranks the crossing program (workaround included) above the tree-shaped one whenever the output credit is positive and below one repair price. The maintenance ledger flips the order. Higher repair prices just move the crossover earlier.105 Training, migration, and familiarity enter cleanly as finite setup 𝐾𝑎 , while any irreducible per-update overhead enters as 𝑟 𝑎 . Allowing the switch keeps every stay-as-is policy on the menu, so it cannot raise the best cost (Supplement §??). Discounting future costs adjusts present value without reducing the underlying counts (Supplement §??). Removal feeds itself. Dropping the next feature down Figure 1 never lowers the count of handwritten facts and strictly raises it whenever that feature was in use. Any policy that bans a language feature whenever it sees outside boilerplate keeps its own trigger alive and ratchets all the way down to the structural-only rung within four removals. Higher programmer skill lowers the price per occurrence without changing the ratchet or its destination (Supplement §??).106

Corollary 6.2 (The workaround is a subscription) 107 . On the program evolution in Theorem 4.15, every one-parent policy supplying the required pairs has 𝐵 rep (𝑛) ≥ 𝑛. Fix a physical procedure covering every counted obligation, including standing routes, with each additional operation costing at least

OPT12, OPT14 104 OPT4, OPT13, OPT20, CSD1-2 OPT27-34, BWR37-39, BWR45-49, BWR63

INC1-9

CSD1-8

IPE23-27, NRH6, OPT3-16,

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

𝑞 0 > 0 and covering at most 𝑏 > 0 obligations. Its cost is at least 𝑞 𝐵 rep (𝑛), with 𝑞 = 𝑞 0 /𝑏 > 0 even after batching (parked-top policy: Supplement §??; pricing: §?? and Theorem ??). Net of common costs, a workable adoption plan 𝑎 costs at most 𝐾𝑎 + 𝑟 𝑎 𝑛 through 𝑛 updates, with finite setup 𝐾𝑎 and recurring rate 𝑟 𝑎 . Switching is strictly cheaper whenever 𝑟 𝑎 < 𝑞 and 𝑛 > 𝐾𝑎 /(𝑞 −𝑟 𝑎 ), so one parent is not optimal. Proof: Supplement §§??–??.

Corollary 6.2 covers every way of switching: training, supervised rollout, implementation, or migration. Whenever a workable switch keeps its recurring cost 𝑟 𝑎 below the workaround’s repair price 𝑞, switching becomes strictly cheaper from update ⌊𝐾𝑎 /(𝑞 −𝑟 𝑎 )⌋ +1 onward. Every one-parent policy costs strictly more from there on. In the other direction, under fixed costs, staying restricted is no worse in the long run if and only if 𝑟 𝑎 ≥ 𝑞 forever. That means the team never stops paying the mistake or adoption tax and never learns to pick the cheaper design (the exact dynamic converse of Lemma 2.1). Outside degenerate regimes (a short fixed horizon 𝑛 ≤ 𝐾𝑎 /(𝑞 − 𝑟 𝑎 ), a codebase that stops evolving across crossings, or a team that permanently fails to learn so 𝑟 𝑎 ≥ 𝑞 forever), banning completeness has no non-degenerate economic justification. Wiring this accounting directly to our structural lower bound closes the “future maintenance is discounted” objection too. On any history whose specification crosses at every update (𝑑 ↓ (𝑛) ≥ 1), every sound one-parent design carries forced outside pairs at every step. On Theorem 4.15’s tree-shaped update sequence, every one-parent policy hits an unconditional fork at every update. Ancestry-only policies delete a parent edge carrying a still-required pair (𝛿 ≥ 𝑛), paying 𝑞 per update with no protocol assumption. Policies that park pairs outside inheritance still carry them even though every version fits a tree (𝜋 ≥ 𝑛), paying 𝑞 per update under any procedure covering standing routes (Corollary 6.2). Multiple parents avoid both and pay zero outside tax. Under either priced branch, cumulative manual maintenance beats any finite upfront switch cost 𝐾𝑎 from update ⌊𝐾𝑎 /𝑞⌋ + 1 onward. Discounting future updates does not remove that crossover. Under a geometric discount factor 𝛽 ∈ [0, 1), the infinite-horizon discounted tax on such a history is at least 𝑞/(1 − 𝛽). Whenever 𝑞/(1 − 𝛽) > 𝐾𝑎 , staying on single inheritance has strictly negative net present value. More generally, when the specification crosses on a subset 𝐽 ⊆ N of updates, discounted manual maintenance is at Í Í least 𝑞 𝑛∈ 𝐽 𝛽 𝑛 . Staying restricted loses whenever 𝑞 𝑛∈ 𝐽 𝛽 𝑛 > 𝐾𝑎 (Supplement §??).108 Corollary 6.3 (More options never hurt if the old ones stay) 109 . Suppose a language adds a feature while keeping every old valid design, history, cost, and required answer (identity, membership, code sharing, and lookup) unchanged. Because every old choice stays available, the cheapest design cannot become more expensive (Lemma 2.1). Adding multiple parents strictly lowers outside work at crossings (Corollary 4.13) and cuts repairs at strict insertions (Theorem 4.15(0)).

Notice who pays for a language feature: the language designer absorbs its implementation complexity once inside the compiler or runtime, rather than taxing surviving user designs that never touch it. Teams that switch pay its explicit setup and recurring costs 𝐾𝑎 and 𝑟 𝑎 (Corollary 6.2), while untouched designs keep both their exact structural counts (𝑂𝑡 (𝐷) and 𝐵 rep (𝐷)) and their old operating costs. Any codebase-wide reading, code-review, or static-analysis externality imposed on modules that never use multiple parents enters 𝑟 𝑎 only to the extent that it recurs on every update even after one-time onboarding (𝐾𝑎 ). That turns the externality objection into a permanent inequality (𝑟 𝑎 ≥ 𝑞 across every future update) that the Java and Go rationales never establish against the forced workaround bill 𝑞 𝐵 rep (𝑛). By contrast, Python 2.3’s transition to C3 MRO changed lookup orders and rejected previously valid hierarchies, making it a breaking change [99].

OPT1, OPT9-12, OPT16, OPT27-32

OPT13, OPT20, CSD1-8, SIN1-5, IPE21-28

Tristan Simas

6.7
