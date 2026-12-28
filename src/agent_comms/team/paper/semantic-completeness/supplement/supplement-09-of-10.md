# Semantic Completeness for Correct Maintenance — Supplementary Material

Paper1 (TOSEM submission) supplement, converted to text: part 9 of 10. Read the parts in order. Figures and tables are PNG files in `figures/`.

Tagged prose (main text, p. 5): In evolving data schemas, deleting a field can make two separately declared types look identical while still needing different handling. A decoder reading only the visible record works across all reachable values if and only if identical-looking meanings always need the same answer. That is the exact rule for safe field deletion: you can delete a field safely if and only if no two meanings needing different handling become indistinguishable. Once visible fields merge two meanings, no helper computed from those fields alone can split them again; an explicit nominal key can. Only reachable states count, though leaked state or hidden side channels widen what a decoder can see. Keeping an identity key restores exact decoding whenever identical visible fields with the same key always require the same answer. The key outlives deleted fields and keeps cases apart after visible records collide (Supplement §3).

BWR3-4

Tagged prose (main text, p. 5): In evolving data schemas, deleting a field can make two separately declared types look identical while still needing different handling. A decoder reading only the visible record works across all reachable values if and only if identical-looking meanings always need the same answer. That is the exact rule for safe field deletion: you can delete a field safely if and only if no two meanings needing different handling become indistinguishable. Once visible fields merge two meanings, no helper computed from those fields alone can split them again; an explicit nominal key can. Only reachable states count, though leaked state or hidden side channels widen what a decoder can see. Keeping an identity key restores exact decoding whenever identical visible fields with the same key always require the same answer. The key outlives deleted fields and keeps cases apart after visible records collide (Supplement §3).

IDD1-7, NHF3-4, NHF11

Tagged prose (main text, p. 6): Because a semantically complete language still allows forwarding, registries, and code generation, every rung satisfies Dm ⊆ D. That puts every feature side by side on the same scale (Lemma 2.1). The repair count Brep sums two concrete items across updates: deleted parent edges that break a path carrying a still-required pair, plus missing or removed pairs at both ends of each update. An unchanged missing pair still counts at each endpoint because the language is not deriving it. Every update leaves an active obligation on code, tooling, or verification to keep that outside route consistent with the updated provider (§4.4, §6.6), whereas native inheritance enforces it automatically; Theorem 4.14(4) separately proves δ + π ≥ n counting each update at most once. The evolution history itself fixes how required facts change.

BPI1, BWR37-39, BWR57, INT1-7, OPT21-22

Tagged prose (main text, p. 7): Once nominal identities are fixed, multiple contract and implementation parents hit zero on every count for every finite declared supply history, including removals. Every lower rung fails on single-version examples (Corollary 4.12; Supplement §4.5).

MGH9-11, SCT9, UMS1-5

Manuscript claim

Lean handle

Tagged prose (main text, p. 7): Every lower bound in this paper takes a fixed finite table before any language feature is chosen. Changing that table changes the specification rather than beating the bound (Corollary 4.19). No algorithm can certify all and only tree-shaped futures (Theorem 4.20). Even between two tree-shaped versions, strict insertion forces one-parent repair (Theorem 4.14(0)). Fixing the table means naming three things: where each required fact is declared, which classes must and must not get it, and which implementations can evolve independently and must stay distinct providers. Unknown or external cases stay unscored; adding them requires recomputing the table and its gap. Section 5 recovers these tables directly from pinned source code.

BWR43-44, BWR54, IPE21-28, SCT2, SCT32, SDN1

Tagged prose (main text, p. 8): Once a supported change adds a same-looking meaning with different behavior, structural checks break and have to be replaced. A nominal naming rule already keeps them apart with no edit. Starting from no declaration, writing nominal identity up front takes one addition. Starting structural and adding nominal evidence later takes two additions, and replacing structural checks with nominal ones takes three changes (two additions and one removal; Supplement §3). Trying to defer keys by budgeting for later key rewrites has an exact price too. Suppose an adversary can reveal an arbitrary nonoverlapping pairing (matching) of colliding meanings among n ≥ 2 meanings, and your repair budget lets you rekey at most r individual meanings afterward within a fixed palette of key values (assigning each rekeyed meaning another key from that palette). You still need a palette of at least max{2, n − 2r} distinct key values up front, and with zero repair budget (r = 0), every meaning needs its own key (Supplement §3).

MRC1-9

Tagged prose (main text, p. 8): Because a single shared default key requires no extra maintained name, a nonempty relation needs χ(Greq ) − 1 extra names beyond one constant key. When packages maintain separate key namespaces, the total is the sum of each package’s χ − 1 extra names, which can differ from χ − 1 of the pooled graph.

EVO40

Tagged prose (main text, p. 8): Finite schema policies can be checked directly, but open-ended generators cannot. Unsafe histories have finite colliding examples, yet deciding whether a generator stays collision-free forever is as hard as deciding that a program never halts (co-r.e.-complete), even with just two meanings and finite visible records . That undecidability holds for every fixed key budget B ≥ 1 (allowing at most B meanings to share a record) and even when every generator is guaranteed to terminate. A termination proof does not make safe erasure decidable. Supplement §§5–7 give fixed-field constructions and known-schema bounds.

UND19-22, UND42-43

Tagged prose (main text, p. 8): Finite schema policies can be checked directly, but open-ended generators cannot. Unsafe histories have finite colliding examples, yet deciding whether a generator stays collision-free forever is as hard as deciding that a program never halts (co-r.e.-complete), even with just two meanings and finite visible records . That undecidability holds for every fixed key budget B ≥ 1 (allowing at most B meanings to share a record) and even when every generator is guaranteed to terminate. A termination proof does not make safe erasure decidable. Supplement §§5–7 give fixed-field constructions and known-schema bounds.

DEC1, UND23-30, UND40

Tagged prose (main text, p. 8): The gap between today’s snapshot and history can be exponential. In one sharp construction with N = 2k meanings, k + k2 Boolean fields distinguish every meaning today, and any single supported field deletion leaves at most two meanings looking alike. Yet every pair of meanings collides under some supported deletion, forcing all N meanings to carry distinct keys (Supplement §6).

FLD1-8, PST1-4

Tagged prose (main text, p. 9): Declarations expose distinctions; they do not manufacture them. Reconstructing conflict graphs from sampled historical versions can only miss unseen collisions, so every key count below is an exact lower bound on the full history.

EVO38-39

Tagged prose (main text, p. 9): Across every supported change, nominal identity never needs more extra keys than structural identity. Any look-alike pair needing different handling makes that advantage strict.

HVD3-4, HVD7

Manuscript claim

Lean handle

Tagged prose (main text, p. 10): We represent a program’s code-reuse requirements as a table Rreq . Its rows are independently evolving shared implementations, its columns are classes, and an entry (f, c) ∈ Rreq means class c needs implementation f . The program’s supported changes fix this table uniquely (Proposition 4.21). Contract parents (such as interfaces) supply no code. Single implementation inheritance puts every class’s code providers on one ancestor chain, whereas multiple inheritance lets a class inherit from separate providers (neither inheriting from the other). Whenever removing an inheritance path leaves a class without code it still needs, programmers or tooling have only two choices: forward the missing pair by hand, or over-inherit and remove an unwanted pair.

DEC5-6

Tagged prose (main text, p. 11): When class c does not inherit implementation f , a forwarding map φ(f, c) routes c to a target class v that inherits provider of . Class c therefore receives implementation f either by inheriting of natively, or by forwarding to a class v that inherits it. Per-pair forwarding, non-propagating registries, adapters, and generated routes all supply missing pairs outside inheritance. Native delegation features have their own fixed limits: Kotlin’s by forwards an interface with one declaration, and Rust’s Deref follows a single target chain . Stein models delegation as inheritance , whereas per-pair delegation here is outside supply counted in the lower bound. Copying a provider’s code body into a consumer also supplies a pair outside the original provider’s ancestry; pasting the body does not make the consumer inherit the provider (Theorem 4.7).

BWR31-32

Tagged prose (main text, p. 11): An unoverridden method added to a code provider reaches every consumer class automatically if and only if that provider has zero pairs left outside inheritance. Otherwise, forwarding code or a shared forwarding rule has to cover the missing classes. In Figure 2, adding a method to ByteReceiveStream reaches both the file reader and the buffered reader automatically. After converting to one parent, adding a method to _BaseFileStream reaches the writer directly, but reaches the file reader only if its forwarding code or rule handles it.

NHF1, NHF20, NHF22, NHF25-28

Tagged prose (main text, p. 11): An unoverridden method added to a code provider reaches every consumer class automatically if and only if that provider has zero pairs left outside inheritance. Otherwise, forwarding code or a shared forwarding rule has to cover the missing classes. In Figure 2, adding a method to ByteReceiveStream reaches both the file reader and the buffered reader automatically. After converting to one parent, adding a method to _BaseFileStream reaches the writer directly, but reaches the file reader only if its forwarding code or rule handles it.

NHF23-24

Tagged prose (main text, p. 12): The ancestry gap is the fewest required pairs that a sound one-parent hierarchy must leave outside inheritance. Equivalently, keep as many required pairs as possible while keeping their class groups tree-shaped, and count the rest: [displayed formula] Every deleted 1 in the table is an implementation a class still needs but no longer inherits, so code or tooling must write it by hand. A crossing is a geometric shape in the required groups; the gap counts the exact pairs sound one-parent ancestry cannot derive. The formula above optimizes requirement tables. Theorem 4.6 proves that every program design within its scope (including helper classes, delegation, and generators) reduces to this exact table minimum.

NHF6-9, NHF13-14, NHF20-21

Tagged prose (main text, p. 13): Contract and implementation incompleteness obey the exact same one-parent law. Forcing one hierarchy to carry both interfaces and code adds at least one outside fact for every class where the two disagree. External registries or generated tables still have to encode every omitted membership. Four concrete examples separate the steps of Figure 1: Figure 5’s identity collision, AnyIO’s crossing declared as interface memberships, any nonempty implementation table Rreq , and Figure 2’s implementation crossing.

CAP2, NHF52, OWM2, PD1, SCT31-32

Tagged prose (main text, p. 13): Even a tree-shaped table with zero static gap can force parent-edge deletion, forwarding, or removal as soon as requirements change (Theorem 4.14), and Corollary 6.2 prices that recurring bill.

BWR9, NHF8-14

Manuscript claim

Lean handle

Tagged prose (main text, p. 13): Critics of multiple inheritance usually raise three objections: which method wins on a name clash, whether two paths share one base-class state, and which initializer runs first. All three belong to the program’s specification, not to multiple inheritance. Every design that honors them pays the exact same count of lookup, sharing, and initialization choices, whether it uses multiple parents, one parent, or pure composition (Theorem 4.17; Supplement Theorem 8.1). With those state requirements fixed, multiple parents still allow every one-parent and composition design (Supplement Corollary 8.5). A shared ancestor creates a diamond, while a conflict requires competing definitions of the same name; C++ virtual bases and Python’s single instance dictionary decide state sharing. Hitting zero outside supply while meeting state-coordination rules requires a compatibility proof. In Python’s coupled lookup/initialization model, a two-class example costs exactly one outside answer (Supplement §8.1), while object layout carries its own runtime cost. Tagged prose (main text, p. 14): For independent classes, cell probabilities q00 , q10 , q01 , q11 mean neither, only A, only B, or both. With qmin = min{q10 , q01 , q11 } > 0, zero-gap probability lies between (1 − qmin )n and 3(1 − qmin )n (exact inclusion–exclusion proof: Supplement §4.9).

NHF10, NHF16, NHF19, SCI1-3

AGP1-7

Tagged prose (main text, p. 14): Tree shape decides whether one parent derives every required pair in a finite table. Yet finding the closest tree-shaped subtable is computationally hard: deciding whether deleting at most ℓ pairs removes every crossing is NP-complete (Chen et al.’s deletion-flip problem on complete 0/1 tables ). Every crossing gives a four-way branch that deletes one of its four witness pairs . Lean checks this branching step and our audit replays it (runtimes and deletion-only vs. minimum-flip details: Supplement §9.9). That NP-hard search exists only because you are trying to find the best one-parent hierarchy. Multiple parents need zero search: just add one direct parent edge per required pair.

DEC2-4, NHF31

Tagged prose (main text, p. 15): Two completely independent formalizations of outside work, counting completion steps in a derivation proof system and counting explicit forwarding entries, produce the exact same minimum on every finite relation. In short, helper classes invented only to squeeze a crossing into one ancestor chain are pure slop: even if unlimited helpers are completely free, the best sound one-parent design still leaves d↓ > 0 pairs outside inheritance at every crossing, against zero with multiple parents.

SCT14, SCT25

Tagged prose (main text, p. 17): Suppose each human action carries at most w bits of specification. Telling apart M possible outside sets takes at least ⌈⌈log2 M ⌉/w⌉ setup and update actions combined, and specifying d independently varying outside pairs takes at least ⌈d/w⌉ actions under any encoding, versus zero when shared declarations already determine them. Shifting work into setup does not lower the total, and installing a missing tool is itself a charged action (Supplement §4.2). Having a computable member-lookup function does not automatically give a computable complete-list generator either. A computable generator exists if and only if each input’s provider set is computably bounded, and a total lookup with at most one provider per input can still have no computable list generator.

CWF1-2, CWF6-9, FDC1, FDC7

Tagged prose (main text, p. 17): So far we required sound ancestry: a class may inherit only code it actually needs. What if a one-parent hierarchy instead inherits extra unwanted methods and blocks or overrides them out? Blocking an inherited method cannot legally cancel a superclass contract promise (Section 6.1), and quietly leaving an unwanted method in place changes the specification (Section 5). Here we allow removing unwanted implementation supply and charge λ ∈ N per removed pair.

BLK1-8, BWR33-36

Tagged prose (main text, p. 18): Among designs that keep the program working, multiple parents leave zero pairs outside inheritance against at least d↓ > 0 in every sound one-parent design. Price that outside work by the pair, by the batch, or with any bulk discounts. Multiple parents stay strictly cheaper on every crossing if and only if doing any outside work costs more than doing none (Supplement Theorem 4.2). On any finite table, one positive floor separates multiple parents from every sound one-parent design at once, for additive and non-additive pricing alike.

ACF1-4, BWR25-27, OPT1, PIS1-6

Manuscript claim

Lean handle

Tagged prose (main text, p. 18): Even when a snapshot has gap zero, future updates can still force deleting an old parent edge, forwarding, or removal (Theorem 4.14). Every pair wired outside inheritance also adds a configuration choice that ancestry no longer enforces automatically. Omitting either forwarding route in Figure 3 gives four configurations, only one of which is complete (while the monolith loses MixA and MixB’s separate identities). Two designs preserve the same required supply if and only if, at every reachable state t, every reachable configuration supplies every required implementation and no forbidden one (RD = Rtreq ). Having one working setup does not prove that.

NHF59-62

Tagged prose (main text, p. 19): Even when a snapshot has gap zero, future updates can still force deleting an old parent edge, forwarding, or removal (Theorem 4.14). Every pair wired outside inheritance also adds a configuration choice that ancestry no longer enforces automatically. Omitting either forwarding route in Figure 3 gives four configurations, only one of which is complete (while the monolith loses MixA and MixB’s separate identities). Two designs preserve the same required supply if and only if, at every reachable state t, every reachable configuration supplies every required implementation and no forbidden one (RD = Rtreq ). Having one working setup does not prove that.

BWR40-41

Tagged prose (main text, p. 19): Suppose m routes outside inheritance can each be omitted independently. Any checker that accepts the complete configuration and catches every single omission must inspect every route: at least ⌈m/b⌉ probes of capacity b per deployment, multiplied by N across N deployments. Native inheritance, or a generator proved complete, needs zero such probes (Supplement §4.4).

CAA1-7

Tagged prose (main text, p. 21): Pure composition obeys this exact same bound, and Proposition 4.16 bounds the work needed to supply the piling-up pairs. A frozen hierarchy that fits today’s requirements keeps only a fixed number of valid inherited pairs. As requirements grow, its share of required answers drops at every addition, and any view storing at most M answers covers at most M/|Rtreq | of them (Supplement §4.3). Even parking top permanently outside ancestry avoids deletions and route edits only by leaving n + 2 pairs outside inheritance at every version, missing the zero-outside optimum (rechecking those routes at every update is a separate protocol choice; Supplement §4.3; Corollary 6.2).

SCT40-45

Tagged prose (main text, p. 21): New behavior is defined once at its source; slop is code that restates facts native features would derive from that source. Dynamic rules (metaclasses, descriptors, __getattribute__, or generated ancestry) can reuse a rule if and only if equal inputs always need equal results. Needing a different result on the same input forces a rule change (exact minimum: Supplement §13.3). Also, being able to answer whether class c gets implementation f does not mean you can list every provider of c (Supplement §13.2), and grouping or generating routes never lowers the ancestry gap.

RBF3-6

Tagged prose (main text, p. 21): New behavior is defined once at its source; slop is code that restates facts native features would derive from that source. Dynamic rules (metaclasses, descriptors, __getattribute__, or generated ancestry) can reuse a rule if and only if equal inputs always need equal results. Needing a different result on the same input forces a rule change (exact minimum: Supplement §13.3). Also, being able to answer whether class c gets implementation f does not mean you can list every provider of c (Supplement §13.2), and grouping or generating routes never lowers the ancestry gap.

BWR1-2, BWR8-9, BWR12, SCT24-25, SDN13-17

Tagged prose (main text, p. 22): Family polymorphism deliberately couples related types so they vary together : choosing a coarser unit of change alters the implementation groups or Rreq , rather than lowering the gap of the original table. Helper classes can bundle outside pairs into rectangles , but Theorem 4.6 still fixes the fewest missing pairs.

BWR3-8, BWR12-18, BWR31-32, NHF29-30, NHF47-48, SDN13-17

Manuscript claim

Lean handle

Tagged prose (main text, p. 23): The reduction is direct: at version t, simulate program e(0) for t steps, emitting non-overlapping one-class sets while it is still running and emitting the fixed crossing if it halts. Every snapshot is trivial to check, yet the stream stays tree-shaped forever if and only if e(0) never halts (Rice’s theorem gives the broader context ). So any sound computable checker (one that never approves an unsafe stream) must reject or leave uncertified some permanently tree-shaped stream, even if another generator for the same sequence is certifiable. Meanwhile, forwarding, registries, and adapters supply a crossing’s missing pairs without changing Rreq or restoring native inheritance.

UND39

Tagged prose (main text, p. 23): Passing tests cover only the states they run; test coverage is complete if and only if |V \ T | = 0, which needs a separate proof. Deciding whether even a single-state test is complete over a fixed computable trace family is equally undecidable (co-r.e.-complete; Supplement §4.1). Prepend one tree-shaped snapshot to Theorem 4.20’s stream and test only that first version. The test always passes, and it is complete if and only if every later version stays tree-shaped, which is the exact problem Theorem 4.20 proves undecidable.

TST1-10

Tagged prose (main text, p. 25): Even if we narrow the specification strictly to public methods, requiring every selected public method (including Python dunders) to resolve to its original concrete provider, the 20 audited projects still force 9,590 provider–class pairs, with a certified exact gap of 457 under sound one-parent ancestry (Table 2; Supplement §9.8.1).

APC1-2

Tagged prose (main text, p. 26): The totals in Table 4 keep providers and replicas distinct (Proposition 4.1; Theorems 4.6 and 4.7). In the recorded optimal one-parent designs, 356 of 739 outside pairs (48.2%) come from state-bearing providers: providers that (themselves or via resolved ancestors) declare nonempty __slots__ or assign instance attributes. Stateless default methods (as in Java and C# interfaces) cannot supply instance state. Even if we make every stateless provider free and re-optimize only the state-bearing providers on one sound stateful chain, keeping each implementation together with its state, state-bearing code alone still forces a certified exact gap of 236 outside pairs (Supplement §9.8.2).

SRA1-2

Tagged prose (main text, p. 27): Even if we group missing pairs into the fewest possible bundles, defined as rectangles of implementations paired with classes needing all of them (the minimum biclique cover ), the recorded SQLAlchemy design still needs 59 bundles. A Lean-checked LRAT certificate rules out 58 (other optimal hierarchies may differ; Supplement §9.1). Because each bundle covers missing pairs, enabling bundles independently creates 259 distinct configurations, of which only one is complete (Theorem 4.13). Table 5 lists the first five displaced pairs in lexicographic order alongside every concrete method each provider supplies. Any forwarding replacement has to cover all of those methods while the provider stays their source of truth.

HCC1-2

Tagged prose (main text, p. 29): Next, we relax exact supply in two ways (Table 6). First, allowing unwanted inherited pairs to be removed at unit cost (the same as forwarding a missing pair) gives a source-class minimum in 646–718 (solver lower bound; checked design upper bound) versus the sound minimum of 739. Second, marking each pair required, forbidden, or tolerated (allowed to be inherited or omitted for free) lowers the gap by at most t when t omitted pairs are tolerated. The reported lower bounds hold no matter which unrequired classes are tolerated within each provider’s allowance (Supplement §9.9).

TOL4, TOL6

Tagged prose (main text, p. 31): For implementation supply alone, classes needing the same providers can share a supply node, and a class needing a subset of those providers can sit above them as a supply parent. Grouping code supply neither decides interface membership nor erases distinct type identities,

BWR14, BWR17, RCN1-7, SCT18

Tagged prose (main text, p. 32): Type identity and code supply are completely separate problems. Even when every implementation is inherited natively with gap zero, m pairwise confusable record meanings still force m − 1 extra identity keys (Theorem 3.2). Going the other way, giving every class its own nominal name does not remove a single implementation crossing. The h × h row–column family needs zero extra identity keys and still forces h(h − 1) outside implementation pairs. Because passing tests and ancestry alone hide hand-wired routes, recovering the true table Rreq always requires reading ancestry, removals, and outside routes together (Corollary 4.10).

AVG1-7, EVO17, EVO23-30, EVO40, NHF15, NHF28

Manuscript claim

Lean handle

Tagged prose (main text, p. 32): Type identity and code supply are completely separate problems. Even when every implementation is inherited natively with gap zero, m pairwise confusable record meanings still force m − 1 extra identity keys (Theorem 3.2). Going the other way, giving every class its own nominal name does not remove a single implementation crossing. The h × h row–column family needs zero extra identity keys and still forces h(h − 1) outside implementation pairs. Because passing tests and ancestry alone hide hand-wired routes, recovering the true table Rreq always requires reading ancestry, removals, and outside routes together (Corollary 4.10).

BWR12, BWR29-30, BWR37-39, BWR42, NPS1-9, OLC1-5, OLC7-8, SCT1-9, SCT33-34

Tagged prose (main text, p. 34): A decision ledger that counts the one-time switch cost K and ignores the workarounds it deletes makes switching always look bad, no matter how expensive repairs get. Count the workarounds, and switching wins after ⌊K/q⌋ + 1 updates on Theorem 4.14’s evolution sequence for every positive repair price q > 0, with zero assumptions about programmer psychology (Supplement §4.3). Take our checked pair of programs: one tree-shaped and one crossing, with identical passing runs and identical ancestry. A ledger that rewards only visible output ranks the crossing program (workaround included) above the tree-shaped one whenever the output credit is positive and below one repair price. The maintenance ledger flips the order. Higher repair prices just move the crossover earlier. Training, migration, familiarity, and installed base enter cleanly as Ka and ra . Allowing the switch keeps every stay-as-is policy on the menu, so it cannot raise the best cost (Supplement §4.6). Discounting future costs adjusts present value without reducing the underlying counts (Supplement §4.8).

INC1-9

## References

[Aldrich and Donnelly(2004)] Jonathan Aldrich and Kevin Donnelly. 2004. Selective Open Recursion: Modular Reasoning about Components and Inheritance. In Proceedings of the 2004 Workshop on Specification and Verification of Component-Based Systems. 26–31. https://www.cs.cmu.edu/~aldrich/papers/savcbs04.pdf [Angelico et al.(2018)] Chris Angelico, Tim Peters, and Guido van Rossum. 2018. PEP 572: Assignment Expressions. Python Enhancement Proposals. https://peps.python.org/pep-0572/ Introduced in Python 3.8. [ANSI Common Lisp(1996)] ANSI Common Lisp. 1996. Common Lisp HyperSpec: Method Selection and Combination. Common Lisp HyperSpec, Section 7.6.6. https://www.lispworks.com/documentation/HyperSpec/Body/07_ ffb.htm Accessed 2026-08-21. [Apple(2026a)] Apple. 2026a. Swift Compiler Diagnostic: Multiple Inheritance. Swift Documentation. https: //docs.swift.org/compiler/documentation/diagnostics/multiple-inheritance/ Accessed 2026-08-20. [Apple(2026b)] Apple. 2026b. The Swift Programming Language: Protocols. Swift Documentation. https://docs. swift.org/swift-book/documentation/the-swift-programming-language/protocols/ Accessed 2026-08-20. [Bar-Noy et al.(1992)] Amotz Bar-Noy, Rajeev Motwani, and Joseph Naor. 1992. The Greedy Algorithm Is Optimal for On-Line Edge Coloring. Inform. Process. Lett. 44, 5 (1992), 251–253. doi:10.1016/0020-0190(92)90209-E [Barrett et al.(1996)] Kim Barrett, Bob Cassels, Paul Haahr, David A. Moon, Keith Playford, and P. Tucker Withington. 1996. A Monotonic Superclass Linearization for Dylan. In Proceedings of the 11th ACM SIGPLAN Conference on Object-Oriented Programming, Systems, Languages, and Applications. ACM, 69–82. doi:10.1145/ 236337.236343 [Bayer(2013)] Mike Bayer. 2013. Honor the Python Method Resolution Order in Instrumented Collections. SQLAlchemy commit 2c425c9680b8. https://github.com/sqlalchemy/sqlalchemy/commit/ 2c425c9680b813952254292c5d1ee8e234b6f53a Accessed 2026-08-22. [Becker(1962)] Gary S. Becker. 1962. Investment in Human Capital: A Theoretical Analysis. Journal of Political Economy 70, 5, Part 2 (1962), 9–49. doi:10.1086/258724 [Bennett(2003)] Charles H. Bennett. 2003. Notes on Landauer’s Principle, Reversible Computation, and Maxwell’s Demon. Studies in History and Philosophy of Modern Physics 34 (2003), 501–510. https://arxiv.org/abs/ physics/0210005v2 [Bertsekas(2015)] Dimitri P. Bertsekas. 2015. Dynamic Programming and Stochastic Control, Lecture 2: The Basic Problem, Principle of Optimality, The General Dynamic Programming Algorithm, State Augmentation. MIT OpenCourseWare, course 6.231, Fall 2015. https://ocw.mit.edu/courses/ 6-231-dynamic-programming-and-stochastic-control-fall-2015/resources/mit6_231f15_lec2/

[Bloch(2018)] Joshua Bloch. 2018. Effective Java (3rd ed.). Addison-Wesley. Items 18–19. [Boehm(1984)] Barry W. Boehm. 1984. Software Engineering Economics. IEEE Transactions on Software Engineering SE-10, 1 (1984), 4–21. doi:10.1109/TSE.1984.5010193 [Boehm and Sullivan(2000)] Barry W. Boehm and Kevin J. Sullivan. 2000. Software Economics: A Roadmap. In Proceedings of the Conference on the Future of Software Engineering. ACM, 319–343. doi:10.1145/336512.336584 [Chen et al.(2006)] Duhong Chen, Oliver Eulenstein, David Fernández-Baca, and Michael Sanderson. 2006. MinimumFlip Supertrees: Complexity and Algorithms. IEEE/ACM Transactions on Computational Biology and Bioinformatics 3, 2 (2006), 165–173. doi:10.1109/TCBB.2006.26 [Chiuchiù et al.(2018)] D. Chiuchiù, M. López-Suárez, I. Neri, M. C. Diamantini, and L. Gammaitoni. 2018. Cost of Remembering a Bit of Information. Physical Review A 97, 5 (2018), 052108. doi:10.1103/PhysRevA.97.052108 [Cook and Palsberg(1994)] William R. Cook and Jens Palsberg. 1994. A Denotational Semantics of Inheritance and Its Correctness. Information and Computation 114, 2 (1994), 329–350. doi:10.1006/inco.1994.1090 Preliminary version in OOPSLA 1989, pages 433–443. [Cunningham(1992)] Ward Cunningham. 1992. The WyCash Portfolio Management System. In Addendum to the Proceedings on Object-Oriented Programming Systems, Languages, and Applications (OOPSLA ’92 Addendum). ACM, 29–30. doi:10.1145/157709.157715 [Eclipse Foundation(2026a)] Eclipse Foundation. 2026a. Eclipse Platform API: IAdapterManager. Eclipse Platform Documentation. https://help.eclipse.org/latest/topic/org.eclipse.platform.doc.isv/reference/api/ org/eclipse/core/runtime/IAdapterManager.html Documents the registry of adapter factories; accessed 202608-26. Foundation. 2026b. Eclipse Platform Extension Point: [Eclipse Foundation(2026b)] Eclipse org.eclipse.core.runtime.adapters. Eclipse Platform Documentation. https://help.eclipse.org/ latest/topic/org.eclipse.platform.doc.isv/reference/extension-points/org_eclipse_core_runtime_ adapters.html Accessed 2026-08-26. [Ecma International(2006)] Ecma International. 2006. ECMA-367: Eiffel, Analysis, Design and Programming Language. https://www.ecma-international.org/wp-content/uploads/ECMA-367_2nd_edition_june_2006.pdf Feature adaptation and multiple inheritance; accessed 2026-08-21. [Ecma International(2026)] Ecma International. 2026. ECMAScript Language Specification: Ordinary Object Internal Slots. ECMA-262 living specification. https://tc39.es/ecma262/multipage/ ordinary-and-exotic-objects-behaviours.html Each ordinary object has one [[Prototype]] slot; accessed 2026-08-24. [Felleisen(1991)] Matthias Felleisen. 1991. On the Expressive Power of Programming Languages. Science of Computer Programming 17, 1–3 (1991), 35–75. doi:10.1016/0167-6423(91)90036-W [Go Project(2026)] Go Project. 2026. Go API Checker Data. Go 1.26.4 source distribution. https://github.com/ golang/go/blob/a9ce111d580581fb925ae88f125c69b7d93504ea/api/README [Graham(2001)] Paul Graham. 2001. Beating the Averages. Essay derived from a talk at the 2001 Franz Developer Symposium. https://www.paulgraham.com/avg.html Revised April 2003; accessed 2026-08-26. [Houben(2018)] Stephan Houben. 2018. Re: Temporary Variables in Comprehensions. python-ideas mailing list, 15 February. https://mail.python.org/pipermail/python-ideas/2018-February/048975.html [Isakova(2020)] Svetlana Isakova. 2020. Kotlin 1.4-M3: Generating Default Methods in Interfaces. https: //blog.jetbrains.com/kotlin/2020/07/kotlin-1-4-m3-generating-default-methods-in-interfaces/ Describes method bodies supported before JVM default methods; accessed 2026-10-06. [ISO C++ Working Group(2023a)] ISO C++ Working Group. 2023a. Working Draft, Standard for Programming Language C++: Initializing Bases and Members. Working Draft N4950, section class.base.init. https: //timsong-cpp.github.io/cppwp/n4950/class.base.init [ISO C++ Working Group(2023b)] ISO C++ Working Group. 2023b. Working Draft, Standard for Programming Language C++: Multiple Base Classes and Virtual Functions. Working Draft N4950. https://timsong-cpp. github.io/cppwp/n4950/class.mi Sections class.mi and class.virtual; accessed 2026-08-21. [JetBrains(2016)] JetBrains. 2016. Kotlin 1.0 Released: Pragmatic Language for JVM and Android. Kotlin Blog. https://blog.jetbrains.com/kotlin/2016/02/ kotlin-1-0-released-pragmatic-language-for-jvm-and-android/ Accessed 2026-08-21. [JetBrains(2026)] JetBrains. 2026. Kotlin Documentation: Interfaces. Kotlin Documentation. https://kotlinlang. org/docs/interfaces.html Accessed 2026-08-20.

[Kiczales and Lamping(1992)] Gregor Kiczales and John Lamping. 1992. Issues in the Design and Specification of Class Libraries. In Proceedings of the Seventh Annual Conference on Object-Oriented Programming Systems, Languages, and Applications. ACM, 435–451. doi:10.1145/141936.141971 [Landauer(1961)] Rolf Landauer. 1961. Irreversibility and Heat Generation in the Computing Process. IBM Journal of Research and Development 5, 3 (1961), 183–191. doi:10.1147/RD.53.0183 [Levkivskyi et al.(2017)] Ivan Levkivskyi, Jukka Lehtosalo, and Łukasz Langa. 2017. PEP 544: Protocols: Structural Subtyping (Static Duck Typing). Python Enhancement Proposals. https://peps.python.org/pep-0544/ Explicit and implicit protocol subtyping; accessed 2026-10-07. [Li and Vitányi(2008)] Ming Li and Paul M. B. Vitányi. 2008. An Introduction to Kolmogorov Complexity and Its Applications (3rd ed.). Springer. [Marlow(2010)] Simon Marlow (Ed.). 2010. Haskell 2010 Language Report. Haskell.org. https://www.haskell.org/ onlinereport/haskell2010/ Sections 4.3.1–4.3.2: class and instance declarations. [Meyerovich and Rabkin(2013)] Leo A. Meyerovich and Ariel S. Rabkin. 2013. Empirical Analysis of Programming Language Adoption. In Proceedings of the 2013 ACM SIGPLAN International Conference on Object Oriented Programming Systems Languages & Applications (OOPSLA ’13). ACM, 1–18. doi:10.1145/2509136.2509515 [Microsoft(2021)] Microsoft. 2021. Object-Oriented Programming in Visual Basic. Microsoft Learn. https://learn. microsoft.com/en-us/dotnet/visual-basic/programming-guide/concepts/object-oriented-programming A derived class specifies only one base class; accessed 2026-08-24. [Microsoft(2026a)] Microsoft. 2026a. C# Language Specification: Interfaces. Microsoft Learn. https://learn. microsoft.com/en-us/dotnet/csharp/language-reference/language-specification/interfaces Accessed 2026-08-20. [Microsoft(2026b)] Microsoft. 2026b. C Sharp Language Specification: Classes. https://learn.microsoft.com/ en-us/dotnet/csharp/language-reference/language-specification/classes Accessed 2026-10-08. [Microsoft(2026c)] Microsoft. 2026c. The History of C#. Microsoft Learn. https://learn.microsoft.com/en-us/ dotnet/csharp/whats-new/csharp-version-history C# 8.0, released September 2019, introduced default interface members; accessed 2026-08-21. [Microsoft(2026d)] Microsoft. 2026d. TypeScript Handbook: Mixins. https://github.com/microsoft/ TypeScript-Website/blob/90e92beb7b1da8c5408f2cf0fb83c55d380a2886/packages/documentation/copy/ en/reference/Mixins.md Accessed 2026-10-08. [Microsoft(2026e)] Microsoft. 2026e. TypeScript Handbook: Symbols and unique symbol. TypeScript Handbook source. https://github.com/microsoft/TypeScript-Website/blob/ 90e92beb7b1da8c5408f2cf0fb83c55d380a2886/packages/documentation/copy/en/reference/Symbols.md TypeScript-Website commit 90e92beb7b1d; accessed 2026-08-20. [Microsoft(2026f)] Microsoft. 2026f. TypeScript Handbook: Type Compatibility. TypeScript Handbook source. https://github.com/microsoft/TypeScript-Website/blob/90e92beb7b1da8c5408f2cf0fb83c55d380a2886/ TypeScript-Website commit packages/documentation/copy/en/reference/Type%20Compatibility.md 90e92beb7b1d; accessed 2026-08-20. [Microsoft .NET Runtime Team(2026)] Microsoft .NET Runtime Team. 2026. Book of the Runtime: Introduction to the CLR. Microsoft .NET Runtime Documentation. https://github.com/dotnet/runtime/blob/main/docs/ design/coreclr/botr/intro-to-clr.md Accessed 2026-08-27. [Mikhajlov and Sekerinski(1998)] Leonid Mikhajlov and Emil Sekerinski. 1998. A Study of the Fragile Base Class Problem. In ECOOP ’98—Object-Oriented Programming (Lecture Notes in Computer Science, Vol. 1445). Springer, 355–382. doi:10.1007/BFb0054099 [npm, Inc.(2026)] npm, Inc. 2026. Public Registry API. npm registry documentation. https://github.com/npm/ registry/blob/ae49abf1bac0ec1a3f3f1fceea1cca6fe2dc00e1/docs/REGISTRY-API.md npm/registry commit ae49abf1bac0; accessed 2026-08-28. [Oracle(2014)] Oracle. 2014. Default Methods. The Java Tutorials, JDK 8. https://docs.oracle.com/javase/ tutorial/java/IandI/defaultmethods.html Archived JDK 8 tutorial; accessed 2026-08-21. [Oracle(2025a)] Oracle. 2025a. Java SE 25 API: java.sql.Timestamp. Java Platform Documentation. https://docs. oracle.com/en/java/javase/25/docs/api/java.sql/java/sql/Timestamp.html Documents implementationonly inheritance and asymmetric equality with Date; accessed 2026-08-26. [Oracle(2025b)] Oracle. 2025b. Java SE 25 API: java.util.AbstractCollection. Java Platform Documentation. https://docs.oracle.com/en/java/javase/25/docs/api/java.base/java/util/AbstractCollection. html Documents the skeletal implementation and default unsupported operation; accessed 2026-08-26.
