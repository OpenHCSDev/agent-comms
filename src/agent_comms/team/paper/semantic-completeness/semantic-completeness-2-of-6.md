# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 2 of 6. Read the parts in order. Figures and tables are PNG files in `figures/`.

Theorem 4.6 proves that the table minimum 𝑑 ↓ holds across every sound one-parent design, even with unlimited helpers, delegation, copy-paste, or code generators. Theorem 4.12 shows that overinheriting and deleting unwanted methods stays costly whenever deletion costs anything positive. Theorem 4.15 proves that even a zero-gap tree forces repair whenever a new shared provider lands strictly between two existing ancestors (strict insertion). Theorem 4.18 proves that refactoring away multiple parents eliminates zero name clashes, and Theorem 4.21 proves that promising you will never need a crossing is undecidable. The section follows four steps. First, we show how a single crossing breaks one-parent trees and prove that no helper class, delegation, or reparenting can beat the table minimum 𝑑 ↓ (Theorem 4.6). Second, we close the four standard escape routes (copy-paste, merging classes, code generation, and inherit-then-delete) and show why green tests hide the resulting 2𝑏 − 1 failure surface. Third, we show that even a codebase with 𝑑 ↓ = 0 today still pays linear reparenting or quadratic frozen-hierarchy debt as it grows (Theorem 4.15). Finally, we close the remaining meta-objections: name clashes stay invariant across designs, changing the groups changes the specification, and YAGNI is undecidable. We represent a program’s code-reuse specification as a table 𝑅 req . Its rows are independently evolving shared implementations, its columns are classes, and an entry (𝑓 , 𝑐) ∈ 𝑅 req is a required pair: class 𝑐 needs implementation 𝑓 . As Proposition 4.22 will prove, the program’s supported changes fix this table uniquely. Contract parents (such as interfaces) supply no code. Single implementation inheritance puts every class’s code providers on one ancestor chain, whereas multiple inheritance lets a class inherit from separate providers (neither inheriting from the other). Whenever removing an inheritance path leaves a class without code it still needs, programmers or tooling have only two choices: forward the missing pair by hand, or over-inherit and delete an unwanted pair.32

Without Multiple Parents, You Write the Missing Inheritance Yourself

Result

Foundation

Added scope or result

Theorem 3.2

Witsenhausen

Histories and package-local namespace sums

Proposition 4.2

Formal concept analysis; phylogeny

Multiple parents derive every finite map

Theorem 4.6

Chen et al.

Table hardness; minimum over program designs

Theorem 4.12

Chen’s flip distance

Weighted removal; paid-deletion threshold

Theorem 4.15

This paper

Strict-insertion repair; every-step history

Theorem 4.18

This paper

Same name-clash count across every answer-preserving design

Proposition 4.19

Cook–Palsberg [25]

Routing and precedence counts for self-calls (open recursion)

Theorem 4.21

Halting reduction

Permanent tree shape is co-r.e.-complete

*Table 1. Established foundations and what this paper adds.*

Return to AnyIO’s crossing in Figure 2. The writer needs only file code, the buffered reader needs only iteration, and the file reader needs both, making four required pairs in all. With one parent per class, the best you can do is keep iteration ancestry for both readers and file ancestry for the writer, then forward the file reader to its file provider by hand. That inherits three pairs and leaves one outside inheritance. By Theorems 4.5 and 4.6, even unlimited helper classes or code generators cannot push that outside count below one. And because any additive pricing sums per-pair charges, unit charges count these required pairs directly (Proposition 4.17). Call the set of classes needing implementation 𝑓 its required set. One parent can derive every required pair if and only if any two required sets nest or do not overlap. Formally, such a family of sets is laminar; we call it tree-shaped throughout.

DEC5-6

Tristan Simas

Formally, each implementation 𝑓 ∈ 𝐹 lives in its own provider declaration 𝑜 𝑓 and is needed by the set 𝐴 𝑓 ⊆ 𝐶 of consumer classes. Write 𝑜 𝑓 ⪯ 𝑐 when class 𝑐 inherits from provider 𝑜 𝑓 . Two providers are comparable when one is an ancestor of the other. Every symbol links directly to the notation appendix at the end of this paper (the supplement opens with the full table), with plain-language readings and Figure 2’s values attached. Splitting independently evolving implementations into separate provider classes never makes a one-parent hierarchy worse. It cannot increase the fewest pairs left outside inheritance.

Proposition 4.1 (Splitting is free) 33 . Putting separate implementations in separate providers cannot increase the fewest pairs left outside one-parent inheritance. In a fixed hierarchy, each implementation can use its largest available descendant set contained in its required set. Implementations with equal required sets can all use the largest of their retained sets. When class 𝑐 does not inherit implementation 𝑓 , a forwarding map 𝜑 (𝑓 , 𝑐) routes 𝑐 to a target class 𝑣 that inherits provider 𝑜 𝑓 . Class 𝑐 therefore gets implementation 𝑓 either by inheriting 𝑜 𝑓 directly, or by forwarding to a class 𝑣 that inherits it. Per-pair forwarding, non-propagating registries, adapters, and generated routes all supply missing pairs outside inheritance. Built-in delegation features have their own fixed limits: Kotlin’s by forwards an interface with one declaration, and Rust’s Deref follows a single target chain [50, 93]. Stein models delegation as inheritance [102], whereas per-pair delegation here sits outside inheritance and counts in the lower bound. Copying a provider’s code body into a consumer also counts as an outside pair: pasting the body does not make the consumer inherit the provider (Theorem 4.7).34 Propagation through ancestry. An unoverridden method added to a code provider reaches every consumer class automatically if and only if that provider has zero pairs left outside inheritance. Otherwise, forwarding code or a shared forwarding rule has to cover the missing classes. In Figure 2, adding a method to ByteReceiveStream reaches both the file reader and the buffered reader automatically. After converting to one parent, adding a method to _BaseFileStream reaches the writer directly, but reaches the file reader only if its forwarding code or rule handles it.

Proposition 4.2 (One parent works only for trees) 35 . Give each independently maintained implementation one provider. Multi-parent ancestry derives every required pair for every family of required sets without outside routes. One-parent ancestry derives every required pair exactly when the required sets are tree-shaped. The result concerns reachability only; it assumes neither mutable state nor a rule for selecting among competing implementations. Python base orders must satisfy C3 linearization (Python’s method resolution order, placing subclass bases before their ancestors). Proof. With multiple parents, give each provider and each class its own node (𝐹 ⊎ 𝐶) and add an edge 𝑐 → 𝑓 whenever class 𝑐 needs provider 𝑓 (𝑐 ∈ 𝐴 𝑓 ). When a class is both a provider and a consumer, keep its identity and contracts on the class and move its implementation to a separate helper node. With one parent, every class has only a single ancestor chain, so any two providers inherited by the same class must sit one above the other, forcing one provider’s class set to contain the other’s. In the other direction, when the required sets are tree-shaped, ordering providers by set inclusion (chaining equal sets in any order and leaving empty sets off-path) builds a one-parent tree that supplies every required pair [41, 44, 100]. □ This count tracks which classes inherit each implementation, including implementations that hold instance state. Object sharing, initialization order, and lookup winners are separate parts of the specification (Section 4.1), and memory layout, mutation, and copying carry their own runtime

NHF35-41

BWR31-32

NHF7, NHF20, NHF44-45, NHF50-51

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

costs. Copy-paste replicas still count as pairs outside inheritance (Theorem 4.7), and state-access lookups still fix their candidates and winners (Theorem 4.18). Fix a required table 𝑅 req and an inherited relation 𝐻 . The set of missing and unwanted pairs,

D (𝐻, 𝑅 req ) = (𝑅 req \ 𝐻 ) ⊎ (𝐻 \ 𝑅 req ),

collects every pair needing repair (where ⊎ is disjoint union): required pairs that inheritance missed, plus unwanted pairs that inheritance gave a class by mistake. Ancestry is sound when it inherits only required pairs (𝐻 ⊆ 𝑅 req ). Missing and unwanted pairs. Inheritance gives every class all and only its required code if and only if 𝐻 = 𝑅 req , or equivalently D (𝐻, 𝑅 req ) = ∅. On finite tables, |D (𝐻, 𝑅 req )| = |𝑅 req \ 𝐻 | + |𝐻 \ 𝑅 req |. Adding missing pairs alone is enough if and only if 𝐻 ⊆ 𝑅 req : just cover every pair inheritance missed. Any unwanted inherited pair has to be removed, or the specification has to change.36 The ancestry gap is the fewest required pairs that a sound one-parent hierarchy must leave outside inheritance. Equivalently, writing A = {𝐴 𝑓 : 𝑓 ∈ 𝐹 } for the family of required sets, keep as many required pairs as possible while keeping their class groups tree-shaped, and count the rest: ∑︁ 𝑑 ↓ (A) = min |𝐴 𝑓 \ 𝐴nat 𝑓 |. nat 𝐴 𝑓 ⊆𝐴 𝑓

𝑓 ∈𝐹

{𝐴nat :𝑓 ∈𝐹 } tree-shaped 𝑓

Every 1 deleted from the 0/1 table (as in Figure 2) is an implementation a class still needs but no longer inherits, so code or tooling must write it by hand. A crossing is an overlapping shape in the required groups without containment. The gap counts the exact pairs sound one-parent inheritance cannot derive. The formula above optimizes specification tables, and Theorem 4.6 proves that every program design within its scope (including helper classes, delegation, and generators) reduces to this exact table minimum.37

Counting the five-rung hierarchy. Putting all three counts together (extra identity names, contract memberships left outside inheritance, and implementation pairs left outside inheritance), each rung of Figure 1 leaves this exact floor, growing monotonically as you step down from the most charitable incomplete rung (one implementation parent, 𝑑 ↓ ) toward structural-only typing:

Native capacity

Extra identity names

Outside memberships

Outside code pairs

Structural only

𝑛 id

|𝑀 req |

|𝑅 req |

Graph coloring (§3)

One contract parent

𝑑 ↓ (𝑀 req )

|𝑅 req |

Deletion search (§4.2)

Multiple contracts

|𝑅 req |

Count required pairs

One implementation parent

𝑑 ↓ (𝑅 req )

Deletion search (§4.2)

Multiple implementation parents

Direct edges (Prop. 4.2)

Computing the minimum

= max{𝜒 (𝐺 req ) − 1, 0} counts extra identity keys, and 𝑀 req lists required interface mem-

Here 𝑛 id berships. Deciding whether one parent can leave at most ℓ pairs outside inheritance is NP-complete, and a four-way branching search finds the exact minimum (§4.2). The final column tracks the cost of finding an optimal design, separate from runtime execution. On the structural rung, forcing all |𝑀 req | memberships outside needs a reachable unwanted match per contract (Proposition 3.3). Real languages combine features off this single chain (Table 8), and Lemma 2.1 orders them count by count. Contract and implementation hierarchies can differ. Theorem 4.4 prices forcing them into one tree, and Theorem 4.15 prices updates across time. With the gap defined, we can separate avoidable (non-forced) slop from forced slop. Avoidable slop is the extra hand-written work correct factoring removes (𝑒𝐻 ), whereas forced slop is the work

SCT46-51, BWR29, BWR37-39, BWR52, BWR57

NHF6-9, NHF13-14, NHF20-21

Tristan Simas

a missing language feature locks in even under correct factoring (𝑑 ↓ under one implementation parent, |𝑅 req | under contracts only, and zero under multiple implementation parents). Theorem 4.3 (Language incompleteness forces slop) 38 . For every finite required provider–class table, keeping distinct providers separate even when their required sets are equal: (1) Adding missing pairs gives every class its exact required code if and only if inheritance is sound. Every such repair maintains a distinct answer for each required pair that inheritance misses. (2) Inheriting only contracts supplies no implementation pair, so all |𝑅 req | pairs are forced outside inheritance. (3) For every sound one-parent hierarchy 𝐻 , |D (𝐻, 𝑅 req )| = 𝑑 ↓ + 𝑒𝐻 , where 𝑒𝐻 ≥ 0 is this hierarchy’s avoidable excess (non-forced slop, hitting zero at the optimum) and 𝑑 ↓ is the forced floor. Correct factoring removes 𝑒𝐻 ; sound one-parent inheritance always forces at least 𝑑 ↓ . (4) Multiple implementation parents with distinct providers derive every finite required table directly and force zero pairs outside inheritance (all slop is avoidable).39 Section 5 measures this split under a one-parent restriction across 20 real Python projects, reporting both the avoidable first-parent excess 𝑒𝐻 and the one-parent floor 𝑑 ↓ in Table 3. The exact same law governs interface hierarchies when a language limits interfaces to one parent. It also penalizes forcing contracts and implementations to share one tree when their class sets differ. Theorem 4.4 (Interfaces pay the same tax) 40 . Let 𝑀 req ⊆ 𝑇 × 𝐶 list required nominal contract memberships for a set of contracts 𝑇 . One-parent graphs derive every membership if and only if member sets are tree-shaped. Over all sound one-parent graphs and membership-preserving outside layers, the fewest memberships left outside inheritance is 𝑑 ↓ (𝑀 req ). Multiple parents leave zero. Because additions cannot cancel an unwanted inherited membership, exact membership requires sound ancestry. Separate contract and implementation graphs have joint minimum 𝑑 ↓ (𝑀 req ) + 𝑑 ↓ (𝑅 req ), counting disjoint answer types. If one parent graph carries both relations, its exact minimum is 𝑑 ↓ (𝑀 req ⊎𝑅 req ) ≥ 𝑑 ↓ (𝑀 req )+𝑑 ↓ (𝑅 req ). For a concrete example, let 𝑀 req have the single row {𝑊 , FR} and 𝑅 req the single row {FR, 𝐵}. Separate graphs have gap zero, while a shared graph has gap one. A single declaration serving contract class set 𝐴 and implementation class set 𝐵 leaves at least |𝐴 △ 𝐵| facts outside inheritance (where 𝐴 △ 𝐵 is the symmetric difference: classes in one set but not both), and keeping 𝐴 ∩ 𝐵 is optimal. An implementationonly declaration separates the two graphs, as AnyIO’s private file base does.

Contract and implementation limits obey the exact same one-parent law. Forcing one hierarchy to carry both interfaces and code adds at least one outside fact for every class where the two disagree. External registries or generated tables still have to record every omitted membership. Four concrete examples separate the steps of Figure 1: Figure 5’s identity collision, AnyIO’s crossing declared as interface memberships, any table needing at least one shared implementation (𝑅 req ≠ ∅), and Figure 2’s implementation crossing.41 Even when a snapshot fits a tree with zero static gap, Theorem 4.15 shows that future edits can still force parent-edge deletion, forwarding, or removal, and Corollary 6.2 prices that recurring bill.42 4.1

Inheritance supplies candidates; MRO orders them

In Python, C3 method resolution order (MRO) puts a class’s ancestors in a line. Attribute lookup picks the first matching definition, and cooperative super() walks that same order [11]. No

SCT1-4, SCT20-26, SCT30-32, SCT52-55 OWM2, SCT31-32 42 NHF8-14, BWR9

BWR42, SCT23, SCT30-34

CAP2-7, CPL1-4

PD1, CAP2, NHF52,

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

resolver can pick code that was never inherited or supplied in the first place. Coherent method resolution follows one strict precedence order (Supplement §??). Multiple parents supply every required candidate automatically, so only genuine same-name conflicts need ordering. A one-parent refactoring has to keep every lookup choice while also writing the missing implementations by hand. Critics of multiple inheritance usually raise three objections: which method wins on a name clash, whether two paths share one base-class state, and which initializer runs first. All three belong to the program’s specification, not to multiple inheritance. By Theorem 4.18 and Supplement Theorem ??, every design that honors them pays the exact same count of lookup, sharing, and initialization choices, whether it uses multiple parents, one parent, or pure composition. With those state specifications fixed, multiple parents still allow every one-parent and composition design (Supplement Corollary ??). Diamonds and name clashes are also separate issues. A shared ancestor creates a diamond, whereas a conflict requires competing definitions of the same name. C++ virtual bases and Python’s single instance dictionary decide state sharing. Hitting zero outside pairs while meeting statecoordination rules requires a compatibility proof. In Python’s coupled lookup and initialization model, a two-class example costs one outside answer (Supplement §??), while object layout carries its own runtime cost.43 Applying mixins sequentially builds a chain and fixes lookup order [18, 37], but applying the same mixin in separate branches creates code replicas that still count as pairs outside inheritance (Theorem 4.7).

4.2

Crossings force pairs outside ancestry

The file reader needs both file-lifecycle and iteration code; the writer needs only file code, and the buffered reader only iteration. With one parent per class, at least one of these four required pairs needs forwarding or other code. The best design leaves exactly one outside inheritance. The following formula counts the minimum for any two implementations. Theorem 4.5 (The gap of two mixins is their smallest region) 44 . For two required sets 𝐴, 𝐵, let 𝑁 10 = |𝐴 \ 𝐵|, 𝑁 01 = |𝐵 \ 𝐴|, and 𝑁 11 = |𝐴 ∩ 𝐵|. Then 𝑑 ↓ (𝐴, 𝐵) = min{𝑁 10, 𝑁 01, 𝑁 11 }. The three terms count the pairs dropped to fit one tree: drop 𝐴’s implementation from 𝐴-only classes, drop 𝐵’s from 𝐵-only classes, or drop one implementation from classes needing both. The retained sets then satisfy 𝐴 ⊆ 𝐵, 𝐵 ⊆ 𝐴, or disjointness. For the deterministic ℎ × ℎ row–column domain, give each of the 𝑛 = ℎ 2 classes its row implementation and its column implementation. No implementation inheritance √ leaves all 2𝑛 pairs outside, one implementation parent leaves 𝑑 ↓ = ℎ(ℎ − 1) = 𝑛 − 𝑛, and multiple implementation parents leave zero.

You’re probably going to need it. For independent classes, cell probabilities 𝑞 00, 𝑞 10, 𝑞 01, 𝑞 11 mean neither, only 𝐴, only 𝐵, or both. With 𝑞 min = min{𝑞 10, 𝑞 01, 𝑞 11 } > 0, zero-gap probability lies between (1 − 𝑞 min )𝑛 and 3(1 − 𝑞 min )𝑛 (exact inclusion–exclusion proof: Supplement §??). 45 Zero gap means that at least one of the three regions is empty. The least likely region is empty with probability (1 − 𝑞 min )𝑛 , giving the lower bound, and a union bound over the three regions gives the upper. Figure 6 plots this exact law. With balanced regions, the crossing probability reaches 0.99 at 𝑛 = 20. Making the shared region 20 times rarer moves that point to 367. Even a source with Pr[𝑑 ↓ > 0] = 0.05 at 𝑛 = 256 still reaches 0.99 by 𝑛 = 22,984 (off-axis). Guaranteed avoidance must forbid a crossing region outright, restricting the specification to tree shape. If every combination of needs has any positive chance of occurring, a crossing arrives with probability approaching one as classes grow. A low rate delays it and never prevents it. Real codebases are far less tangled

SCI1-3, NHF10, NHF16, NHF19

AVG1-7

AGP1-7

Tristan Simas

than independent random draws, as Section 5’s random-rewiring control confirms, yet unless the specification forbids a crossing region outright, crossings still arrive.

Required pairs left outside expected gap

0.1

consumer classes 𝑛

crossing probability

Probability one parent misses a pair

0.75 0.5 0.25

consumer classes 𝑛

balanced

shared ×0.05

Pr256 = 0.05

multiple parents (left only)

*Fig. 6. Expected gap (left) and crossing probability (right) for three distributions with independent class*

draws. Cells (neither, left, right, both) use 𝑞 00 = .25, 𝑞 10 = .5 − 𝑞 11 , 𝑞 01 = .25, and 𝑞 11 = .25, .0125, .0002003444; the last gives Pr[𝑑 ↓ > 0] = .05 at 𝑛 = 256. Left scale: log(1 + gap/.01), retaining zero. Multiple parents: zero outside. Specified synthetic distributions determine these curves.

Tree shape decides whether one parent derives every required pair in a finite table. Finding the closest tree-shaped subtable, however, is computationally hard. Deciding whether deleting at most ℓ pairs removes every crossing is NP-complete, matching Chen et al.’s deletion-flip problem on complete 0/1 tables [21, Theorem 2.2 and Corollary 3.1]. Every crossing gives a four-way branch that deletes one of the four pairs that make up the crossing (two providers across three classes, as in Figure 2) [21, Theorem 5.1]. Lean checks this branching step and our audit replays it (runtimes and deletion-only vs. minimum-flip details: Supplement §??). That NP-hard search exists only because you are trying to find the best one-parent hierarchy. Multiple parents need zero search: just add one direct parent edge per required pair.46

4.3

The table minimum holds over every program design

The ancestry gap 𝑑 ↓ was defined on a specification table. A real program has far more freedom than a table: it can add helper classes, reparent existing classes, delegate through fields, copy-paste code, or run a code generator. This subsection tests each escape route in turn and proves none of them beats the table minimum. Prior work tackles pieces of this problem. Java hierarchy tools separate classes from interfaces [10, 70, 100, 103], and formal concept analysis (FCA) and phylogeny tell when a table fits a tree [41, 44]. Chen et al. minimize deletions on a fixed 0/1 table [21], while Felleisen studies local, structurepreserving language translations [36]. Theorem 4.6 lifts that table minimum into a universal program-level floor over any helpers, delegation, and generated forwarding. It counts the exact pairs any translation must simulate and the repairs forced as the specification changes (Python assignment expressions show the same boundary in Supplement §??).47 The bound applies to every feature that puts each class’s inherited providers on one chain in the global ancestor order ⪯, including single inheritance and sequential single-chain mixins [18, 37]. Notice that Python’s C3 linearization, Scala’s trait linearization [95], and stateless traits [31, 97] order or compose providers without making one an ancestor of the other; Figure 2’s _BaseFileStream and ByteReceiveStream stay incomparable in ⪯. Unlike constraint-based refactoring tools that repair a selected set of type constraints [113], our minimum ranges over every sound design obeying the one-chain rule.

DEC2-4, NHF31

NHF52

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

For any design 𝑅 with sound ancestry (inheriting only required code), write 𝐴nat = {𝑐 : 𝑜 𝑓 ⪯𝑅 𝑐} 𝑓 ,𝑅 nat for the classes that inherit provider 𝑜 𝑓 natively, and 𝐺 𝑓 = 𝐴 𝑓 \ 𝐴 𝑓 ,𝑅 for the required classes that ancestry misses. Theorem 4.6 proves two things for every such design 𝑅. First, 𝑅’s forwarding map 𝜑𝑅 must cover every pair ancestry misses. Second, the fewest forwarded pairs over all sound one-chain designs equals the table minimum 𝑑 ↓ (A). Reparenting, helper classes, and generated forwarding can match that floor and never beat it.

Theorem 4.6 (Helpers don’t help) 48 . Fix any finite required table. Consider every design that gives each class all and only its required implementations, keeps implementation providers distinct, and inherits only required code. Require any two providers inherited by one class to be comparable (one an ancestor of the other). Allow arbitrary reparenting, helper classes, delegation graphs, and forwarding maps. Providers stay distinct even when their required sets agree, and the helper set need not be finite. Then {(𝑓 , 𝑐) : 𝑐 ∈ 𝐺 𝑓 } ⊆ dom 𝜑𝑅 , min | dom 𝜑𝑅 | = 𝑑 ↓ (A). 𝑅

This minimum is zero if and only if the required sets are tree-shaped, positive at every crossing, and strictly below contract-only cost whenever 𝑅 req ≠ ∅.

Proof. Because any two providers inherited by the same class must sit on one ancestor chain, one is an ancestor of the other and its inherited class set contains the other’s; providers not on a shared chain share no class at all. No matter how many helper classes a design adds (even infinitely many), the pairs supplied by sound inheritance still form a finite tree-shaped subset of the required table, so every required pair outside that subset must be forwarded. Ordering an optimal tree-shaped subset by set inclusion gives a one-parent tree (with empty providers off-path), and forwarding the remaining pairs hits 𝑑 ↓ (Supplement §??). Behavioral preservation is separate (Theorem 6.1), checked under AnyIO’s local edit contract (Supplement §??). □

Two completely independent formalizations of outside work, counting completion steps in a derivation proof system and counting explicit forwarding entries, produce the exact same minimum on every finite table.49 Helper classes invented only to squeeze a crossing into one ancestor chain buy nothing: even if unlimited helpers are free, the best sound one-parent design still leaves 𝑑 ↓ > 0 pairs outside inheritance at every crossing, against zero with multiple parents. Table 8 and Supplement §?? compare Go embedding and Rust’s Deref, while Kotlin’s by forwards a declared interface [50]; the one-chain bound applies only where the mechanism satisfies its hypothesis. Once Theorem 4.6 rules out reparenting and helper classes, four practical escape routes remain: copy-pasting the body, merging providers or classes that coincide today, generating the boilerplate with tooling, or over-inheriting and deleting unwanted methods. The next results shut each exit in turn.

Escape route 1: copy-pasting the implementation. Pasting a provider’s code directly into a class that cannot inherit it does not turn an outside pair into native inheritance.

Theorem 4.7 (Copy-paste is slop) 50 . Two declarations with the same identity, behavior, and required classes are replicas. Pick either one as the original: both choices yield the same required sets and gap, and any copy supplies pairs outside the original’s inheritance tree. Let 𝐻 ⊆ 𝑅 req be sound one-parent ancestry and 𝐸 ⊆ 𝑅 req its replica-, registry-, forwarding-, or generator-supplied pairs. Completeness implies 𝐸 \ 𝐻 = 𝑅 req \ 𝐻, |𝐸 \ 𝐻 | ≥ 𝑑 ↓ .

SCT24, SCT27-34

SCT14, SCT25

SCT56-59, BWR58-62, SDN17-21

Tristan Simas

This bound covers implementations supplied purely by copy-paste. Treating copies as independently changing implementations alters 𝑅 req (Corollary 4.20), and independently edited copies can drift apart.

Pasting a provider’s body into a class that lacks it is still an outside pair, no different from a forwarding wrapper. It creates a second place to edit, risks drift, and reduces the count by zero.

Escape route 2: merging classes or providers that look identical today. Two classes or providers with identical code or bases today can still diverge under later supported changes; Theorem 4.8 draws the exact boundary between legal sharing and broken specifications. Theorem 4.8 (Merge, share, or separate) 51 . For classes 𝐴, 𝐵, let 𝑚𝐴 , 𝑚𝐵 be their full state-to-answer tables over the declared reachable states and 𝑖𝐴 , 𝑖 𝐵 their implementation answers. A design that keeps every required answer and no distinction beyond them merges them if and only if 𝑚𝐴 = 𝑚𝐵 . If only 𝑖𝐴 = 𝑖 𝐵 , it shares their implementation while keeping their identities distinct. If 𝑖𝐴 ≠ 𝑖 𝐵 , it keeps their implementations separate. No equal structural profile, not even the full inheritance graph, can decode distinct answer histories. When 𝑖𝐴 and 𝑖 𝐵 are finite sets of required implementations and both classes must use one shared set 𝑋 , the fewest answer changes required is  min |𝑖𝐴 △ 𝑋 | + |𝑖 𝐵 △ 𝑋 | = |𝑖𝐴 △ 𝑖 𝐵 |. 𝑋

That count hits zero if and only if 𝑖𝐴 = 𝑖 𝐵 . Otherwise, replacing the shared code while preserving answers must change at least one class assignment.

Identical code today can need different changes tomorrow. Sharing an implementation is legal only when the classes agree across every supported change, and sharing code never requires collapsing distinct class identities. Whenever two classes differ in their required implementations, forcing them onto one shared set 𝑋 breaks at least one required answer for every implementation they disagree on. Figure 7 shows the right way to factor a genuinely shared combination; Supplement §?? gives the full proofs and migration-payback conditions.

class MixA: attr1 = 1

class MixB: attr2 = 2

repeated parent combination before class A(MixA, MixB): kind = "A" class B(MixA, MixB): kind = "B" after class A(MixA, MixB , MixC ): kind = "A" class B(MixA, MixB , MixC ): kind = "B" two changed headers

class MixC: attr3 = 3

declared shared combination before class Shared(MixA, MixB): pass class A(Shared): kind = "A" class B(Shared): kind = "B" after class Shared(MixA, MixB , MixC ): pass class A(Shared): kind = "A" class B(Shared): kind = "B" one changed header

*Fig. 7. When classes must keep the same parent combination, declare it once. Adding 𝑚 later common parents*

across 𝑛 classes then takes 𝑚 header edits instead of 𝑚𝑛. Identical base lists today do not establish that shared specification.

Escape route 3: generating the forwarding boilerplate with tooling. A macro, IDE refactoring, or code generator cannot invent missing facts from the hierarchy alone: something must still tell it which pairs to emit.

Proposition 4.9 (Somebody has to tell the generator) 52 . Fix ancestry 𝐻 and a generator. Producing 𝑀 ≥ 1 different outside sets requires at least ⌈log2 𝑀⌉ fixed-width input bits. All subsets of 𝑑 outside pairs require 𝑑 bits regardless of source length, though correlation may lower the bound. A complete tool supplies the missing pairs of Theorem 4.7, and a complete checker must identify them (Supplement §??).

SEF1-25

SCT3-7, SCT20-26, BWR45-49, RBF3, RLC7-10

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Suppose each human action carries at most 𝑤 bits of specification. Telling apart 𝑀 possible outside sets takes at least ⌈⌈log2 𝑀⌉/𝑤⌉ setup and update actions combined. Specifying 𝑑 independently varying outside pairs takes at least ⌈𝑑/𝑤⌉ actions under any encoding, versus zero when shared declarations already determine them. Shifting work into setup does not lower the total, and installing a missing tool is itself a charged action (Supplement §??). Having a computable member-lookup function does not automatically give a computable complete-list generator either. A computable generator exists if and only if an algorithm can bound each input’s provider set (without a computable bound on where to look, an algorithm cannot tell when the list is finished). Even a lookup that always answers, with at most one provider per input, can still have no computable list generator.53

Green tests hide hand-wired routes. Because workarounds preserve outputs, an ordinary test suite cannot tell whether a codebase is paying an irreducible gap.

Corollary 4.10 (Green tests can’t see the gap) 54 . For finite 𝑅 req , tree shape lets one-parent inheritance supply every required pair directly, with 𝑑 ↓ = 0. Otherwise, every sound one-parent design that covers every required pair leaves at least 𝑑 ↓ > 0 pairs outside inheritance. Both cases admit programs that supply every required pair with empty inheritance and identical passing outputs. No rule using only those observations can tell zero gap from positive gap. In the other direction, a design supplying all and only the required pairs, with ancestry 𝐻 , removal set 𝑈 , and outside routes 𝜑, satisfies 𝑅 req = (𝐻 \ 𝑈 ) ∪ dom 𝜑. The full supply map reveals the specification’s shape and fixes 𝑑 ↓ (𝑅 req ), whereas views omitting any piece can hide it. Within Theorem 4.6’s scope, 𝑈 = ∅ and | dom 𝜑 \ 𝐻 | ≥ 𝑑 ↓ (𝑅 req ).

Two programs with zero inheritance can pass the exact same test suite, one whose specification fits a tree and one whose specification crosses. Only reading the full supply map (inheritance, removals, and outside routes together) tells them apart. Corollary 4.11 (Past the window, local edits lock the bloat in) 55 . Count declarations and outside routes directly, without lines-of-code multipliers.

(1) Bloat dominance. For any target bloat fraction 𝑝/𝑞 < 1 (𝑝, 𝑞 ∈ N), once both crossing axes satisfy (𝑞 − 𝑝)𝑁 > 2𝑞 and (𝑞 − 𝑝)𝑀 > 2𝑞, the factored surface 𝑁 + 𝑀 is strictly smaller than the flattened surface 𝑁 𝑀 and the redundant outside surface 𝑁 𝑀 − (𝑁 + 𝑀) strictly exceeds 𝑝/𝑞 of 𝑁 𝑀. On Theorem 4.15’s staged evolution sequence with a recurrent one-parent hierarchy, for any linear factored surface 𝐹 ≤ 𝑐 𝑛 and 𝑛 > 0, once 2𝑐𝑝 < (𝑞 − 𝑝) (𝑛 + 1) the external workaround count alone exceeds 𝑝/𝑞 of the combined surface. (2) Window overflow and forced abstention. For every finite inspection budget 𝑊 ≥ 6, there is a nonempty scale band 2𝑁 ≤ 𝑊 < 𝑁 2 (witnessed by 𝑁 = ⌊𝑊 /2⌋) in which the factored surface fits inside one window of size 𝑊 while the flattened surface overflows it. On any surface exceeding 𝑊 , every 𝑊 -bounded window omits at least one entry, so no 𝑊 -bounded rule decides global refactor safety and every sound partial 𝑊 -bounded editor must abstain from global refactors even on a globally safe codebase. On a factored surface of size at most 𝑊 , the same predicate is decidable in one window. (3) Monotonic lock-in. Once flattened size exceeds 𝑊 , any sequence of sound 𝑊 -bounded updates that preserves unseen entries and appends at least 𝑘 ≥ 1 local outside routes per update never re-enters the ≤ 𝑊 visibility regime, drifting at least 𝑡𝑘 further past 𝑊 over 𝑡 updates. The boilerplate is not a bounded 20% or 30% tax: past a finite scale it becomes almost the entire surface, pushes the flattened codebase past a reviewer’s or coding agent’s context window while

CWF1-2, CWF6-9, FDC1, FDC7

BWR42, SCT24, SCT34, SCT59, OLC1-5, OLC9

WBL1-8

Tristan Simas

the factored specification would still fit, and leaves sound local edits with no way back inside the window.

4.4

Even over-inheriting keeps crossings costly

Escape route 4: over-inheriting and deleting unwanted methods. So far we required sound ancestry: a class may inherit only code it actually needs. A one-parent hierarchy can instead inherit extra unwanted methods and block or override them out. Blocking an inherited method cannot legally cancel a superclass contract promise (Section 6.1), and quietly leaving an unwanted method in place changes the specification (Section 5). Here we allow removing unwanted inherited implementations and charge 𝜆 ∈ N per removed pair.56 Let 𝐵 𝑓 be the set of classes that inherit implementation 𝑓 before any removal. Forwarding covers the missing pairs 𝐴 𝑓 \ 𝐵 𝑓 at unit cost, and removing the unwanted pairs 𝐵 𝑓 \ 𝐴 𝑓 costs 𝜆 each:  ∑︁  𝑑𝜆 (A) = min |𝐴 𝑓 \ 𝐵 𝑓 | + 𝜆|𝐵 𝑓 \ 𝐴 𝑓 | .

𝑓 ∈𝐹

{𝐵 𝑓 :𝑓 ∈𝐹 } tree-shaped

At 𝜆 = 1, 𝑑 1 is Chen et al.’s minimum-flip distance to a tree-shaped family [21]. At 𝜆 = 0, removal is completely free (and a single rule can remove several pairs). Theorem 4.12 (Inherit-then-delete is free only if deleting is) 57 . When forwarded required pairs cost one and removed unwanted pairs cost 𝜆, the minimum combined cost under one parent is 𝑑𝜆 (A). An optimum forwards 𝐴 𝑓 \ 𝐵 𝑓 and removes 𝐵 𝑓 \ 𝐴 𝑓 . Free removal gives 𝑑 0 (A) = 0, and 𝑑𝜆 (A) ≤ 𝑑 ↓ (A) holds for every 𝜆, with equality whenever 𝜆 ≥ 𝑑 ↓ (A). If 𝜆 > 0 and A is not tree-shaped, 𝑑𝜆 (A) > 0 (proof: Supplement §??).

Proof sketch. An optimal sound hierarchy deletes nothing, so it is already a valid candidate and 𝑑𝜆 ≤ 𝑑 ↓ . If deleting one unwanted pair costs at least 𝑑 ↓ (𝜆 ≥ 𝑑 ↓ ), any hierarchy that inherits even one unwanted pair already costs at least 𝑑 ↓ , and every sound hierarchy costs at least 𝑑 ↓ by definition. If deleting is free (𝜆 = 0), let every provider reach every class and delete what is not needed: the inherited sets are all equal (so they are tree-shaped) and total cost is zero. Whenever A is not tree-shaped and 𝜆 > 0, no tree-shaped family can match every 𝐵 𝑓 = 𝐴 𝑓 , so at least one pair must be forwarded or deleted, costing at least min{1, 𝜆} > 0. □ Inheriting too much and deleting the excess removes the gap only when deletion costs zero. As soon as deleting an unwanted method costs anything positive, every crossing stays costly. Once each deletion costs at least 𝑑 ↓ , over-inheriting gains nothing over sound one-parent inheritance. Putting soundness and exact coverage together gives a strict ordering with no trade-off on violations or outside work. Multiple parents derive every finite required table with distinct providers directly. Any registry, generator, or forwarding layer still has to specify every pair it supplies outside the original provider’s inheritance tree.

Corollary 4.13 (Multiple parents win outright) 58 . On any finite crossing with distinct providers, multiple parents land at (0, 0). Every sound one-parent design covering all required pairs lands at (0, 𝑚) with 𝑚 ≥ 𝑑 ↓ > 0. The coordinates are (violations, outside required answers). Multiple parents win outright on these counts: equal violations and zero outside pairs against a positive count. Fixed precedence conflicts do not change this order. Beyond that, for any pricing rule on finite outside-pair sets that charges zero on the empty set (requiring neither additivity nor monotonicity), multiple parents cost strictly less than every sound one-parent design on every finite crossing if and only if every nonempty outside set has positive price, yielding a uniform positive one-parent lower bound on each finite table (proof: Supplement Theorem ??). Among the declared rungs with nominal identities fixed, a language

BWR33-36, BLK1-8

BLK1-10

BWR9-11, NHF13-14, MGH9-11, UMS1-6, ACF1-4

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

hits the maintenance minimum on every count across every finite history if and only if it has multiple contract and implementation parents. That complete construction leaves zero pairs outside inheritance and 𝐵 rep = 0, whereas every lower rung fails on concrete snapshot examples (Supplement §??).

Among designs that keep the program working, multiple parents leave zero pairs outside inheritance against at least 𝑑 ↓ > 0 in every sound one-parent design. Price that outside work by the pair, by the batch, or with any bulk discounts: multiple parents stay strictly cheaper on every crossing if and only if doing any outside work costs more than doing none, with one positive floor separating them on every finite table for additive and non-additive pricing alike.59 Even when a snapshot has gap zero, future updates can still force deleting an old parent edge, forwarding, or removal (Theorem 4.15).60

Hand-wired routes create an exponential failure surface. Every pair wired outside inheritance adds a configuration choice that ancestry no longer enforces automatically. Omitting either forwarding route in Figure 3 gives four configurations, only one of which is complete (while the monolith loses MixA and MixB’s separate identities). Two designs cover the exact same required pairs if and only if, at every reachable state 𝑡, every reachable configuration provides every required implementation req and no forbidden one (𝑅𝐷 = 𝑅𝑡 ). Having one working setup does not prove that.61
