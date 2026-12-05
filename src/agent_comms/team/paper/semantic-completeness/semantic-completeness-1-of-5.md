# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 1 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

TRISTAN SIMAS, McGill University, Canada

Language designers often drop nominal types or multiple inheritance to reduce burden, yet the Java and Go rationales measure nothing. Dropping them does not remove required type distinctions, interface memberships, or shared implementations; programmers or tooling must write and maintain them by hand as requirements change. Correct maintenance minimizes boilerplate and extra repairs. A semantically complete language derives all three natively; an incomplete language forces slop: code restating facts a complete language derives once. Across 20 pinned Python projects, code or tooling must supply 12,880 required implementation–class pairs without inheritance, 8,792 under first parents, 739 under the best one-parent hierarchy (certified exact), and 0 with multiple parents. State-bearing code alone forces 236 outside pairs. Among 150 top pure-Python packages, at least 24 of 65 with 50+ classes have a positive gap (36.9%, 34 unscored). Every structural bound and primary minimum is machine-checked in Lean. Neither reparenting, helpers, delegation, nor code generation beats the one-parent floor without inheriting unwanted code; even a zero-gap tree forces repairs whenever new shared code lands between ancestors, while multiple parents add one edge. Banning a feature never lowers the cheapest design. CCS Concepts: • Software and its engineering → Maintaining software; Inheritance; Software evolution; Data types and structures; • Theory of computation → Type theory; Computability.

Additional Key Words and Phrases: software maintenance, multiple inheritance, refactoring, technical debt, semantic completeness, typing, inheritance, schema evolution, correct maintenance, Lean

ACM Reference Format: Tristan Simas. 2026. Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance. ACM Trans. Softw. Eng. Methodol. 1, 1, Article 1 (December 2026), 45 pages.

## 1 Introduction

Software engineering teaches the choice between inheritance and composition as a preference: “favor composition” [31]. A preference does not say how many facts a design leaves for programmers to write and keep correct as requirements change. The currency here is the fact: one thing a programmer must write and keep correct. Two designs with identical behavior can cost different numbers of facts. Lines, hours, and money are exchange rates on that currency, and at every rate that charges anything, a design that leaves no facts is cheaper than one that leaves some. Slop is the overcharge: facts written by hand that a complete language derives once, declarations that were unnecessary, code that does not need to exist. A better design removes some of it; the language forces the rest, and no design removes that (§4). The count now matters for a second reason. Coding agents pass functional checkpoints while their code grows more verbose and its structure erodes [64], and passing runs cannot show whether code restates facts that a language mechanism would have derived (Corollary 4.10). This paper defines the count, proves its minimum, and measures it in real projects. Programming languages differ in what they derive for you automatically: nominal type identities, interface memberships, and shared implementations. When language designers drop a feature like nominal types or multiple inheritance, they usually argue that fewer features mean less work for developers. Java’s design notes link dropping features to lower programmer burden, and Go credits implicit interfaces with less bookkeeping [34, 94]. Neither measures anything. Meanwhile, practice moved back toward deriving more in the language: Java 8, C# 8, and Swift 2

Author’s Contact Information: Tristan Simas, tristan.simas@mail.mcgill.ca, McGill University, Montréal, Québec, Canada.

Tristan Simas

←

ban nominal identity

← ban multiple

←

contracts

ban impl. inheritance

←

ban incomparable impl. providers

Structural only shape

⊊

One contractparent chain stable identity

⊊

Multiple contracts all memberships

⊊

Providers on one chain per class

Multiple impl. parents every relation

⊊

*Fig. 1. Native capacities form one strict chain (arrows: bans). Fills: gray, shape; blue, contracts; green, implementation; darker, multiple parents. Languages may sit off-chain; AnyIO witnesses both parent steps (§4).*

# Selected provider bases only . # Bodies and other bases omitted . class FileWriteStream ( _BaseFileStream ): ... class FileReadStream ( _BaseFileStream , ByteReceiveStream ): ... class BufferedByteReceiveStream ( ByteReceiveStream ): ...

𝑊

FR

𝐵

file

iteration

*Fig. 2. AnyIO crossing (selected providers) [5]. The file writer (𝑊 ) needs file lifecycle; buffered reader (𝐵),*

iteration; file reader (FR), both. Neither group contains the other.

added stateless default methods across multiple interfaces, and PHP 5.4 added traits that also carry properties [6, 54, 62, 66, 67]. SWEBOK states the engineering goal plainly: cost-effective support and integrity-preserving modification [101]. If another built-in feature always does the same job at no extra cost, dropping the feature leaves the best cost unchanged (Lemma 2.1). Drop a feature that nothing else replaces, and the work does not vanish. The programmer just has to write it by hand and keep fixing it when requirements change. We count that forced work and prove which parts no design can remove. A code provider (or simply provider) is the class that declares a shared implementation. In standard inheritance, a class combines its own members with the union of its parents’ members [19]. With one parent, a class inherits along a single ancestor chain, and precedence settles same-name conflicts (Theorem 4.17). Read from the provider’s side, the same relation groups the classes that need each implementation. In Figure 2, AnyIO’s file provider serves the writer and the file reader, while its iteration provider serves the file reader and the buffered reader. Those two class groups overlap at the file reader, and neither contains the other: a crossing. Because one parent puts all of a class’s providers on a single ancestor chain, one parent can derive every required pair only when those groups fit a tree. Multiple inheritance lets a class inherit code, descriptors, or state from separate parents (neither inheriting from the other) and derives crossings directly. Even when every single version fits a tree, adding new shared code can still force a one-parent hierarchy to tear up old edges or add forwarding. A parent declaration pulls its members into the child automatically. A field just stores another object, leaving hand-written code or tooling to expose the needed members on the containing class (Figure 3).

monolithic class MonoA: attr1 = 1 attr2 = 2

multi-parent class MixA: attr1 = 1 class MixB: attr2 = 2 class NativeA(MixA, MixB): pass

fields + forwarding class RoutedA: def __init__(s): s._a=MixA() s._b=MixB() attr1=property(lambda s:s._a.attr1) attr2=property(lambda s:s._b.attr2)

fields + assignment class AssignedA: def __init__(s): s._a=MixA() s._b=MixB() s.attr1=s._a.attr1 s.attr2=s._b.attr2

*Fig. 3. Same shown outputs, different facts for code to maintain as providers evolve. Inheritance derives both*

pairs; fields need routes. The monolith loses MixA and MixB’s required independent identities.

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

A checked local refactoring. Figure 2’s three AnyIO classes make the gap concrete. The file writer must not gain iteration, and the memory-backed buffered reader must not gain file lifecycle. Across these 4 required implementation–class pairs, every sound one-parent hierarchy leaves at least 1 pair outside inheritance, and the best leaves exactly 1. Keeping ByteReceiveStream as FileReadStream’s single parent and forwarding the missing file-lifecycle pair (three members) to _BaseFileStream by hand passes all 3,934 upstream tests; Section 5 details the member-omission checks, dynamic provider updates, and contract limits (Supplement §9.6). Throughout this paper, we count three kinds of required facts: extra type-identity keys, class– contract memberships, and implementation–class pairs. Each required answer must be preserved by the program. Either the language derives it natively from a declaration, or it sits outside inheritance for hand-written code or tooling to supply, as FileReadStream’s forwarding does above.

Correct maintenance. Correct maintenance keeps the program working while minimizing both the facts programmers have to write by hand and the extra repairs forced by changes. Human factors enter at two exact, named places rather than as vague caveats: misuse (picking a costlier design when a cheaper one was already allowed) and the upfront setup and recurring operating costs of switching. Lemma 2.1 proves a simple asymmetry: banning a feature shrinks the menu of allowed designs without lowering the cheapest price on it (§6.5). A ban saves work only if a team cannot learn to pick a cheaper allowed design. A language on the top rung of Figure 1 is semantically complete: once nominal identities are fixed, multiple contract and implementation parents leave zero hand-written supply and zero forced repairs across any finite sequence of requirements.1 Every lower rung is incomplete and fails on a concrete example (§4), while standing workarounds count at every update even when their code stays untouched.2

The ancestry gap. The ancestry gap 𝑑 ↓ is the fewest required implementation–class pairs that a sound one-parent hierarchy (inheriting only required code) must leave outside inheritance while keeping independently changing providers distinct.3 Because one parent forces every class’s providers onto a single ancestor chain, 𝑑 ↓ is zero if and only if required class sets fit a tree, and strictly positive at every crossing (§4). Three consequences follow. First, workarounds can pass every test and still fail correct maintenance: passing outputs and the inheritance graph alone cannot tell a zero-gap program from a positive-gap one. Second, staying tree-shaped forever cannot be checked automatically. Third, even when every version fits a tree, strict insertions still force one-parent repairs at every update.4

Counting, pricing, and slop. Lines of code measure syntax length; the ancestry gap counts required facts, which depend on requirements rather than syntax.5 Price outside work however you like: per fact, per batch, or with bulk discounts. Multiple parents stay strictly cheaper at every crossing if and only if doing any outside work costs more than doing none (Supplement Theorem 4.2; Proposition 4.16).6 Even with batching, every covered fact still carries a positive share (Corollary 6.2). Slop is code that restates required facts a semantically complete language would derive natively from their original declarations. Under sound one-parent ancestry, Cunningham’s technical debt [20, 28] splits cleanly into two parts: the 𝑑 ↓ pairs forced outside even under the best hierarchy, and the 𝑒𝐻 extra pairs that better refactoring removes (Theorems 4.6 and 4.3). Like garbage in a collected heap, slop is an objective property of the current program and language, regardless of who wrote it. Whereas SlopCodeBench scores agent verbosity and structural erosion heuristically [64], our fact and repair counts have exact definitions and certified minima.

MGH11, UMS3 2 SCT46-51, BWR52 3 Symbols link to the notation appendix, with plain-language readings and AnyIO values; the supplement opens with the same table. Proof codes identify Lean declarations listed in Supplement §§15–16. 4 RCN1-11, PJD1-4, NHF63, IPE21-28, SIP1-7, OLC1-5 5 SDN21, RCN4 6 ACF1-4

Tristan Simas

(a) Four parameters

(b) Three parameters plus unpacking

𝑎

𝑏

𝑐

𝑎

𝑑

𝑏

𝑝 = (𝑐, 𝑑 )

𝑓 (𝑎, 𝑏, 𝑐, 𝑑 )

𝑓 (𝑎, 𝑏, 𝑝 )

four bindings direct; 0 outside

body unpacks: 𝑐 = 𝜋 1 (𝑝 ) , 𝑑 = 𝜋 2 (𝑝 )

same behavior; at least one binding outside

*Fig. 4. A parameter limit illustrates*

the answer-count unit. Four bindings fit four parameters; three leave at least one outside. Tuple construction and projection restore it automatically if compiler-derived; otherwise, the developer supplies it.

Code or generators must still carry every fact the language refuses to derive. Packing four values into Figure 4’s three function parameters still leaves a fourth binding: either the compiler derives it automatically, or the function body unpacks it by hand. A single-parent cap is the exact same bottleneck for inheritance: pairs that do not fit one ancestor chain are still required. With the hierarchy and generator fixed, telling apart 𝑀 possible sets of missing required facts takes at least ⌈log2 𝑀⌉ input bits, regardless of source length (Proposition 4.9).7

Identity and contracts. The same conservation law governs type identity and interface contracts. Deleting a field from a record can make two separately declared types look identical even though the program must still handle them differently. Two types can safely share a purely structural encoding only if they need identical handling after every supported change; no helper computed from identical fields alone can recover a lost distinction (Section 3).8 Contracts state guarantees a class must honor without supplying code. Witsenhausen’s zero-error coloring bound sets the identity-key minimum [102], and tree-shaped class sets govern both interface membership and implementation inheritance (Sections 3–4). Moving left to right in Figure 1 derives more required facts; moving right to left is a language or policy ban.9

Contributions and reader map. (0) A five-rung strict hierarchy (Figure 1; Lemma 2.1). Colliding record meanings, crossing interface memberships, nonempty implementation demand, and crossing code providers witness four strict capacity steps. Theorem 3.2 proves the exact identity-key minimum across schema histories. (1) Program-wide one-parent lower bound (Theorem 4.6). When distinct code providers must sit on one sound ancestor chain per class, the ancestry gap 𝑑 ↓ is the exact minimum outside supply, even with unlimited helper classes, delegation, copy-paste, or code generators. Because providers inherited by one class are comparable, one parent reaches zero if and only if required class sets nest or do not overlap. (2) Forced repair even at zero gap (Theorem 4.14). Adding functionality can require a provider that sits strictly between two existing ancestors. Every such strict insertion forces a one-parent design to delete a parent edge carrying a still-required pair or to rely on forwarding or removal before or after the update. Our evolution construction repeats this insertion at every step while every version stays tree-shaped (gap zero), whereas multiple parents add one edge per update without deleting anything. (3) Lookup conflicts do not disappear under refactoring (Theorem 4.17). With member names fixed, every answer-preserving design (multiple parents, one parent, or no inheritance) pays the exact same 𝑘 specified lookup choices; sound one-parent ancestry simply adds at least 𝑑 ↓ outside pairs on top.

ARI1 8 IDD1-5, NHF11, EVO26-30 FDC2, CAA7

PD1, NOM1, ENC1, SCT1-4, SCT20-26, SCT30-36, BWR43, BWR54, RBF1-2,

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

(4) Certified empirical measurements and executable checks (Sections 3 and 5). Across 20 pinned Python projects, code or tooling would have to supply 12,880 implementation–class pairs without implementation inheritance, 8,792 keeping only each class’s first declared parent, 739 under the certified best sound one-parent hierarchy (removing 91.6% as excess 𝑒𝐻 while leaving 739 as irreducible gap 𝑑 ↓ , with zero-gap controls pip and aiobotocore), and zero with multiple parents (Proposition 4.2). Our installable analyzer computes these certified gaps and validates the AnyIO refactoring and whole-project omission suite. Theorem 6.1 separates behavioral subtyping from requirement choice, and Section 6 prices mechanism adoption against recurring workarounds. Supplement §§9 and 1 provide full certificates and separate answers, operations, and costs; Table 1 distinguishes established foundations from our new results.

Representations Must Preserve Every Required Fact

Every comparison in this paper fixes the program’s requirements before choosing how to represent them. The unifying rule is simple: a representation is valid only if it never erases a distinction the specification still needs. Behavioral correctness means every reachable behavior of design 𝐷 at version 𝑡 stays inside the allowed behaviors [8, 37]. Notice that the required answer depends on the contract: if the specification asks for the full set of permitted outputs, returning one permitted output does not answer that question. Executing one output is a different requirement. One conservation law governs both type identity and inheritance: a representation cannot collapse two cases that require different handling. Section 1’s facts formalize here as required answers 𝑎(𝑥), specialize to implementation–class pairs in Section 4, and accrue as update obligations in 𝐵 rep . Formally, let 𝑋 be the set of interface inputs (the cases the program must handle), and let 𝑎(𝑥) be the required answer for each case 𝑥 ∈ 𝑋 (including output sets). An encoding 𝑒 with decoder 𝑟 preserves required answers if and only if 𝑟 (𝑒 (𝑥)) = 𝑎(𝑥) for every 𝑥 ∈ 𝑋 . The program exposes 𝑒 (𝑥), and the decoder must recover 𝑎(𝑥). Two concrete cases run through the entire paper: • Records and schemas (Section 3): each case is a data meaning, the encoding is the visible record plus any identity key the program keeps, and the answer is how that meaning must be handled. • Inheritance and shared code (Section 4): each case is an implementation paired with a class, the answer is whether that class needs that implementation, and the encoding is whether the program supplies it there. Such a decoder exists if and only if cases that look identical under the encoding always need the same answer (refinement). Grouping cases into the right buckets is not enough. Separating required implementation pairs from forbidden ones still fails if the representation forgets which bucket is supplied and which is excluded (swapping the two labels preserves the partition while inverting the program), so the encoding must preserve each case’s specific answer.10 Maintainability is one instance of this encoder–decoder rule. The cases are version–requirement pairs, and the evidence is retained identity keys, ancestry, and routes outside inheritance.1112

Schemas and safe field deletion. In evolving data schemas, deleting a field can make two separately declared types look identical while still needing different handling. A decoder reading only the visible record works across all reachable values if and only if identical-looking meanings always need the same answer. That is the exact rule for safe field deletion: you can delete a field safely if and only if no two meanings needing different handling become indistinguishable.13 Once visible fields merge two meanings, no helper computed from those fields alone can split them again; an explicit nominal key can.14 Only reachable states count, though leaked state or hidden side channels widen

INT1-7 11 Choosing other cases and evidence recovers safety, liveness, integrity, availability, and projection-limited non-extraction under the same Lean theorem (Supplement Table 5). 12 BPI1 13 BWR3-4 14 IDD1-7, NHF3-4, NHF11

Tristan Simas

what a decoder can see.15 Keeping an identity key restores exact decoding whenever identical visible fields with the same key always require the same answer. The key outlives deleted fields and keeps cases apart after visible records collide (Supplement §3).

req

Inheritance and exact supply. For code reuse, 𝑅𝑡 lists the required implementation–class pairs at version 𝑡. 𝑅𝐷 lists the pairs design 𝐷 actually supplies through inheritance or explicit routes outside req inheritance. Soundness means 𝑅𝐷 ⊆ 𝑅𝑡 (no class gets a forbidden implementation). Completeness req req means 𝑅𝑡 ⊆ 𝑅𝐷 (no class misses a required implementation). Exact supply means both, 𝑅𝐷 = 𝑅𝑡 : every required pair is present and every forbidden pair is absent. Correct maintenance. Let 𝑂𝑡 (𝐷) count the required facts that design 𝐷 leaves for programmers or tooling to write by hand at version 𝑡, and let 𝐵 rep (𝐷) count the repairs forced across updates. Take the lowest possible score on each count separately over all design histories 𝐷 that keep the program working and preserve required answers. A language feature 𝑚 hits the maintenance minimum (correct maintenance) if and only if some valid design history available to 𝑚 hits the lowest possible 𝑂𝑡 (𝐷) and 𝐵 rep (𝐷) on every count. That available design set 𝐷𝑚 ⊆ 𝐷 restricts only native derivations to feature 𝑚, while any sound outside routes (forwarding, registries, or code generation) stay allowed and count in 𝑂𝑡 (𝐷). Keeping the program working and supplying the exact required facts come first; correct maintenance also minimizes hand-written work and forced repairs. Because a semantically complete language still allows forwarding, registries, and code generation, every rung satisfies 𝐷𝑚 ⊆ 𝐷. That puts every feature side by side on the same scale (Lemma 2.1). The repair count 𝐵 rep sums two concrete items across updates: deleted parent edges that break a path carrying a still-required pair, plus missing or removed pairs at both ends of each update. An unchanged missing pair still counts at each endpoint because the language is not deriving it. Every update leaves an active obligation on code, tooling, or verification to keep that outside route consistent with the updated provider (§4.4, §6.6), whereas native inheritance enforces it automatically; Theorem 4.14(4) separately proves 𝛿 + 𝜋 ≥ 𝑛 counting each update at most once. The evolution history itself fixes how required facts change.16

Lemma 2.1 (A ban only helps if you can’t learn) 17 . Fix requirements, histories, and cost. Designs in this comparison preserve required answers and behavior. Enlarging their set never raises its minimum. For attained minima, removal preserves it iff an optimum remains, and strictly raises it otherwise. A dominated feature has a retained answerand behavior-preserving replacement costing no more per design using it, so removal preserves the minimum. The same monotonicity holds on every maintenance count separately.

Read Lemma 2.1 directly: shrinking the allowed design set 𝐷 ′ ⊆ 𝐷 can never lower its minimum. If some cheapest design survives the ban, the optimum stays the same (banning a dominated feature lands here); if none survives, the minimum strictly rises. Untouched designs keep their exact structural counts (𝑂𝑡 (𝐷), 𝐵 rep (𝐷)) by identity, and they keep their user cost whenever the language implementation absorbs the feature’s complexity once (Corollary 6.3). A ban can save cost only if the team was already ignoring a cheaper option in 𝐷, violating Sen’s Property 𝛼 [84] whenever their original pick survives. Under fixed costs, any team that learns to pick the cheaper design beats the ban after a finite ramp-up. A ban stays cheaper in the long run if and only if recurring misuse or adoption cost stays at least the repair price 𝑞 forever (Corollary 6.2; Section 6.5).

PJD1-4

INT1-7, BPI1, BWR37-39, BWR57, OPT21-22

OPT13, OPT17-19, OPT23-27

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Once nominal identities are fixed, multiple contract and implementation parents hit zero on every count for every finite declared supply history, including removals. Every lower rung fails on single-version examples (Corollary 4.12; Supplement §4.5).18 The specification fixes both the table and allowed refactorings. Every lower bound in this paper takes a fixed finite table before any language feature is chosen. Changing that table changes the specification rather than beating the bound (Corollary 4.19). No algorithm can certify all and only tree-shaped futures (Theorem 4.20). Even between two tree-shaped versions, strict insertion forces one-parent repair (Theorem 4.14(0)). Fixing the table means naming three things: where each required fact is declared, which classes must and must not get it, and which implementations can evolve independently and must stay distinct providers. Unknown or external cases stay unscored; adding them requires recomputing the table and its gap. Section 5 recovers these tables directly from pinned source code.19 The same specification decides which refactorings are legal. A legal refactoring preserves every required fact on every reachable input. Identical fields or base lists on today’s snapshot never justify merging two declarations. Merging is valid only when no required fact separates them across any supported change. When implementations agree across supported changes while identities differ, share the implementation and keep the identities separate (Theorem 4.8). Dropping a required fact is a specification change, not a free refactoring (Corollary 4.19). Catching missing connections requires checking the full supply map, because passing tests only sample reachable states while exact supply covers all of them. Finally, identity-key costs and ancestry gaps are completely separate problems (Section 6.3).20

Without Nominal Types, You Maintain the Identity Keys Yourself

Structural typing identifies values solely by their visible fields or methods. That works only when meanings that can come to look identical always need the same handling across every supported change. Whenever two meanings can collide in structure while still needing different handling, the program must carry an explicit identity key. Nominal typing records that key natively on the declaration. In a structural language, programmers build it by hand, for example with TypeScript’s unique symbol brands. If the running program needs to tell values apart at runtime, the key must also survive into runtime. Runtime brands store and check a symbol-keyed property, whereas type-only (phantom) brands vanish at compile time and cannot stop runtime forgery [50, 51, 55, 56]. Fix a finite set of meanings, their supported record edits, and their required handling. Figure 5 shows how deleting one field creates a collision and fixes the minimum naming cost.

Proposition 3.1 (Looks like a duck, but it honks) 21 . A test based only on structure recovers the required answer exactly when every same-looking group needs one answer. An independent nominal key can always make the record and key together sufficient and may be constant when structure suffices. A reachable extension can add a same-looking meaning on which every test based only on structure fails while distinct nominal names still distinguish the meanings.

Once a supported change adds a same-looking meaning with different behavior, structural checks break and have to be replaced. A nominal naming rule already keeps them apart with no edit. Starting from no declaration, writing nominal identity up front takes one addition. Starting structural and adding nominal evidence later takes two additions, and replacing structural checks with nominal ones takes three changes (two additions and one removal; Supplement §3). Trying to defer keys by budgeting for later key rewrites has an exact price too. Suppose an adversary

SCT9, MGH9-11, UMS1-5 19 SCT2, SCT32, SDN1, IPE21-28, BWR43-44, BWR54 20 INT5, BWR29-30, BWR37-38, SDN15-18 21 PD1, IDD1-5, EVO23-30, EVO41, PJD1, INT3, NHF3-5, NHF11, OWM1, IMR1-5

Tristan Simas

can reveal an arbitrary nonoverlapping pairing (matching) of colliding meanings among 𝑛 ≥ 2 meanings, and your repair budget lets you rekey at most 𝑟 individual meanings afterward within a fixed palette of key values (assigning each rekeyed meaning another key from that palette). You still need a palette of at least max{2, 𝑛 − 2𝑟 } distinct key values up front, and with zero repair budget (𝑟 = 0), every meaning needs its own key (Supplement §3).22 To count the fewest keys needed across a whole history, build the confusability graph 𝐺 req : join two meanings by an edge whenever some reachable version makes their visible records identical even though they require different handling (formal trace definition: Supplement §3). Assigning stable keys is graph coloring: colors are key values, and any two meanings joined by an edge must receive different keys. Theorem 3.2 (Collisions set the key count) 23 . A key assignment is safe at every reachable state exactly when it gives different keys to the endpoints of every edge. The fewest stable key values across the declared reachable histories is the chromatic number of 𝐺 req , even when today’s records differ.

Because a single shared default key requires no extra maintained name, a nonempty relation needs 𝜒 (𝐺 req ) − 1 extra names beyond one constant key. When packages maintain separate key namespaces, the total is the sum of each package’s 𝜒 − 1 extra names, which can differ from 𝜒 − 1 of the pooled graph.24 Stable identity across histories. Keys that separate every type on today’s snapshot can still collide after a future edit. Stable maintenance has to keep every distinction the specification needs across supported changes. Witsenhausen’s zero-error coding theorem gives the coloring rule on a fixed graph [102]; Theorem 3.2 extends it across histories. Finite schema policies can be checked directly, but open-ended generators cannot. Unsafe histories have finite colliding examples, yet deciding whether a generator stays collision-free forever is as hard as deciding that a program never halts (co-r.e.-complete), even with just two meanings and finite visible records [77]. That undecidability holds for every fixed key budget 𝐵 ≥ 1 (allowing at most 𝐵 meanings to share a record) and even when every generator is guaranteed to terminate. A termination proof does not make safe erasure decidable.25 Supplement §§5–7 give fixed-field constructions and known-schema bounds.26 The gap between today’s snapshot and history can be exponential. In one sharp construction with  𝑁 = 2𝑘 meanings, 𝑘 + 𝑘2 Boolean fields distinguish every meaning today, and any single supported field deletion leaves at most two meanings looking alike. Yet every pair of meanings collides under some supported deletion, forcing all 𝑁 meanings to carry distinct keys (Supplement §6).27

Measured identity collisions in Protocol Buffers, TypeScript, and Go. Declarations expose distinctions; they do not manufacture them. Reconstructing conflict graphs from sampled historical

MRC1-9 PST1-4

EVO17-18, EVO42-43

EVO40

UND19-22, UND42-43

DEC1, UND23-30, UND40

FLD1-8,

(a) Before deletion 𝑎 : (00, 𝛼 )

after deletion

(b) Two labels suffice

𝑎 : (0, 𝛼 ) remove field

𝑏 : (01, 𝛼 )

𝑏 : (0, 𝛼 )

𝑐 : (10, 𝛽 )

𝑐 : (1, 𝛽 )

𝑎 : 𝜅1

𝑏 : 𝜅2

𝜒 (𝐺 req ) = 2: two labels 𝑛 id = 2 − 1 = 1: one extra label

𝑐 : 𝜅2

*Fig. 5. (a) Deletion merges 𝑎 and 𝑏’s visible records and tags, although they require 𝐴1 and 𝐴2 ; 𝑐 also requires*

𝐴2 . (b) Their edge forces two labels, one beyond a shared label. Isolated 𝑐 can share either; shown sharing 𝑏’s.

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

versions can only miss unseen collisions, so every key count below is an exact lower bound on the full history.28 • Temporal Protocol Buffers. Across 439 pinned snapshots and 4,020 message–field-number slots, 50 fields were deleted and 36 were left unreserved. 8 field numbers were later reused with a different name, type, cardinality, or oneof group, forcing 2 keys to separate the colliding meanings. Reserving a field number at deletion blocks reuse and enforces safe erasure [70, 93], though it cannot recover erased identity from structure alone (certificates: Supplement §10). • TypeScript branded types. Stripping brand markers from normalized public declarations across 150 npm packages finds 200 distinct persistent brands in 19 packages (the other 131 contain none and stay unscored). Exact package-local graph colorings force 7 extra names. Collisions that appear only across history occur in 5 packages and account for 4 of those 7 extra names (in expect-type, the historical edge leaves the chromatic number unchanged). For instance, stripping brand markers makes type-fest 4.3.3’s MultiTagContainer and TagContainer look identical. That forces two permanent keys over sampled history versus one on the latest snapshot alone. Separately, 102 of the 200 brands lack verified runtime identity evidence (protocol, certificates, and runtime rules: Supplement §11 [60]). • Go standard library (1.0–1.26). Trying to tell named types apart across packages using only nonempty sets of directly declared method signatures (excluding methods promoted from embedded types [95]) still forces 40 extra names (41 keys) for value types and 75 extra names (76 keys) for pointer types, matching the worst sampled releases (Supplement §12). Across every supported change, nominal identity never needs more extra keys than structural identity. Any look-alike pair needing different handling makes that advantage strict.29

Contract membership: nominal admission versus structural matching. Identity keys distinguish individual meanings; contract membership asks which classes are admitted to an interface or contract. An ordinary abstract base class (ABC) has no shape-accepting __subclasshook__, unlike parts of Python’s collections.abc. Inheriting from an ABC lets your own subclasses opt in, and ABC.register admits unowned classes together with their descendants, though neither supplies method implementations [73]. Proposition 3.3 (If it quacks, it’s in) 30 . Assume every required member matches the contract. Structural membership is exact through every supported change exactly when every reachable match is required. Nominal inheritance or registration is exact when its admitted declarations are exactly the required members and membership is closed under descendants. An unwanted reachable match refutes structural membership; nominal admission still follows its declared edges. Registering a class with an ABC adds a nominal contract edge outside the class body, and descendants inherit that membership automatically. By contrast, a flat registry that does not propagate membership to descendants acts as an outside layer (Theorem 4.4). Under structural typing, a supported change can add an unrelated class with the same method shape, and structural checking admits it automatically. Only an explicit nominal rule excludes accidental matches. Merely owning the code does not, and inheriting from a Python Protocol does not stop unrelated matching classes from being admitted. Runtime structural checking is weaker still.31 Identity keys keep meanings apart; inheritance supplies shared code. Section 4 proves the exact floor on missing implementation pairs.

EVO38-39 29 HVD3, HVD4, HVD7 30 SCM1-4 31 Without @runtime_checkable, isinstance raises an error on a Protocol; with it, Python checks only attribute presence, so incompatible method signatures still match [46, 75].

Tristan Simas

Five results carry this section. Theorem 4.6 proves that the table minimum 𝑑 ↓ holds across every sound one-parent design, even with unlimited helpers, delegation, copy-paste, or code generators. Theorem 4.11 shows that over-inheriting and deleting unwanted methods stays costly whenever deletion is non-free. Theorem 4.14 proves that even a zero-gap tree forces repair at every strict insertion. Theorem 4.17 proves that refactoring away multiple parents eliminates zero name clashes, and Theorem 4.20 proves that promising you will never need a crossing is undecidable. We represent a program’s code-reuse requirements as a table 𝑅 req . Its rows are independently evolving shared implementations, its columns are classes, and an entry (𝑓 , 𝑐) ∈ 𝑅 req means class 𝑐 needs implementation 𝑓 . The program’s supported changes fix this table uniquely (Proposition 4.21). Contract parents (such as interfaces) supply no code. Single implementation inheritance puts every class’s code providers on one ancestor chain, whereas multiple inheritance lets a class inherit from separate providers (neither inheriting from the other). Whenever removing an inheritance path leaves a class without code it still needs, programmers or tooling have only two choices: forward the missing pair by hand, or over-inherit and remove an unwanted pair.32

Without Multiple Parents, You Write the Missing Inheritance Yourself

Result Theorem 3.2 Proposition 4.2 Theorem 4.6 Theorem 4.11 Theorem 4.14 Theorem 4.17 Proposition 4.18 Theorem 4.20

Foundation Witsenhausen FCA; phylogeny Chen et al. Chen’s flip distance This paper This paper Cook–Palsberg [19] Halting reduction

Added scope or result Histories and package-local namespace sums Multiple parents derive every finite map Table hardness; minimum over program designs Weighted removal; 𝜆 ≥ 𝑑 ↓ threshold Strict-insertion repair; every-step history Conflict invariance across answer-preserving representations Routing and precedence counts for open recursion Permanent tree shape is co-r.e.-complete

*Table 1. Established foundations and what this paper adds.*

Return to AnyIO’s crossing in Figure 2: the writer needs only file code, the buffered reader needs only iteration, and the file reader needs both, making four required pairs in all. With one parent per class, the best you can do is keep iteration ancestry for both readers and file ancestry for the writer, then forward the file reader to its file provider by hand. That inherits three pairs and leaves one outside inheritance. Even with unlimited helper classes or code generators, the exact minimum outside count is one (Theorems 4.5 and 4.6). Because any additive pricing is a sum of per-pair charges, unit charges count these required pairs directly (Proposition 4.16). Call the set of classes needing implementation 𝑓 its required set. One parent can derive every required pair if and only if any two required sets nest or do not overlap; that is, the family of required sets is laminar, or tree-shaped. Formally, the declarations 𝑁 include the consumer classes 𝐶. Each implementation 𝑓 lives in its own provider declaration 𝑜 𝑓 and is needed by the set 𝐴 𝑓 ⊆ 𝐶. Write 𝑜 𝑓 ⪯ 𝑐 when class 𝑐 inherits from provider 𝑜 𝑓 ; two providers are comparable when one is an ancestor of the other. For a guided lookup of every symbol in dependency order, with Figure 2’s values attached, see the supplement’s opening notation table. Splitting independently evolving implementations into their own provider classes never makes a one-parent hierarchy worse: splitting providers cannot raise the minimum outside supply.

DEC5-6

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Proposition 4.1 (Splitting is free) 33 . Separate providers cannot increase minimum one-parent outside supply. In a fixed hierarchy, each implementation may use its largest available descendant set contained in its required set; equal required sets may all use the largest of their retained sets. When class 𝑐 does not inherit implementation 𝑓 , a forwarding map 𝜑 (𝑓 , 𝑐) routes 𝑐 to a target class 𝑣 that inherits provider 𝑜 𝑓 . Class 𝑐 therefore receives implementation 𝑓 either by inheriting 𝑜 𝑓 natively, or by forwarding to a class 𝑣 that inherits it. Per-pair forwarding, non-propagating registries, adapters, and generated routes all supply missing pairs outside inheritance. Native delegation features have their own fixed limits: Kotlin’s by forwards an interface with one declaration, and Rust’s Deref follows a single target chain [41, 79]. Stein models delegation as inheritance [88], whereas per-pair delegation here is outside supply counted in the lower bound. Copying a provider’s code body into a consumer also supplies a pair outside the original provider’s ancestry; pasting the body does not make the consumer inherit the provider (Theorem 4.7).34 Propagation through ancestry. An unoverridden method added to a code provider reaches every consumer class automatically if and only if that provider has zero pairs left outside inheritance. Otherwise, forwarding code or a shared forwarding rule has to cover the missing classes. In Figure 2, adding a method to ByteReceiveStream reaches both the file reader and the buffered reader automatically. After converting to one parent, adding a method to _BaseFileStream reaches the writer directly, but reaches the file reader only if its forwarding code or rule handles it. The next proposition states the exact static divide between one parent and multiple parents.
