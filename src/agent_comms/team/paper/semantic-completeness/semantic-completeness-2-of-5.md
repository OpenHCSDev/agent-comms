# Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Paper1 (TOSEM submission), converted to text: part 2 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Proposition 4.2 (One parent works only for trees) 35 . Give each independently maintained implementation one provider. Multi-parent ancestry derives every required pair for every family of required sets without outside routes. One-parent ancestry derives every required pair exactly when the required sets are tree-shaped. The result concerns reachability only; it assumes neither mutable state nor a rule for selecting among competing implementations. Python base orders must be C3-consistent, placing subclass bases before their ancestors. Proof. Use nodes 𝐹 ⊎ 𝐶 with 𝑐 → 𝑓 for 𝑐 ∈ 𝐴 𝑓 . For dual-role declarations, keep identity and contracts; put implementation on a separate helper. One-parent paths nest sets; conversely, inclusion builds the laminar tree, chaining ties and keeping empty sets off-path [33, 36, 86]. □

Supply counts which classes inherit each implementation, including state-bearing ones. Object sharing, initialization order, and lookup winners are separate requirements (Section 4.1), and memory layout, mutation, and copying carry their own runtime costs. Copy-paste replicas still count as outside supply (Theorem 4.7), and state-access lookups still fix their candidates and winners (Theorem 4.17). Fix a required table 𝑅 req and an inherited supply relation 𝐻 . The set of missing and unwanted pairs, D (𝐻, 𝑅 req ) = (𝑅 req \ 𝐻 ) ⊎ (𝐻 \ 𝑅 req ), collects every pair needing repair: required pairs that inheritance missed, plus unwanted pairs that inheritance supplied by mistake. Ancestry is sound when it supplies only required pairs (𝐻 ⊆ 𝑅 req ). Missing and unwanted supply. Supply is exact exactly when 𝐻 = 𝑅 req , equivalently D (𝐻, 𝑅 req ) = ∅. On finite relations, |D (𝐻, 𝑅 req )| = |𝑅 req \ 𝐻 | + |𝐻 \ 𝑅 req |. Additions alone restore exact supply exactly when 𝐻 ⊆ 𝑅 req : supply every missing pair. Unwanted pairs require removal or changed requirements.36 The ancestry gap is the fewest required pairs that a sound one-parent hierarchy must leave outside inheritance. Equivalently, keep as many required pairs as possible while keeping their class

NHF35-41 BWR57

BWR31-32

NHF7, NHF20, NHF44-45, NHF50-51

SCT46-51, BWR29, BWR37-39, BWR52,

Tristan Simas

groups tree-shaped, and count the rest:

𝑑 ↓ (A) =

∑︁

min nat

𝐴 𝑓 ⊆𝐴 𝑓

|𝐴 𝑓 \ 𝐴nat 𝑓 |.

𝑓 ∈𝐹

{𝐴nat :𝑓 ∈𝐹 } tree-shaped 𝑓

Every deleted 1 in the table is an implementation a class still needs but no longer inherits, so code or tooling must write it by hand. A crossing is a geometric shape in the required groups; the gap counts the exact pairs sound one-parent ancestry cannot derive. The formula above optimizes requirement tables. Theorem 4.6 proves that every program design within its scope (including helper classes, delegation, and generators) reduces to this exact table minimum.37

Counting the five-rung hierarchy. Putting all three counts together (extra identity names, contract memberships left outside inheritance, and implementation pairs left outside inheritance), each rung of Figure 1 leaves this exact floor: Extra identity names 𝑛 id

Native capacity Structural only One contract parent Multiple contracts One implementation parent Multiple implementation parents

Outside memberships |𝑀 req | 𝑑 ↓ (𝑀 req )

Outside code pairs |𝑅 req | |𝑅 req | |𝑅 req | 𝑑 ↓ (𝑅 req )

Computing the minimum Graph coloring (§3) Deletion search (§4.2) Count required pairs Deletion search (§4.2) Direct edges (Prop. 4.2)

Here 𝑛 id = max{𝜒 (𝐺 req ) − 1, 0} counts extra identity keys, and 𝑀 req lists required interface memberships. Deciding whether one parent can leave at most ℓ pairs outside inheritance is NP-complete, and a four-way branching search finds the exact minimum (§4.2). The final column tracks the cost of finding an optimal design, separate from runtime execution. On the structural rung, forcing all |𝑀 req | memberships outside needs a reachable unwanted match per contract (Proposition 3.3). Real languages combine features off this single chain (Table 8), and Lemma 2.1 orders them count by count. Contract and implementation hierarchies can differ. Theorem 4.4 prices forcing them into one tree, and Theorem 4.14 prices updates across time. With the gap defined, any sound one-parent hierarchy’s outside work splits cleanly into two parts: slop you can refactor away (𝑒𝐻 ), and slop the single-parent limit forces (𝑑 ↓ ).

Theorem 4.3 (Slop you can refactor, slop you can’t) 38 . For every finite required provider–class relation, retaining distinct providers even when their required sets are equal: (1) adding missing pairs restores exact supply exactly when ancestry is sound. Every such repair maintains a distinct answer for each required pair that ancestry misses; (2) inheriting only contracts supplies no implementation pair, so its outside cost is |𝑅 req |; (3) for every sound one-parent hierarchy 𝐻 , |D (𝐻, 𝑅 req )| = 𝑑 ↓ + 𝑒𝐻 , where 𝑒𝐻 ≥ 0 counts this hierarchy’s excess outside supply and vanishes exactly at the optimum. Refactoring removes 𝑒𝐻 ; sound one-parent supply always costs at least 𝑑 ↓ . (4) multi-parent ancestry with distinct providers supplies exactly every finite required relation and has outside cost zero.39

On our 20 measured Python projects, keeping each class’s declared first parent leaves 8,792 pairs outside inheritance. Of those, 739 are the irreducible gap 𝑑 ↓ , and the other 91.6% are removable excess 𝑒𝐻 that a better one-parent hierarchy removes (Section 5).

NHF6-9, NHF13-14, NHF20-21

SCT1-4, SCT20-26, SCT30-32, SCT52-55

BWR42, SCT23, SCT30-34

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

The exact same law governs interface hierarchies when a language limits interfaces to one parent. It also penalizes forcing contracts and implementations to share one tree when their class sets differ.

Theorem 4.4 (Interfaces pay the same tax) 40 . Let 𝑀 req ⊆ 𝑇 × 𝐶 declare nominal contract memberships. One-parent graphs derive every membership exactly when member sets are tree-shaped. Over all sound one-parent graphs and membership-preserving outside layers, the exact outside minimum is 𝑑 ↓ (𝑀 req ); multiple parents leave zero. Because additions cannot cancel unwanted inherited membership, exact supply requires sound ancestry. Independent contract and implementation graphs have joint minimum 𝑑 ↓ (𝑀 req ) + 𝑑 ↓ (𝑅 req ), counting disjoint answer types. If one parent graph carries both relations, its exact minimum is 𝑑 ↓ (𝑀 req ⊎𝑅 req ) ≥ 𝑑 ↓ (𝑀 req )+𝑑 ↓ (𝑅 req ). For a strict witness, let 𝑀 req have the single row {𝑊 , FR} and 𝑅 req the single row {FR, 𝐵}: separate gaps zero, shared gap one. A declaration serving contract class set 𝐴 and implementation class set 𝐵 leaves at least |𝐴 △ 𝐵| outside; keeping 𝐴 ∩ 𝐵 is optimal. An implementation-only declaration separates the graphs, as AnyIO’s private file base does.

Contract and implementation incompleteness obey the exact same one-parent law. Forcing one hierarchy to carry both interfaces and code adds at least one outside fact for every class where the two disagree. External registries or generated tables still have to encode every omitted membership. Four concrete examples separate the steps of Figure 1: Figure 5’s identity collision, AnyIO’s crossing declared as interface memberships, any nonempty implementation table 𝑅 req , and Figure 2’s implementation crossing.41 Even a tree-shaped table with zero static gap can force parent-edge deletion, forwarding, or removal as soon as requirements change (Theorem 4.14), and Corollary 6.2 prices that recurring bill.42

4.1

Inheritance supplies candidates; MRO orders them

In Python, C3 method resolution order (MRO) puts a class’s ancestors in a line. Attribute lookup picks the first matching definition, and cooperative super() walks that same order [10]. No resolver can pick code that was never supplied in the first place. Coherent method resolution follows one strict precedence order (Supplement §8). Multiple parents supply every required candidate automatically so only genuine same-name conflicts need ordering. A one-parent refactoring has to keep every lookup choice while also writing the missing implementations by hand. Critics of multiple inheritance usually raise three objections: which method wins on a name clash, whether two paths share one base-class state, and which initializer runs first. All three belong to the program’s specification, not to multiple inheritance. Every design that honors them pays the exact same count of lookup, sharing, and initialization choices, whether it uses multiple parents, one parent, or pure composition (Theorem 4.17; Supplement Theorem 8.1). With those state requirements fixed, multiple parents still allow every one-parent and composition design (Supplement Corollary 8.5). A shared ancestor creates a diamond, while a conflict requires competing definitions of the same name; C++ virtual bases and Python’s single instance dictionary decide state sharing. Hitting zero outside supply while meeting state-coordination rules requires a compatibility proof. In Python’s coupled lookup/initialization model, a two-class example costs exactly one outside answer (Supplement §8.1), while object layout carries its own runtime cost.43 Applying mixins sequentially builds a chain and fixes lookup order [13, 30], but applying the same mixin in separate branches creates code replicas that still count as outside supply (Theorem 4.7).

CAP2-7, CPL1-4

PD1, CAP2, NHF52, OWM2, SCT31-32

NHF8-14, BWR9

SCI1-3, NHF10, NHF16, NHF19

Tristan Simas

4.2

The file reader needs both file-lifecycle and iteration code; the writer needs only file code, and the buffered reader only iteration. With one parent per class, at least one of these four required pairs needs forwarding or other code. The best design leaves exactly one outside inheritance. The following formula counts the minimum for any two implementations.

Crossings force pairs outside ancestry

Theorem 4.5 (The gap of two mixins is their smallest region) 44 . For two required sets 𝐴, 𝐵, let 𝑁 10 = |𝐴 \ 𝐵|, 𝑁 01 = |𝐵 \ 𝐴|, and 𝑁 11 = |𝐴 ∩ 𝐵|. Then 𝑑 ↓ (𝐴, 𝐵) = min{𝑁 10, 𝑁 01, 𝑁 11 }. The three terms count the pairs dropped to fit one tree: drop 𝐴’s implementation from 𝐴-only classes, drop 𝐵’s from 𝐵-only classes, or drop one implementation from classes needing both. The retained sets then satisfy 𝐴 ⊆ 𝐵, 𝐵 ⊆ 𝐴, or disjointness. For the deterministic ℎ × ℎ row–column domain, give each of the 𝑛 = ℎ 2 classes its row implementation and its column implementation. No implementation inheritance √ leaves all 2𝑛 pairs outside, one implementation parent leaves 𝑑 ↓ = ℎ(ℎ − 1) = 𝑛 − 𝑛, and multiple implementation parents leave zero. You’re probably going to need it. For independent classes, cell probabilities 𝑞 00, 𝑞 10, 𝑞 01, 𝑞 11 mean neither, only 𝐴, only 𝐵, or both. With 𝑞 min = min{𝑞 10, 𝑞 01, 𝑞 11 } > 0, zero-gap probability lies between (1 − 𝑞 min )𝑛 and 3(1 − 𝑞 min )𝑛 (exact inclusion–exclusion proof: Supplement §4.9). 45 Zero gap means that at least one of the three regions is empty. The least likely region is empty with probability (1 − 𝑞 min )𝑛 , which gives the lower bound; a union bound over the three regions gives the upper. Figure 6 plots this exact law. With balanced regions, the crossing probability reaches 0.99 at 𝑛 = 20. Making the shared region 20 times rarer moves that point to 367, and a source with Pr[𝑑 ↓ > 0] = 0.05 at 𝑛 = 256 still reaches 0.99 by 𝑛 = 22,984 (off-axis). Guaranteed avoidance must exclude a crossing region, restricting requirements to tree shape. If every combination of needs has some chance of occurring, a crossing arrives with probability approaching one as classes are added; a low rate delays it and does not prevent it. Required pairs left outside expected gap

0.1

consumer classes 𝑛

balanced

shared ×0.05

crossing probability

Probability one parent misses a pair

0.75 0.5 0.25

Pr256 = 0.05

consumer classes 𝑛

multiple parents (left only)

*Fig. 6. Expected gap (left) and crossing probability (right) for three distributions with independent class*

draws. Cells (neither, left, right, both) use 𝑞 00 = .25, 𝑞 10 = .5 − 𝑞 11 , 𝑞 01 = .25, and 𝑞 11 = .25, .0125, .0002003444; the last gives Pr[𝑑 ↓ > 0] = .05 at 𝑛 = 256. Left scale: log(1 + gap/.01), retaining zero. Multiple parents: zero outside. Specified synthetic distributions determine these curves.

Tree shape decides whether one parent derives every required pair in a finite table. Yet finding the closest tree-shaped subtable is computationally hard: deciding whether deleting at most ℓ pairs removes every crossing is NP-complete (Chen et al.’s deletion-flip problem on complete 0/1 tables [15, Theorem 2.2 and Corollary 3.1]). Every crossing gives a four-way branch that deletes one of its four witness pairs [15, Theorem 5.1]. Lean checks this branching step and our audit replays it (runtimes and deletion-only vs. minimum-flip details: Supplement §9.9). That NP-hard search exists only because you are trying to find the best one-parent hierarchy. Multiple parents need zero search: just add one direct parent edge per required pair.46

AVG1-7

AGP1-7

DEC2-4, NHF31

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

4.3

The ancestry gap 𝑑 ↓ was defined on a requirement table. A real program has far more freedom than a table: it can add helper classes, reparent existing classes, delegate through fields, copy-paste code, or run a code generator. This subsection tests each escape route in turn and proves none of them beats the table minimum. Earlier Java hierarchy tools separate classes from interfaces [9, 59, 86, 89], formal concept analysis (FCA) and phylogeny tell when a table fits a tree [33, 36], Chen et al. minimize deletions on a fixed 0/1 table [15], and Felleisen studies local, structure-preserving language translations [29]. Theorem 4.6 lifts that table minimum into a universal program-level floor over any helpers, delegation, and generated forwarding. It counts the exact pairs any translation must simulate and the repairs forced as requirements change (Python assignment expressions show the same boundary in Supplement §4.7).47 The bound applies to every feature that puts each class’s inherited providers on one chain in the global ancestor order ⪯, including single inheritance and single-chain mixins or traits [24, 81, 83]. Notice that Python’s C3 linearization orders Figure 2’s _BaseFileStream and ByteReceiveStream for lookup without making one an ancestor of the other; they stay separate in ⪯. Unlike constraintbased refactoring tools that repair a selected set of type constraints [99], our minimum ranges over every sound design obeying the one-chain rule. For any design 𝑅 with sound ancestry (inheriting only required code), write 𝐴nat = {𝑐 : 𝑜 𝑓 ⪯𝑅 𝑐} 𝑓 ,𝑅 for the classes that inherit provider 𝑜 𝑓 natively, and 𝐺 𝑓 = 𝐴 𝑓 \ 𝐴nat for the required classes that 𝑓 ,𝑅 ancestry misses. Theorem 4.6 proves two things for every such design 𝑅. First, 𝑅’s forwarding map 𝜑𝑅 must cover every pair ancestry misses. Second, the fewest forwarded pairs over all sound one-chain designs equals the table minimum 𝑑 ↓ (A). Reparenting, helper classes, and generated forwarding can match that floor and never beat it.

The table minimum holds over every program design

Theorem 4.6 (Helpers don’t help) 48 . Fix any finite required map. Consider every design preserving exact supply that keeps implementation providers distinct and inherits only required implementations, with any two providers inherited by one class comparable in the derivation order. Allow arbitrary reparenting, helper nodes, delegation graphs, and forwarding maps. Providers stay distinct even when their required sets agree; the helper set need not be finite. Then {(𝑓 , 𝑐) : 𝑐 ∈ 𝐺 𝑓 } ⊆ dom 𝜑𝑅 ,

min | dom 𝜑𝑅 | = 𝑑 ↓ (A). 𝑅

This attained minimum is zero exactly when the required sets are tree-shaped, positive at every crossing, and strictly below contract-only cost when 𝑅 req ≠ ∅. Proof. Comparable providers have nested sets; incomparable ones share no class by the onechain hypothesis. Even infinite helpers induce a finite tree-shaped subtable; missing pairs need forwarding. Inclusion represents minimizing sets, empty sets stay off-path, and forwarding attains the bound (Supplement §2.2). Behavioral preservation is separate (Theorem 6.1), checked under AnyIO’s local edit contract (Supplement §9.6). □

Two completely independent formalizations of outside work, counting completion steps in a derivation proof system and counting explicit forwarding entries, produce the exact same minimum on every finite relation.49 In short, helper classes invented only to squeeze a crossing into one ancestor chain are pure slop: even if unlimited helpers are completely free, the best sound oneparent design still leaves 𝑑 ↓ > 0 pairs outside inheritance at every crossing, against zero with multiple parents.

NHF52

SCT24, SCT27-34

SCT14, SCT25

Tristan Simas

Escape route 1: copy-pasting the implementation. What if a programmer skips forwarding and pastes the provider’s code directly into the class that cannot inherit it? Copying does not turn an outside pair into native inheritance.

Theorem 4.7 (Copy-paste is still slop) 50 . Same-identity declarations agreeing in meaning and required classes are replicas. Choose one as original: every choice has the same required sets and gap; copies supply pairs outside its ancestry. Let 𝐻 ⊆ 𝑅 req be sound one-parent ancestry and 𝐸 ⊆ 𝑅 req its replica-, registry-, forwarding-, or generator-supplied pairs. Completeness implies 𝐸 \ 𝐻 = 𝑅 req \ 𝐻,

|𝐸 \ 𝐻 | ≥ 𝑑 ↓ .

This bound includes replica-only supply. Treating copies as independently changing implementations alters 𝑅 req (Corollary 4.19), and independently edited copies can diverge.

Pasting a provider’s body into a class that lacks it is still an outside pair, no different from a forwarding wrapper. It creates a second place to edit, risks drift, and reduces the count by zero.

Escape route 2: merging classes or providers that look identical today. What if you merge two classes or two providers because they happen to have the exact same code or bases right now? The next theorem proves when merging is legal and when it breaks the specification.

Theorem 4.8 (Merge, share, or separate) 51 . For classes 𝐴, 𝐵, let 𝑚𝐴 , 𝑚𝐵 be their full state-to-answer tables over the declared reachable states and 𝑖𝐴 , 𝑖 𝐵 their implementation answers. An answer-preserving representation minimizing distinctions in full meanings and implementations merges them exactly when 𝑚𝐴 = 𝑚𝐵 ; if only 𝑖𝐴 = 𝑖 𝐵 , it shares their implementation but keeps their identities distinct; if 𝑖𝐴 ≠ 𝑖 𝐵 , it keeps their implementations separate. No equal structural profile, even the full inheritance graph, can decode distinct answer histories. In the finite supply case, let 𝑖𝐴 , 𝑖 𝐵 be the sets of required implementations. If both classes must use one set 𝑋 , the minimum number of answer changes is  min |𝑖𝐴 △ 𝑋 | + |𝑖 𝐵 △ 𝑋 | = |𝑖𝐴 △ 𝑖 𝐵 |. 𝑋

It vanishes exactly when the answers agree; otherwise an answer-preserving replacement of shared code changes at least one class assignment.

Identical code today can need different changes tomorrow. Sharing an implementation is legal only when the classes agree across every supported change, and sharing code never requires collapsing distinct class identities. Whenever two classes differ in their required implementations, forcing them onto one shared set 𝑋 breaks at least one required answer for every implementation they disagree on. Figure 7 shows the right way to factor a genuinely shared combination (full proofs and migration-payback conditions: Supplement §2.1). Escape route 3: generating the forwarding boilerplate with tooling. What if a macro, IDE refactoring, or code generator writes every missing forwarding method automatically? Even a generator cannot invent the missing facts from the hierarchy alone; something must still specify which pairs it has to emit.

Proposition 4.9 (Somebody has to tell the generator) 52 . Fix ancestry 𝐻 and a generator. Producing 𝑀 ≥ 1 different outside sets requires at least ⌈log2 𝑀⌉ fixed-width input bits. All subsets of 𝑑 outside pairs require 𝑑 bits regardless of source length; correlation may lower the bound. A complete tool supplies the missing pairs of Theorem 4.7; a complete checker must identify them (Supplement §4.2).

SCT56-59, BWR58-62, SDN17-21

SEF1-25

SCT3-7, SCT20-26, BWR45-49, RBF3, RLC7-10

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Suppose each human action carries at most 𝑤 bits of specification. Telling apart 𝑀 possible outside sets takes at least ⌈⌈log2 𝑀⌉/𝑤⌉ setup and update actions combined, and specifying 𝑑 independently varying outside pairs takes at least ⌈𝑑/𝑤⌉ actions under any encoding, versus zero when shared declarations already determine them. Shifting work into setup does not lower the total, and installing a missing tool is itself a charged action (Supplement §4.2). Having a computable member-lookup function does not automatically give a computable complete-list generator either. A computable generator exists if and only if each input’s provider set is computably bounded, and a total lookup with at most one provider per input can still have no computable list generator.53

Why green tests hide the problem. Because workarounds preserve outputs, an ordinary test suite cannot tell whether a codebase is paying an irreducible gap. Corollary 4.10 (Green tests can’t see the gap) 54 . For finite 𝑅 req , tree shape permits exact ancestryonly one-parent supply with 𝑑 ↓ = 0. Otherwise every one-parent design preserving required supply with sound ancestry supplies at least 𝑑 ↓ > 0 pairs outside. Both branches admit programs supplying every required pair with empty ancestry and identical successful outputs; no rule using only these observations distinguishes zero from positive gap. Conversely, a design supplying exactly the required relation, with ancestry 𝐻 , removal set 𝑈 , and outside routes 𝜑 has 𝑅 req = (𝐻 \ 𝑈 ) ∪ dom 𝜑. The full supply map reveals requirement shape and determines 𝑑 ↓ (𝑅 req ); views omitting part of it can hide that shape. Within Theorem 4.6’s scope, 𝑈 = ∅ and | dom 𝜑 \ 𝐻 | ≥ 𝑑 ↓ (𝑅 req ). Two programs with zero inheritance can pass the exact same test suite, one whose requirements fit a tree and one whose requirements cross. Only reading the full supply map (inheritance, removals, and outside routes together) tells them apart.

4.4

Escape route 4: over-inheriting and deleting unwanted methods. So far we required sound ancestry: a class may inherit only code it actually needs. What if a one-parent hierarchy instead inherits extra unwanted methods and blocks or overrides them out? Blocking an inherited method cannot legally cancel a superclass contract promise (Section 6.1), and quietly leaving an unwanted method in place changes the specification (Section 5). Here we allow removing unwanted implementation supply and charge 𝜆 ∈ N per removed pair.55

Even relaxed supply keeps crossings costly

CWF1-2, CWF6-9, FDC1, FDC7

BWR42, SCT24, SCT34, SCT59, OLC1-5, OLC9

BWR33-36, BLK1-8

class MixA: attr1 = 1 class MixB: attr2 = 2 class MixC: attr3 = 3 repeated parent combination declared shared combination before class A(MixA, MixB): kind = "A" before class Shared(MixA, MixB): pass class B(MixA, MixB): kind = "B" class A(Shared): kind = "A" class B(Shared): kind = "B" after class A(MixA, MixB , MixC ): kind = "A" after class Shared(MixA, MixB , MixC ): pass class B(MixA, MixB , MixC ): kind = "B" class A(Shared): kind = "A" two changed headers class B(Shared): kind = "B" one changed header

*Fig. 7. When classes must keep the same parent combination, declare it once. Adding 𝑚 later common parents*

across 𝑛 classes then takes 𝑚 header edits instead of 𝑚𝑛. Identical base lists today do not establish that shared requirement.

Tristan Simas

Let 𝐵 𝑓 be the set of classes that inherit implementation 𝑓 before any removal. Forwarding covers the missing pairs 𝐴 𝑓 \ 𝐵 𝑓 at unit cost, and removing the unwanted pairs 𝐵 𝑓 \ 𝐴 𝑓 costs 𝜆 each:  ∑︁  𝑑𝜆 (A) = min |𝐴 𝑓 \ 𝐵 𝑓 | + 𝜆|𝐵 𝑓 \ 𝐴 𝑓 | .

𝑓 ∈𝐹

{𝐵 𝑓 :𝑓 ∈𝐹 } tree-shaped

At 𝜆 = 1, 𝑑 1 is Chen et al.’s minimum-flip distance to a tree-shaped family [15]; at 𝜆 = 0, removal is completely free (and a single rule can remove several pairs).

Theorem 4.11 (Inherit-then-delete is free only if deleting is) 56 . The relaxed finite one-parent supply minimum is 𝑑𝜆 (A) when forwarded required pairs cost one and removed unwanted pairs cost 𝜆. An optimum forwards 𝐴 𝑓 \ 𝐵 𝑓 and removes 𝐵 𝑓 \ 𝐴 𝑓 . Free removal gives 𝑑 0 (A) = 0, and 𝑑𝜆 (A) ≤ 𝑑 ↓ (A) holds for every 𝜆, with equality whenever 𝜆 ≥ 𝑑 ↓ (A). If 𝜆 > 0 and A is not tree-shaped, 𝑑𝜆 (A) > 0 (proof: Supplement §4). Proof sketch. A sound optimum is feasible and removes nothing, so 𝑑𝜆 ≤ 𝑑 ↓ . If 𝜆 ≥ 𝑑 ↓ , any family with an unwanted pair already costs at least 𝑑 ↓ , and every sound family costs at least 𝑑 ↓ by definition. With 𝜆 = 0, let every implementation reach every class: the family is tree-shaped and free. If A is not tree-shaped, taking every 𝐵 𝑓 = 𝐴 𝑓 is infeasible, so some pair differs and costs at least min{1, 𝜆} > 0. □

Inheriting too much and deleting the excess removes the gap only when deletion costs zero. As soon as deleting an unwanted method costs anything positive, every crossing stays costly. Once each deletion costs at least 𝑑 ↓ , over-inheriting gains nothing over sound one-parent ancestry. Putting exact supply and soundness together gives a strict ordering with no trade-off on violations or outside supply. Multiple parents derive every finite required table with distinct providers directly. Any registry, generator, or forwarding layer still has to specify every pair it supplies outside the original provider’s ancestry. Corollary 4.12 (Multiple parents win outright) 57 . On any finite crossing with distinct providers, multi-parent ancestry is at (0, 0); every exact-supply one-parent design with sound ancestry is at (0, 𝑚), 𝑚 ≥ 𝑑 ↓ > 0. The coordinates are (violations, outside required answers). Multiple parents win outright on these counts: equal violations and zero outside pairs against a positive count. Fixed precedence conflicts do not change this order. Among the declared supply rungs, with nominal identities fixed, a language feature hits the maintenance minimum on every count on every finite declared history exactly when it has multiple contract and implementation parents. The complete construction has zero outside supply and 𝐵 rep = 0; lower rungs fail snapshot witnesses (Supplement §4.5).

Among designs that keep the program working, multiple parents leave zero pairs outside inheritance against at least 𝑑 ↓ > 0 in every sound one-parent design. Price that outside work by the pair, by the batch, or with any bulk discounts. Multiple parents stay strictly cheaper on every crossing if and only if doing any outside work costs more than doing none (Supplement Theorem 4.2). On any finite table, one positive floor separates multiple parents from every sound one-parent design at once, for additive and non-additive pricing alike.58 Why hand-wired routes create an exponential failure surface. Even when a snapshot has gap zero, future updates can still force deleting an old parent edge, forwarding, or removal (Theorem 4.14).59 Every pair wired outside inheritance also adds a configuration choice that ancestry no longer enforces automatically. Omitting either forwarding route in Figure 3 gives four configurations, only one of which is complete (while the monolith loses MixA and MixB’s separate identities). Two

BLK1-10

BWR9-11, NHF13-14, MGH9-11, UMS1-6

PIS1-6, OPT1, BWR25-27, ACF1-4

NHF59-62

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

designs preserve the same required supply if and only if, at every reachable state 𝑡, every reachable req configuration supplies every required implementation and no forbidden one (𝑅𝐷 = 𝑅𝑡 ). Having one working setup does not prove that. Theorem 4.13 (2𝑏 − 1 ways to be wrong, one way to be right) 61 . Partition the 𝑑 required answers supplied separately into 𝑏 nonempty groups, each enabled by one control. A configuration is complete exactly when all 𝑏 controls are enabled; a design preserves required supply exactly when every reachable configuration is complete. Independent controls admit 2𝑏 subsets, with 2𝑏 − 1 incomplete. The grouping rule determines all 𝑑 answers. Distinguishing the complete map from every single-pair omission exercises every outside pair: |𝑅 req | without implementation inheritance, 𝑑 ↓ in an optimal sound one-parent design, and zero with multiple parents. Every crossing has a positive one-parent outside count.

In SQLAlchemy’s largest component, the 59 independent forwarding bundles give 259 reachable configurations, only one of which is complete (Section 5). Preserving supply comes first for correct maintenance: hand-written code, a checker, or a generator must still determine all 𝑑 missing pairs, and 𝑏 independent groups take at least 𝑏 fixed-width input bits (Supplement §4.2).62 Fresh configurations need fresh checks. Suppose 𝑚 routes outside inheritance can each be omitted independently. Any checker that accepts the complete configuration and catches every single omission must inspect every route: at least ⌈𝑚/𝑏⌉ probes of capacity 𝑏 per deployment, multiplied by 𝑁 across 𝑁 deployments. For 21 archived entry identities, capacities 1, 4, 64 give respectively 21, 6, 1 probes on each accepted deployment, attaining the bound; 8 fresh deployments take 168, 48, 8 probes. Every single omission is rejected for each capacity. 63 Native inheritance, or a generator proved complete, needs zero such probes (Supplement §4.4).

4.5

Adding functionality can make a class need code from a provider it did not inherit. Even when requirements grow and stay tree-shaped, inserting that provider strictly between existing ancestors forces extra changes under one parent. The history below repeats this at every update while the gap stays zero. Classes 𝑎, 𝑏, 𝑐 all need top; only 𝑎 needs left and only 𝑏 needs right. Adding right to 𝑎’s requirements puts right strictly between left and top: part (0) uses 𝑥 = left, 𝑔 = right, 𝑞 = top. One parent redirects left’s parent edge from top to right; multiple parents keep it and add right (Figure 8).

Strict insertion forces repair at tree-shaped updates

state 𝑘

one parent at 𝑘 + 1

multiple parents at 𝑘 + 1

top

top

top

remove right left

right

right

left left

add

*Fig. 8. Same tree-shaped update. Every ancestry-only tree changes at*

least two direct-parent edges; multiple parents retain both and add one.

We charge an edge deletion only when it breaks an old inheritance path for a pair that remains required after the update, and we count every missing or removed pair at both ends of the update. Because one-parent inheritance paths are unique, every charged deletion destroys the existing derivation of a still-required pair even if another path later re-derives it; by contrast, addition-only multi-parent updates retain every existing path (Supplement §4.5). Summing charged edge deletions once plus missing or removed pairs at both endpoints of each update gives 𝐵 rep (𝑛) (an unchanged missing pair counts at both endpoints because its outside supply remains an active maintenance and verification obligation across the update).

BWR40-41 61 BWR19-21, BWR24, BWR29-30, BWR37-38, BWR45-49, SCT23, SCT30-34 BWR57 63 CAA1-7

BWR37-39, BWR45-49,

Tristan Simas req

req

Theorem 4.14 (Zero gap today, repair tomorrow) 64 . (0) Strict insertion. Let 𝑅𝑡 ⊆ 𝑅𝑡 +1 be both tree-shaped, with fixed providers 𝑥, 𝑔, 𝑞 satisfying 𝐴𝑡𝑥 , 𝐴𝑡𝑥+1 ≠ ∅, 𝐴𝑡𝑥 ⊊ 𝐴𝑞𝑡 , 𝐴𝑡𝑥 ⊈ 𝐴𝑔𝑡 , and 𝐴𝑡𝑥+1 ⊊ 𝐴𝑔𝑡 +1 ⊊ 𝐴𝑞𝑡 +1 . Every one-parent update preserving required supply on a fixed set of nodes deletes an old parent edge carrying a still-required pair or needs forwarding or removal before or after the update, even with helpers.

Proof of (0). Absent endpoint forwarding or removal, 𝑞 is initially above 𝑥 and 𝑔 must end between them. The initial 𝐴𝑡𝑥 ⊈ 𝐴𝑔𝑡 excludes 𝑔 from that path. Inserting it deletes an old edge carrying a still-required pair to 𝑞, even with helpers. □ Theorem 4.14 (Repeated history). For every 𝑛, fix providers 𝑓0, . . . , 𝑓𝑛 , top, and classes 𝑐 0, . . . , 𝑐𝑛+1 . At state 𝑘, top is needed by all classes; 𝑓𝑖 ’s required set is {𝑐 0, . . . , 𝑐𝑖 } for 𝑖 ≤ 𝑘 and {𝑐𝑖 } otherwise. Every one-parent policy preserving required supply on a fixed finite node set, allowing forwarding, removal, and arbitrary preallocated helpers (later helpers start isolated), has: (1) Static fit. Every snapshot is tree-shaped and has ancestry gap zero; (2) Additive multi-parent update. A direct exact-supply multi-parent graph retains every old edge and adds one per step, without helpers, forecast, forwarding, or removal. Python lists 𝑓𝑖 before top in 𝑓𝑖 −1 ’s bases; the reverse fails C3; (3) Repair at every one-parent update. Every step deletes an old parent edge or needs forwarding or removal at an endpoint; (4) Excess over the semantic floor. Every update needs an operation (Proposition 4.16); multiple parents use one addition. Let 𝛿 count charged deletions and 𝜋 count updates with missing or removed pairs at either endpoint, once per update. Every one-parent policy has 𝛿 + 𝜋 ≥ 𝑛, hence 𝐵 rep (𝑛) ≥ 𝑛, even when standing outside pairs remain untouched. The direct graph has 𝛿 = 𝜋 = 𝐵 rep (𝑛) = 0; (5) Quadratic repair when the parent map returns. If final and initial parent maps agree, final missing plus initially removed unwanted pairs number at least 𝑛(𝑛 + 1)/2, regardless of intermediate maps.

Proof of (1)–(5). Initially 𝑐𝑖 → 𝑓𝑖 → top (𝑖 ≤ 𝑛), 𝑐𝑛+1 → top; add 𝑓𝑖 −1 → 𝑓𝑖 at update 𝑖. Increasing indices prove (1)–(2). Apply (0) to (𝑓𝑖 −1, 𝑓𝑖 , top) and sum for (3)–(4); the top-only class makes insertion strict. Returning parent maps force initial removal or final forwarding for all Π = {(𝑓𝑖 , 𝑐 𝑗 ) : 0 ≤ 𝑗 < 𝑖 ≤ 𝑛}, |Π| = 𝑛(𝑛 + 1)/2, proving (5) (paths: Supplement §4.3). □ Having gap zero at every version does not make evolution repair-free. Any ancestry-only oneparent policy makes at least 𝑛 charged deletions and 2𝑛 parent-edge edits across 𝑛 updates. Multiple parents simply add one edge using the current graph and 𝑓𝑖 (and part (3) holds for every prefix and every supply-preserving one-parent policy). What if a team avoids reparenting altogether by freezing the initial one-parent hierarchy and writing every new requirement as a workaround? The next corollary shows that freezing turns linear growth into quadratic outside debt. req

Corollary 4.15 (A frozen hierarchy falls behind) 65 . Let a finite hierarchy supply exactly 𝑅0 and req stay unchanged when requirements become 𝑅𝑇 . Its missing and unwanted pairs correspond one-to-one req req with 𝑅𝑇 △ 𝑅0 . In this update sequence, if the initial one-parent hierarchy has no outside pair and the final parent map equals the initial map, the final outside count is exactly 𝑛(𝑛 + 1)/2. req req For fixed one-parent ancestry 𝐻 ⊆ 𝑅0 ⊆ 𝑅𝑇 , every added pair increases outside supply by one. Excess 𝑒𝐻 cannot decrease and rises strictly when the gap grows by fewer pairs than the requirement (algebra: Supplement §4.3).

SIN1-5, IPE1-28, IPE33-38, SIP1-7, NRH1-6, NRH8-9, OPT3-4, BWR50-56, DRP3-4

SCT38-39, IPE29-32, LRR1-7

Semantic Completeness for Correct Maintenance: A Strict Hierarchy of Typing and Inheritance

Pure composition obeys this exact same bound, and Proposition 4.16 bounds the work needed to supply the piling-up pairs.66 A frozen hierarchy that fits today’s requirements keeps only a fixed number of valid inherited pairs. As requirements grow, its share of required answers drops req at every addition, and any view storing at most 𝑀 answers covers at most 𝑀/|𝑅𝑡 | of them (Supplement §4.3). Even parking top permanently outside ancestry avoids deletions and route edits only by leaving 𝑛 + 2 pairs outside inheritance at every version, missing the zero-outside optimum (rechecking those routes at every update is a separate protocol choice; Supplement §4.3; Corollary 6.2). Why batching and pricing cannot hide the count. Because every missing pair is a required yes-orno fact, additive pricing reduces directly to fact counts. Batching an operation across up to 𝑏 facts only divides the cost by 𝑏, never down to zero.

Proposition 4.16 (Batching splits the bill) 68 . The gap counts required yes-or-no answers. (1) Zero on the empty set and additivity over disjoint answer sets make every set’s charge the sum of its single-answer charges. Charging one per answer uniquely gives the set’s size; positive charges make nonempty sets costly. Semantic edits count changed required answers, the number req req of cells in which the two requirement tables differ: |𝑅0 △ 𝑅1 |. (2) Adding unrelated required pairs can make 𝑑 ↓ /|𝑅 req | arbitrarily small without reducing 𝑑 ↓ . (3) Fix an operation type changing at most 𝑏 > 0 required answers per operation. Sound one-parent req req supply needs at least ⌈𝑑 ↓ /𝑏⌉ operations, and changing requirements needs ⌈|𝑅0 △ 𝑅1 |/𝑏⌉ (a human-edit bound requires finite 𝑏). Even when a human edits only a specification and a single generator reevaluation covers the entire change, every faithful design still executes a meaning-changing step (Supplement Theorem 4.4), and batching only shares an operation’s positive price across the answers it covers (Corollary 6.2).

Requirements are fixed before anyone writes code. Fixing a bug to meet an unchanged requirement req req table 𝑅 req keeps the program working without adding a semantic edit (|𝑅0 △ 𝑅1 | = 0), though it never erases standing outside supply. We compare updates whose endpoints both preserve required facts and keep the program working. One specification edit can trigger a generator that computes every affected pair, just as zero-error information theory fixes the required information before pricing its encoding [102]. New behavior is defined once at its source; slop is code that restates facts native features would derive from that source. Dynamic rules (metaclasses, descriptors, __getattribute__, or generated ancestry) can reuse a rule if and only if equal inputs always need equal results. Needing a different result on the same input forces a rule change (exact minimum: Supplement §13.3).69 Also, being able to answer whether class 𝑐 gets implementation 𝑓 does not mean you can list every provider of 𝑐 (Supplement §13.2), and grouping or generating routes never lowers the ancestry gap.70 What about method-name clashes and open recursion? A common defense of banning multiple inheritance is that it eliminates method-name clashes. The next theorem proves the exact opposite: refactoring away multiple parents never removes a single name clash. Instead, it keeps every conflict and adds the ancestry gap on top.

Theorem 4.17 (You can’t refactor away a name clash) 71 . Fix required pairs, implementation member names, and the required winner at every lookup. Let Conf be consumer lookups with two distinct implementations of the same name. Every answer-preserving design, with multiple parents, one parent, or no inheritance, has the same Conf and 𝑘 = | Conf | winner answers. Multiple parents supply every

OPT3-4 67 SCT40-45 68 BWR22-23, BWR28, BWR43-44, BWR50-56, GRI1-4, SCC1-9 BWR8-9, BWR12, SCT24-25, SDN13-17 71 BLK1-10, NHF53-58, NHF64-68

RBF3-6

BWR1-2,

Tristan Simas
