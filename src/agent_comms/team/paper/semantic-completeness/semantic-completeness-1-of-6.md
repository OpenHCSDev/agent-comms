# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 1 of 6. Read the parts in order. Figures and tables are PNG files in `figures/`.

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance TRISTAN SIMAS, McGill University, Canada

Language designers often drop nominal types or multiple inheritance to reduce programmer burden, yet the Java and Go rationales measure nothing. Dropping a feature does not remove the type distinctions, interface memberships, or shared code a program needs; programmers or tooling must write and maintain those links by hand as the specification changes. A semantically complete language derives all three automatically, whereas an incomplete one forces slop (code restating facts a complete language derives once) and a recurring slop tax of writing, tracking, and repairing it, even under correct factoring. Across 20 pinned Python projects, classes need shared code from another class 12,880 times (required implementation–class pairs). Without inheritance, code or tooling must carry all 12,880 links. Keeping each class’s first parent leaves 8,792 outside inheritance, the best one-parent hierarchy leaves 739 (certified exact), and multiple parents leave 0. Even if stateless default methods (as in Java and C#) were free, state-bearing providers alone still leave 236 links outside. Among 150 top pure-Python packages, at least 24 of 65 with 50+ classes have a positive one-parent gap (36.9%, 34 unscored). Every structural bound and primary minimum is machine-checked in Lean. Reparenting, helpers, delegation, and code generators cannot beat the one-parent floor without inheriting unwanted code. Even when every snapshot fits a tree, inserting new shared code between existing ancestors forces every one-parent policy to reparent at every update or freeze the hierarchy and turn 𝑛 linear additions into at least 𝑛(𝑛 + 1)/2 quadratic outside debt, whereas multiple parents add one edge. Multiple inheritance is native composition of independent implementations, and banning a feature never lowers the cheapest design.

CCS Concepts: • Software and its engineering → Maintaining software; Inheritance; Software evolution; Data types and structures; • Theory of computation → Type theory; Computability. Additional Key Words and Phrases: software maintenance, multiple inheritance, refactoring, technical debt, semantic completeness, typing, inheritance, schema evolution, correct maintenance, Lean ACM Reference Format: Tristan Simas. 2026. Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance. ACM Trans. Softw. Eng. Methodol. 1, 1, Article 1 (December 2026), 54 pages.

Introduction

Software engineering teaches the choice between inheritance and composition as a preference: “favor composition” [39]. This preference is not backed up by a measure of how much work a program leaves for developers to write and keep correct as the specification changes. The irreducible currency of that work is the fact: one thing a program must get right to meet its specification. Two programs with identical behavior can leave developers maintaining different numbers of facts. Lines, hours, and money are exchange rates on that currency, and at every rate that charges anything, a program that leaves no hand-maintained facts is cheaper than one that leaves some. Slop is the overcharge: facts written by hand that a semantically complete language derives once from their original declarations. In a complete language, all slop is avoidable and correct factoring removes it completely. When a language lacks a needed feature, part of the slop is still avoidable, while the rest is forced by the missing feature so no program in that language can remove it (§4). Counting hand-maintained facts matters even more now that coding agents write so much code. Agents pass functional checkpoints while their code grows longer and its structure erodes every round [76], for instance by stacking duplicated wrappers, copy-pasted forwarding, and manual checks instead of using built-in types and inheritance. Passing tests never catch this: by Corollary 4.10, green runs

Author’s Contact Information: Tristan Simas, tristan.simas@mail.mcgill.ca, McGill University, Montréal, Québec, Canada.

Tristan Simas

←

ban nominal identity

← ban multiple contracts

←

ban impl. inheritance

←

ban separate impl. providers

Structural only shape

⊊

One contractparent chain stable identity

⊊

Multiple contracts all memberships

⊊

Providers on one chain per class

⊊

Multiple impl. parents every relation

*Fig. 1. Built-in language features form one strict chain (arrows: bans). Fills: gray, shape; blue, contracts; green,*

implementation; darker, multiple parents. Languages may sit off-chain; AnyIO’s three-class crossing (Figure 2) proves both single-to-multiple-parent steps are strict (§4).

cannot tell code that uses built-in derivations apart from code that writes the same facts out by hand. This paper defines the count, proves its minimum, and measures it in real projects. Programming languages differ in what they derive for you automatically: nominal type identities (names that keep types distinct even when their fields look alike), interface contracts (promises a class must honor without inheriting code), and shared implementations. When language designers drop a feature like nominal types or multiple inheritance, they usually argue that fewer features mean less work for developers. Java’s design notes link dropping features to lower programmer burden, and Go credits implicit interfaces with less bookkeeping [42, 109]. Neither measures anything. Meanwhile, practice moved back toward deriving more in the language: Java 8, C# 8, and Swift 2 added stateless default methods across multiple interfaces, and PHP 5.4 added traits that also carry properties [6, 65, 74, 78, 79]. The Software Engineering Body of Knowledge (SWEBOK) states the engineering goal plainly: cost-effective support and integrity-preserving modification [119]. If another built-in feature always does the same job at no extra cost, dropping the feature leaves the best cost unchanged (Lemma 2.1). Drop a feature that nothing else replaces, and whenever a program’s specification needs it, the work does not vanish. The programmer just has to write it by hand and keep fixing it when the specification changes. We count that forced work and prove which parts no design in the restricted language can remove. An implementation is any concrete method, property, or attribute behavior (including Python descriptors) that evolves together as one unit and is expected from one or more classes, as opposed to a contract, which states a promise without supplying code. A code provider (or simply provider) is the class that declares that implementation. Each requirement that a class receive an implementation from a provider is one required link, written as an implementation–class pair (or pair). In Figure 2, AnyIO’s file provider serves the writer and the file reader, while its iteration provider serves the file reader and the buffered reader. That gives four required pairs in all: two for the file reader, and one each for the other two classes. In standard inheritance, a class gets its own members plus everything from its parents [25]. With one parent, every provider a class inherits has to sit on one ancestor chain, and a lookup order (precedence) settles same-name conflicts (Theorem 4.18). Read from the provider’s side, that single-chain rule works only when the groups of classes needing each provider fit a tree: any two groups either nest or stay separate. In Figure 2, the file group and the iteration group overlap at the file reader, and neither contains the other. We call that overlap a crossing. Multiple inheritance lets a class inherit code, descriptors, or state from separate parents (neither inheriting from the other) and handles crossings directly. A parent declaration pulls its members into the child automatically. A field just stores another object, leaving hand-written code or tooling to expose the needed members on the containing class (Figure 3).

A checked local refactoring. Figure 2’s three AnyIO classes make the gap concrete. The file writer must not gain iteration, and the memory-backed buffered reader must not gain file lifecycle. Call a hierarchy sound when it never gives a class unwanted code. Across these 4 required pairs, every

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

# Selected provider bases only . # Bodies and other bases omitted . class FileWriteStream ( _BaseFileStream ): ... class FileReadStream ( _BaseFileStream , ByteReceiveStream ): ... class BufferedByteReceiveStream ( ByteReceiveStream ): ...

𝑊

FR

𝐵

file

iteration

*Fig. 2. AnyIO crossing (selected providers) [5]. The file writer (𝑊 ) needs file lifecycle; buffered reader (𝐵),*

iteration; file reader (FR), both. Neither group contains the other.

monolithic class MonoA: attr1 = 1 attr2 = 2

multi-parent fields + forwarding fields + assignment class MixA: attr1 = 1 class RoutedA: class AssignedA: class MixB: attr2 = 2 def __init__(s): def __init__(s): class NativeA(MixA, MixB): pass s._a=MixA() s._a=MixA() s._b=MixB() s._b=MixB() attr1=property(lambda s:s._a.attr1) s.attr1=s._a.attr1 attr2=property(lambda s:s._b.attr2) s.attr2=s._b.attr2

*Fig. 3. Same runtime behavior, different facts for code to maintain as providers evolve. Inheritance derives*

both pairs; fields need routes. The monolith loses MixA and MixB’s required independent identities.

sound one-parent hierarchy leaves at least 1 pair outside inheritance, and the best leaves exactly 1. Keeping ByteReceiveStream as FileReadStream’s single parent and forwarding the missing file-lifecycle pair (three members) to _BaseFileStream by hand passes all 3,934 upstream tests. Section 5 and Supplement §?? detail the member-omission checks, dynamic provider updates, and contract limits. Throughout the paper, we count three kinds of required facts: extra type-identity keys, class– contract memberships, and implementation–class pairs.1 The program must preserve every required fact. Either the language derives it automatically from a declaration, or it sits outside inheritance for hand-written code or tooling to wire up, as FileReadStream’s forwarding does above.

Correct maintenance. Correct maintenance keeps the program working while minimizing both the facts programmers write by hand and the extra repairs forced by updates. Recent long-horizon benchmarks such as SlopCodeBench track how iterative, multi-turn maintenance accumulates verbosity and structural erosion heuristically [76]. In this paper, we use slop in an exact, technical sense analogous to garbage in a managed heap: redundant code restating facts a semantically complete language derives once, and we prove machine-checked lower bounds separating slop caused by poor factoring from the irreducible slop tax forced by the language itself. Human factors enter at two concrete places rather than as vague caveats: misuse (picking a costlier design when a cheaper one was already allowed), finite upfront learning and migration costs (𝐾𝑎 ), and any irreducible per-update overhead that persists after learning (𝑟 𝑎 ). Lemma 2.1 and Section 6.5 prove a simple asymmetry: banning a feature shrinks the menu of allowed designs without lowering the cheapest price on it. A ban saves work only if a team cannot learn to pick a cheaper allowed design. A language on the top rung of Figure 1 is semantically complete for type identities, interface memberships, and shared code: once nominal type identities are fixed, multiple contract and implementation parents leave zero hand-written links and zero forced repairs across any finite sequence of specifications.2 Every lower rung is incomplete and fails on a concrete example (§4). Across

1 Hyperlinked symbols jump to the notation appendix at the end of this paper, with plain-language readings and AnyIO values; the supplement opens with the full table.Footnote proof codes (such as MGH11) identify machine-checked Lean declarations listed in Supplement §§15–16. The supplement, Lean proofs, and replay artifact are archived on Zenodo (https://doi.org/10.5281/zenodo.24847527). 2 MGH11, UMS3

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

the fact-count unit. Four bindings fit four parameters; three leave at least one outside. Tuple packing and unpacking restore it automatically if compiler-derived; otherwise, the developer supplies it.

updates, standing workarounds still count at every step even when their code stays untouched, because the language is not deriving or enforcing them.3

The ancestry gap. The ancestry gap 𝑑 ↓ is the fewest required implementation–class pairs that a sound one-parent hierarchy must leave outside inheritance while keeping independently changing providers separate. It is the most charitable forced floor on the ladder. One-parent implementation inheritance sits directly below multiple parents; stepping further down the rungs (dropping implementation inheritance, multiple contracts, or nominal identity) only pushes hand-written work higher, up to every required implementation pair (|𝑅 req |), missing interface memberships, and manual identity keys. Because one parent forces every class’s providers onto one ancestor chain, 𝑑 ↓ is zero if and only if the required class groups fit a tree, and strictly positive at every crossing (§4). Three consequences follow. First, workarounds can pass every test and still fail correct maintenance: passing outputs and the inheritance graph alone cannot tell a zero-gap program from a positive-gap one. Second, no algorithm can check whether a codebase will stay tree-shaped forever. Third, a zero snapshot gap does not guarantee repair-free evolution (Theorem 4.15).4

Counting, pricing, and slop. Lines of code measure syntax length. The ancestry gap counts required facts, which depend on the program’s specification rather than syntax (even when no formal spec document is written, a latent specification still exists whenever a program can have a bug).5 Price outside work however you like: per fact, per batch, or with bulk discounts. By Corollary 4.13 and Proposition 4.17, multiple parents stay strictly cheaper at every crossing if and only if doing any outside work costs more than doing none.6 By Corollary 6.2, even with batching, every covered fact still carries a positive share. Slop is code that restates required facts a semantically complete language would derive natively from their original declarations. By Theorems 4.6 and 4.3, sound one-parent inheritance splits Cunningham’s technical debt [26, 35] into two exact parts: the 𝑑 ↓ pairs forced outside by the one-parent limit, and the 𝑒𝐻 avoidable pairs that better factoring removes. Multiple parents drop the forced floor to 0. Like garbage in a collected heap, slop is an objective property of the current design, its specification, and the language, regardless of who wrote it. Whereas SlopCodeBench scores agent verbosity and structural erosion heuristically [76], our fact and repair counts have exact definitions and certified minima. Code or generators must still carry every fact the language refuses to derive. Packing four values into Figure 4’s three function parameters still leaves a fourth binding: either the compiler derives it automatically, or the function body unpacks it by hand. A single-parent cap is the exact same bottleneck for inheritance: pairs that do not fit one ancestor chain are still required. With the hierarchy and generator fixed, Proposition 4.9 proves that telling apart 𝑀 possible sets of missing facts takes at least ⌈log2 𝑀⌉ input bits, regardless of source length.7

SCT46-51, BWR52

RCN1-11, PJD1-4, NHF63, IPE21-28, SIP1-7, OLC1-5

SDN21, RCN4

ACF1-4

ARI1

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Identity and contracts. The same conservation law governs type identity and interface contracts. Deleting a field from a record can make two separately declared types look identical even though the program must still handle them differently. As Section 3 proves, two types can safely share a purely structural encoding only if they need identical handling after every supported change. No helper computed from identical fields alone can recover a lost distinction.8 Contracts state guarantees a class must honor without supplying code. Witsenhausen’s zero-error graph-coloring bound sets the identity-key minimum [120], and tree-shaped class sets govern both interface membership and implementation inheritance (Sections 3–4). Moving left to right in Figure 1 derives more required facts. Moving right to left is a language or policy ban.9

Contributions and reader map. (0) A five-rung strict hierarchy (Figure 1; Lemma 2.1). Four concrete cases separate the five rungs: colliding record types, overlapping interfaces, any class needing shared code, and overlapping code providers. Theorem 3.2 proves the exact fewest identity keys needed across schema edits. (1) Program-wide one-parent lower bound (Theorem 4.6). When distinct providers must sit on one sound ancestor chain per class, the ancestry gap 𝑑 ↓ is the exact minimum left outside inheritance, even with unlimited helper classes, delegation, copy-paste, or code generators. One parent reaches zero if and only if the required class groups nest or never overlap. (2) Forced repair even at zero gap (Theorem 4.15). Inserting a provider strictly between existing ancestors forces every one-parent policy to break a still-required inheritance path or use forwarding or removal at an endpoint. Our sequence repeats this at every update with gap zero throughout; multiple parents retain every old edge and add one. In the worst case, freezing the one-parent hierarchy to avoid reparenting turns 𝑛 linear single-edge additions into at least 𝑛(𝑛 + 1)/2 quadratic outside debt. (3) Lookup conflicts do not disappear under refactoring (Theorem 4.18). With member names fixed, every working design (multiple parents, one parent, or no inheritance) must resolve the exact same 𝑘 name clashes. Sound one-parent inheritance simply adds at least 𝑑 ↓ hand-written pairs on top. (4) Certified empirical measurements and executable checks (Sections 3 and 5). Across 20 pinned Python projects, classes need 12,880 implementation–class pairs, and keeping each class’s declared first parent leaves 8,792 outside inheritance. The certified best sound one-parent hierarchy cuts 91.6% of that as avoidable excess 𝑒𝐻 and still leaves 739 as the irreducible gap 𝑑 ↓ , with zero-gap controls pip and aiobotocore. By Proposition 4.2, multiple parents leave zero. Even that optimal one-parent floor is a charitable baseline: languages with no state-bearing inheritance (such as Rust or Haskell) lose the entire stateful ancestry share rather than only the 8.4% crossing floor, and structural single-inheritance languages (such as TypeScript) pay this entire implementation gap on top of the separate manual identity-key tax. Our installable analyzer computes these certified gaps and validates the AnyIO refactoring and whole-project omission suite. Theorem 6.1 separates behavioral subtyping from specification choice, and Section 6 prices feature adoption against recurring workarounds. Supplement §§?? and ?? separate answers, operations, and costs and provide full certificates, while Table 1 distinguishes established foundations from our new results.

IDD1-5, NHF11, EVO26-30

PD1, NOM1, ENC1, SCT1-4, SCT20-26, SCT30-36, BWR43, BWR54, RBF1-2, FDC2, CAA7

Tristan Simas

Every comparison here fixes the program’s specification before choosing how to implement it. A specification does not have to be written down formally to exist: the only way a program can have no specification is if it can have no bugs, because calling any behavior a bug already presupposes an expected behavior. Even when left implicit, that latent specification is what makes correctness possible to discuss. Write design 𝐷 for a concrete program implementing that specification. The unifying rule is simple: a design is valid only if it never erases a distinction the specification still needs. A design 𝐷 is behaviorally correct when every reachable behavior of 𝐷 at version 𝑡 stays inside what the specification allows [9, 45]. One conservation law governs both type identity and inheritance: a design cannot collapse two cases that require different handling. Section 1’s facts become required answers 𝑎(𝑥) here. In Section 4, each case is an implementation–class pair; across updates, missed or broken links add up in the repair count 𝐵 rep . Formally, let 𝑋 be the set of cases the program must handle, and let 𝑎(𝑥) be the required answer for each case 𝑥 ∈ 𝑋 (including output sets: if the specification asks for the full set of permitted outputs, returning one permitted output is a different specification). An encoding 𝑒 with decoder 𝑟 preserves required answers if and only if 𝑟 (𝑒 (𝑥)) = 𝑎(𝑥) for every 𝑥 ∈ 𝑋 . The program exposes 𝑒 (𝑥), and the decoder must recover 𝑎(𝑥). Two concrete cases run through the paper: • Records and schemas (Section 3): each case is a data meaning. The encoding is the visible record plus any identity key the program keeps, and the answer is how that meaning must be handled. • Inheritance and shared code (Section 4): each case is a (provider, class) pair. The answer is whether that class needs that provider’s code, and the encoding is whether the program gives it that code. Such a decoder exists if and only if cases that look identical under the encoding always need the same answer (formally, the encoding refines the answer). Putting cases into the right two buckets is not enough. If a design swaps which pairs are included and which are excluded, the partition stays identical while the program does the exact opposite, so the encoding must preserve each case’s specific answer.10 Maintainability is one instance of this encoder–decoder rule.11 The cases are version–specification pairs, and the encoding is retained identity keys, ancestry, and routes outside inheritance.12

Representations Must Preserve Every Required Fact

Schemas and safe field deletion. In evolving data schemas, deleting a field can make two separately declared types look identical while still needing different handling. A decoder reading only the visible record works across all reachable values if and only if identical-looking meanings always need the same answer. That is the exact rule for safe field deletion: you can delete a field safely if and only if no two meanings needing different handling become indistinguishable.13 Once visible fields merge two meanings, no helper computed from those fields alone can split them again; an explicit nominal key can.14 Only reachable states count, though leaked state or hidden side channels widen what a decoder can see.15 Keeping an identity key restores exact decoding whenever identical visible fields with the same key always require the same answer. The key outlives deleted fields and keeps cases apart after visible records collide (Supplement §??). req

Inheritance and exact coverage. For code reuse, 𝑅𝑡 lists the required implementation–class pairs at version 𝑡. 𝑅𝐷 lists the pairs design 𝐷 actually provides through inheritance or explicit req routes outside inheritance. Soundness means 𝑅𝐷 ⊆ 𝑅𝑡 (no class gets a forbidden implementation). req Completeness means 𝑅𝑡 ⊆ 𝑅𝐷 (no class misses a required implementation). Exact coverage means req both, 𝑅𝐷 = 𝑅𝑡 : every required pair is present and every forbidden pair is absent.

INT1-7 11 BPI1 12 Choosing other cases and encodings recovers safety, liveness, integrity, availability, and secrecy against a viewer who sees only part of the state under the same Lean theorem (Supplement Table ??). 13 BWR3-4 14 IDD1-7, NHF3-4, NHF11

## 15 PJD1-4

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Correct maintenance. Keeping the program working and giving every class its exact required facts come first; correct maintenance also minimizes both static hand-written work and forced repairs across updates. For a design history 𝐷, let 𝑂𝑡 (𝐷) count the required facts left for programmers or tooling to write by hand at version 𝑡, and let 𝐵 rep (𝐷) count the repairs forced across updates (which can stay nonzero even when every single version has 𝑂𝑡 (𝐷) = 0). Let D be the set of all design histories 𝐷 that keep the program working and preserve required answers, and let D𝑚 ⊆ D restrict only native derivations to language capacity (feature set) 𝑚, while hand-written workarounds (forwarding, registries, or code generation) stay allowed and count in 𝑂𝑡 (𝐷). Take the lowest possible score on each count separately over D. A language capacity 𝑚 hits the maintenance minimum (correct maintenance) if and only if some history 𝐷 ∈ D𝑚 hits the lowest possible 𝑂𝑡 (𝐷) and 𝐵 rep (𝐷) on every count. Because a semantically complete language still allows forwarding, registries, and code generation, every rung satisfies D𝑚 ⊆ D, putting every feature on the same scale (Lemma 2.1). Across updates, every one-parent step either deletes a parent edge carrying a still-required pair or leaves an unenforced outside route that code, tooling, or verification must keep in sync with the updated provider (§4.4, §6.6), whereas native inheritance enforces it automatically. Even counting charged edge deletions (𝛿) plus updates with outside or removed pairs (𝜋) at most once per update still forces at least 𝑛 repaired steps (𝛿 + 𝜋 ≥ 𝑛; Theorem 4.15(4)). The fuller repair count 𝐵 rep sums those charged edge deletions together with all missing or removed pairs at both endpoints of each update, so an unchanged missing pair still counts at each endpoint because the language never derives or enforces it. The evolution history itself fixes how required facts change.16 Lemma 2.1 (A ban only helps if you can’t learn) 17 . Fix the specification, update history, and cost function, and compare only designs that keep the program working and preserve every required answer. Adding allowed designs never raises the minimum cost. When the minimum is reached by some design, removing designs leaves that minimum unchanged if and only if at least one cheapest design survives, and strictly raises it otherwise. A feature is dominated if every design using it has a surviving replacement that keeps the same behavior and answers at no higher cost; dropping a dominated feature leaves the minimum unchanged. The same rule holds on every maintenance count separately. Shrinking the allowed design menu D ′ ⊆ D can never lower the cheapest price on it. If some cheapest design survives the ban, the minimum stays the same (banning a dominated feature lands here). If none survives, the minimum strictly rises. Untouched designs keep their exact structural counts (𝑂𝑡 (𝐷), 𝐵 rep (𝐷)) because their code never changes, and Corollary 6.3 shows they keep their user cost whenever the compiler or runtime absorbs the feature’s complexity once. A ban can save money only if the team was already ignoring a cheaper option in D. Whenever their original pick survives the ban, that violates Sen’s Property 𝛼 [98]: a choice picked from a larger menu should still be picked after removing other options. Under fixed costs, any team that learns to pick the cheaper design beats the ban after a finite ramp-up. Corollary 6.2 and Section 6.5 prove the exact converse: a ban stays no worse in the long run if and only if recurring misuse or adoption cost stays at least the recurring repair price forever. Once nominal identities are fixed, multiple contract and implementation parents hit zero on every count for every finite history of declared specifications, including removals. By Corollary 4.13 and Supplement §??, every lower rung fails on single-version examples.18

The specification fixes both the table and allowed refactorings. Every lower bound here starts from a fixed finite table chosen before any language feature. By Corollary 4.20, changing that table changes the specification rather than beating the bound. Theorem 4.21 proves no algorithm can

INT1-7, BPI1, BWR37-39, BWR57, OPT21-22

OPT13, OPT17-19, OPT23-27

SCT9, MGH9-11, UMS1-5

Tristan Simas

certify all and only tree-shaped futures, and Theorem 4.15(0) proves that inserting new shared code between existing ancestors forces one-parent repair even between two tree-shaped versions. Fixing the table means naming three things: where each required fact is declared, which classes must and must not get it, and which implementations can evolve independently and must stay separate providers. Unknown or external cases stay unscored; adding them requires recomputing the table and its gap. Section 5 recovers these tables directly from pinned source code.19 The same specification decides which refactorings are legal. A legal refactoring preserves every required fact on every reachable input. Identical fields or base lists on today’s snapshot never justify merging two declarations. Merging is valid only when no required fact separates them across any supported change. When implementations agree across supported changes while identities differ, Theorem 4.8 shows you should share the implementation and keep the identities separate. By Corollary 4.20, dropping a required fact is a specification change, not a free refactoring. Catching missing connections requires checking the full wiring map (inheritance, removals, and outside routes together), because passing tests only sample reachable states while exact coverage checks all of them. Finally, as Section 6.3 shows, identity-key costs and ancestry gaps are completely separate problems.20

Without Nominal Types, You Maintain the Identity Keys Yourself

Structural typing identifies values solely by their visible fields or methods. That works only when distinct domain meanings (such as UserId versus OrderId) that can come to look identical always need the same handling across every supported change. Whenever two meanings can collide in structure while still needing different handling, the program must carry an explicit identity key. Nominal typing records that key natively on the declaration. In a structural language, programmers build it by hand, for example with TypeScript’s unique symbol brands. If the running program needs to tell values apart at runtime, the key must also survive into runtime. Runtime brands store and check a symbol-keyed property, whereas type-only (phantom) brands vanish at compile time and cannot stop runtime forgery [60, 61, 66, 67]. Fix a finite set of meanings, their supported record edits, and their required handling. Figure 5 shows how deleting one field creates a collision and fixes the minimum naming cost. Proposition 3.1 (Looks like a duck, but it honks) 21 . A test based only on structure recovers the required answer exactly when every same-looking group needs one answer. An independent nominal key can always make the record and key together sufficient and may be constant when structure is enough. A reachable extension can add a same-looking meaning on which every test based only on structure fails while distinct nominal names still distinguish the meanings.

Duck typing only looks simpler on a throwaway script that never evolves. As soon as two distinct meanings share the same fields (or collide after a field deletion), structural checks silently merge them, and teams end up bolting manual tags or brands back onto a structural language anyway. Once a supported change adds a same-looking meaning with different behavior, structural checks break and have to be replaced. A nominal naming rule already keeps them apart with no edit. Starting from no declaration, writing nominal identity up front takes one addition. Starting structural and adding nominal identity later takes two additions, and replacing structural checks with nominal ones takes three changes: two additions and one removal (Supplement §??). Trying to defer keys by budgeting for later key rewrites has an exact price too. Suppose an adversary can reveal any nonoverlapping pairs of colliding meanings among 𝑛 ≥ 2 meanings. If your repair budget lets you rekey at most 𝑟 individual meanings afterward from a fixed palette of keys, you still

SCT2, SCT32, SDN1, IPE21-28, BWR43-44, BWR54 20 INT5, BWR29-30, BWR37-38, SDN15-18 EVO23-30, EVO41, PJD1, INT3, NHF3-5, NHF11, OWM1, IMR1-5

PD1, IDD1-5,

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

need at least max{2, 𝑛 − 2𝑟 } distinct keys up front. With zero repair budget (𝑟 = 0), every meaning needs its own key.22 To count the fewest keys needed across a whole history, build the conflict graph (formally, the confusability graph) 𝐺 req . Join two meanings by an edge whenever some reachable version makes their visible records identical while still needing different handling (Supplement §??). Assigning stable keys is graph coloring: colors are key values, and any two meanings joined by an edge must get different keys. The fewest colors needed so no edge connects two nodes of the same color is the graph’s chromatic number 𝜒 (𝐺 req ). Theorem 3.2 (Collisions set the key count) 23 . A key assignment is safe at every reachable state exactly when it gives different keys to the endpoints of every edge. The fewest stable key values across the declared reachable histories is the chromatic number of 𝐺 req , even when today’s records differ.

Because a single shared default key requires no extra maintained name, a nonempty conflict graph needs 𝑛 id = 𝜒 (𝐺 req ) − 1 extra names beyond one constant key (Figure 5). When packages maintain separate key namespaces, the total is the sum of each package’s 𝜒 − 1 extra names, which can differ from 𝜒 − 1 of the pooled graph.24

(a) Before deletion

after deletion

(b) Two labels suffice

𝑎 : (00, 𝛼 )

𝑏 : (01, 𝛼 )

𝑏 : (0, 𝛼 )

𝑎 : (0, 𝛼 )

𝑐 : (10, 𝛽 )

𝑐 : (1, 𝛽 )

remove field

𝑎 : 𝜅1

𝑏 : 𝜅2

𝜒 (𝐺 req ) = 2: two labels 𝑛 id = 2 − 1 = 1: one extra label

𝑐 : 𝜅2

*Fig. 5. (a) Deletion merges 𝑎 and 𝑏’s visible records and tags, although they require 𝐴1 and 𝐴2 ; 𝑐 also requires*

𝐴2 . (b) Their edge forces two labels, one beyond a shared label. Isolated 𝑐 can share either; shown sharing 𝑏’s.

Stable identity across histories. Keys that separate every type on today’s snapshot can still collide after a future edit. Stable maintenance has to keep every distinction the specification needs across supported changes. Witsenhausen’s zero-error coding theorem gives the coloring rule on a fixed graph [120]; Theorem 3.2 extends it across histories. Finite schema policies can be checked directly, but open-ended generators cannot. Unsafe histories have finite colliding examples, yet deciding whether a generator stays collision-free forever is as hard as deciding that a program never halts (co-r.e.-complete), even with just two meanings and finite visible records [91]. That undecidability holds for every fixed key budget 𝐵 ≥ 1 (allowing at most 𝐵 meanings to share a record) and even when every generator is guaranteed to terminate. A termination proof does not make safe erasure decidable.25 Supplement §§??–?? give fixed-field constructions and known-schema bounds.26 The gap between today’s snapshot and history can be exponential. In one sharp construction with  𝑁 = 2𝑘 meanings, 𝑘 + 𝑘2 Boolean fields distinguish every meaning today, and any single supported field deletion leaves at most two meanings looking alike. Yet every pair of meanings collides under some supported deletion, forcing all 𝑁 meanings to carry distinct keys (Supplement §??).27

Measured identity collisions in Protocol Buffers, TypeScript, and Go. Declarations expose distinctions; they do not manufacture them. Reconstructing conflict graphs from sampled historical versions can only miss unseen collisions, so every key count below is the exact minimum for the sampled history and therefore a lower bound on the full history.28

MRC1-9 23 EVO17-18, EVO42-43 PST1-4 28 EVO38-39

EVO40

UND19-22, UND42-43

DEC1, UND23-30, UND40

FLD1-8,

Tristan Simas

• Temporal Protocol Buffers. Across 439 pinned snapshots and 4,020 message–field-number slots, 50 fields were deleted and 36 were left unreserved. 8 field numbers were later reused with a different name, type, multiplicity (repeated versus optional), or oneof union group, forcing 2 keys to separate the colliding meanings. Reserving a field number at deletion blocks reuse and enforces safe erasure [83, 108], though it cannot recover erased identity from structure alone (certificates: Supplement §??). • TypeScript branded types. Stripping brand markers from normalized public declarations across 150 npm packages finds 200 distinct persistent brands in 19 packages (the other 131 contain none and stay unscored). Exact package-local graph colorings force 7 extra names. Collisions that appear only across history occur in 5 packages and account for 4 of those 7 extra names (in expect-type, the historical edge leaves the chromatic number unchanged). For instance, stripping brand markers makes type-fest 4.3.3’s MultiTagContainer and TagContainer look identical. That forces two permanent keys over sampled history versus one on the latest snapshot alone. Separately, 102 of the 200 brands are compile-time-only, with no verified runtime check (protocol, certificates, and runtime rules: Supplement §?? [72]). • Go standard library (1.0–1.26). We also tried telling Go’s named types apart across packages using only each type’s directly declared method signatures (for types declaring at least one method, excluding methods promoted from embedded types [110]). Even that structural check still forces 40 extra names (41 keys) for value types and 75 extra names (76 keys) for pointer types, matching the worst sampled releases (Supplement §??). Across every supported change, nominal identity needs zero extra hand-maintained keys (never more than structural identity), and any look-alike pair needing different handling makes structural identity strictly worse.29 Contract membership: nominal admission versus structural matching. Identity keys distinguish individual meanings. Contract membership asks which classes are admitted to an interface or contract. An ordinary abstract base class (ABC) has no custom structural check (__subclasshook__), unlike parts of Python’s collections.abc. Inheriting from an ABC lets your own subclasses opt in, and ABC.register admits unowned classes together with their descendants, though neither supplies method implementations [86].

Proposition 3.3 (If it quacks, it’s in) 30 . Assume every required member matches the contract’s shape. Structural membership admits all and only the required members across every supported change if and only if every reachable match is required. Nominal inheritance or registration admits the exact required set when its declared members are exactly the required ones and membership passes down to descendants. One unwanted reachable match breaks structural membership, while nominal admission still follows its declared edges.

Registering a class with an ABC adds a nominal contract edge outside the class body, and descendants inherit that membership automatically. By contrast, a flat registry that does not propagate membership to descendants acts as an outside layer (Theorem 4.4). Under structural typing, a supported change can add an unrelated class with the same method shape, and structural checking admits it automatically. Only an explicit nominal rule excludes accidental matches. Merely owning the code does not, and inheriting from a Python Protocol does not stop unrelated matching classes from being admitted. Runtime structural checking is weaker still.31 Identity keys keep meanings apart, while inheritance supplies shared code. Section 4 proves the exact floor on missing implementation pairs.

HVD3, HVD4, HVD7 30 SCM1-4 31 Without @runtime_checkable, isinstance raises an error on a Protocol; with it, Python checks only attribute presence, so incompatible method signatures still match [56, 88].

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance
