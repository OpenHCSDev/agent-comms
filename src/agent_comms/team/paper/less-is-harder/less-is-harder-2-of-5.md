# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 2 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Think of d identical redundant alarm sensors where the controller only cares how many are tripped, not which ones. Whenever permuting coordinates leaves every utility unchanged, states with the same count of each reading (their histogram) have the same optimal actions. We can therefore compare histograms instead of all states when checking a proposed input set. Let S be a finite family of d-tuples over {0, . . . , k − 1}. Here permutation invariance means that for every coordinate permutation σ and every s ∈ S with σs ∈ S, U (a, σs) = U (a, s) for every action a. On the full product this is the usual action of the complete symmetric group; on a listed state family it is only required for pairs that both belong to the declaration. The orbit type of a state is its coordinate

histogram hs . Equal histograms are equivalent to membership in the same permutation orbit. For two states define their common multiplicity by ′

cm(s, s ) :=

k−1 X

min{hs (v), hs′ (v)}.

v=0

In the redundant-alarm picture, cm(s, s′ ) is the largest number of sensors on which two alarm counts can match, so retaining |I| sensors can collapse two orbit types whenever |I| ≤ cm(s, s′ ). Symmetry makes Opt constant on each orbit.16 For a complete representative family, the certificate is polynomial in the number of inputs d when the alphabet size k is fixed. On a full product, symmetry also carries any single-coordinate relevance witness to every coordinate. By Proposition 2.12, the least sufficient interface is therefore empty when Opt is constant and full otherwise. Testing the empty interface with the histogram test below distinguishes these cases. Proposition 4.3 (When order doesn’t matter, count histograms) 17 . Let R contain one representative of every orbit type occurring in the finite state family. Two representatives are compatible on I when their orbits contain states in the family that agree on I. Under symmetric utility, I is sufficient if and only if every compatible representative pair has equal optimizer sets. On an explicitly listed state family, exact compatibility is computed by hashing each state by its I-projection and recording the orbit types in each bucket. Constructing the buckets takes O(|S|d) time, and recording all compatible type pairs takes at most O(|S|2 ) additional time. The following histogram test is a directly checkable sufficient condition on an arbitrary listed family: for every r, r′ ∈ R, |I| ≤ cm(r, r′ ) =⇒ Opt(r) = Opt(r′ ). Then I is sufficient. The checker performs one optimizer comparison per ordered representative pair. If R contains one representative for each occurring orbit type, then  |R| ≤

 2 d+k−1 |R| ≤ . k−1

 d+k−1 , k−1

On the full product S = {0, . . . , k − 1}d , the histogram implication is also necessary: two orbit types have representatives agreeing on I if and only if |I| ≤ cm(r, r′ ). The histogram test is therefore exact on the full product, and sufficient (though not always necessary) on an arbitrary listed subset of states. Proof. States in the same symmetry orbit have the same optimal actions. Any two states agreeing on I map to a pair of orbit representatives that can match on I, and in the other direction any such representative pair gives a concrete pair of states agreeing on I. That proves the exact representative test. For the histogram certificate, if s and s′ agree on I, their shared values on I must appear in both value-count histograms, so |I| ≤ cm(s, s′ ). Pick representatives r, r′ for their orbits: symmetry preserves both the optimal actions and the shared value counts, so Opt(r) = Opt(r′ ) implies Opt(s) = Opt(s′ ). On the full product, the converse compatibility statement follows by choosing any shared counts

DQ82

DQ83-85, SYM1-7

totaling |I| from the two histograms, placing those values on the coordinates of I in both states, and arranging the remaining symbols on the other coordinates. Thus |I| ≤ cm(r, r′ ) is exactly the compatibility condition there. Orbit types are multisets of d values from a k-element alphabet. The stars-and-bars count bounds  a family with one representative per orbit type by d+k−1 . Its square gives the comparison count, k−1 which is polynomial in d for fixed k. ■ For an arbitrary compact utility, this check is a promise-class result. A directly checkable sufficient contract is a coefficient or factor representation unchanged by coordinate permutations (for example, all unary coordinate coefficients in each action score are equal and all pairwise coefficients are equal); alternatively, the model may supply an independently checked symmetry proof. Once invariance is established, the histogram certificate above is polynomial in the supplied representative family.

4.4

An Audit Procedure

Figure 5 turns these certificates into a preservation audit with three possible outcomes. Fix the retained inputs I and the admitted states. Required response: the complete original optimal-action set.

yes

Verified utility factorization through I? no such proof available

Audit I on the declared domain Explicit table: scan agreeing state pairs. Otherwise: use an applicable, validated structural check (cancellation, rank factors, bounded width, or symmetry). preservation certificate

Deletion proved safe Every required answer survives.

conflicting pair

Deletion refuted Two agreeing states need different answers.

no conclusive result

Unresolved No verdict from the checks performed.

Figure 5: A preservation audit has three outcomes: a certificate, a conflicting pair, or no verdict. Minimality, support coverage, and decisiveness require their own checks.

4.4.1

Contract and Checks

Record the response, declared states and observations, supplied encoding, and candidate I. A listed audit covers its rows; a product audit covers all combinations. Absence from a sample does not

DQ82-85, SYM1-7

establish zero probability. For stochastic or sequential audits also record normalized probabilities, support obligations, horizon, and any bound on controller–environment move alternations. b (a, sI ) certifies sufficiency by Theorem 2.6. Without one, scan A verified factorization U (a, s) = U agreeing pairs if the table is explicit; otherwise try the applicable decomposition, bounded-width, or symmetry checks above. Validate their prerequisites: the compiled CSP must encode the conflicting pairs, and symmetry needs a checked representation, proof, or trusted contract. A failed sufficient check is not a refutation; unequal histogram labels refute deletion only if their orbits contain agreeing states. The preceding proofs establish correctness and Table 1 gives the costs, excluding certificate discovery and validation. Explicit value lists are required where values are compared; a binary domain-size declaration does not supply them. To certify inclusion-minimality (confirming no proper subset is enough), test every single-input deletion I \ {i} and require each to fail preservation. Coverage and decisiveness require their separate contracts (Section 5.2). 4.4.2

Auditing the Same Classifier on Two State Domains

We audited one frozen decision tree on two declared domains, using the UCI digits data distributed by scikit-learn (Alpaydin and Kaynak 1998; Pedregosa et al 2011). Each 8 × 8 image was pooled into sixteen 2 × 2 block sums and quantized to four values at cut points 8, 24, 40: intervals [0, 8), [8, 24), [24, 40), and [40, 64]. A stratified 70/30 split with seed 1729 gave 1,257 training and 540 held-out images. The tree used Gini splitting, maximum depth ten, and a three-sample leaf floor. The fitted tree had depth ten, 121 leaves, and accuracy 414/540 = 76.7%. The preservation target is its frozen prediction, not the data label. The listed domain contains 510 distinct held-out inputs. Each differently predicted pair contributes the blocks distinguishing it. The 21,203 distinct sets reduce to nineteen constraints after removing those implied by smaller sets. Exhausting all 216 interfaces gives a minimum size of eleven: five interfaces tie at size eleven, and nine in total (those five plus four larger ones) are inclusion-minimal, meaning none can drop a single block without failing. Greedy selection, which repeatedly adds the block covering the most remaining constraints, also returns eleven with deterministic tie-breaking. The product domain admits all 416 ≈ 4.29 × 109 quantized inputs. Comparing the tree’s leaf boxes (the regions of block values reaching each leaf) finds fifteen relevant blocks, which form the unique smallest sufficient interface by Proposition 2.12. It retains every block except block 13. Blocks are numbered from one to sixteen in row-major order, as in Figure 2. Four blocks absent from the selected eleven-block minimum become necessary: blocks 1, 4, 5, and 14. For each, the artifact supplies a pair differing only in that block with different predictions. Figure 2 shows one such pair; the four pairs refute the listed certificate on the product. The symbolic audit checks overlaps between differently labelled leaf boxes, covering all 416 product inputs without enumerating them. Some product inputs are implausible handwriting; restricting the declaration to independently justified plausible inputs defines a non-product domain that requires its own audit and, without explicit domain structure, moves within-budget certification up from coNP to ΣP2 -complete (Theorem 5.7). Same frozen tree, two declared domains: eleven blocks are enough on the held-out rows, fifteen are necessary across the full product, and four conflicting pairs refute the smaller

interface. The archive records the standard interfaces, tree configuration and hash, rows, witnesses, and replay command. Greedy’s general guarantee comes from the hitting-set theorem (Proposition 5.41), not its success on this instance. Data and Code Availability locates the archive. 4.4.3

Running the Audit on the Sensor Controller

Example 4.4 (End-to-end pre-flight audit of the sensor controller). For the opening controller, I = {1} is decisive but not preserving: (0, 0, 06 ) and (0, 1, 06 ) agree on I and require brake and steer. The additive decomposition check cannot certify I: a state term shared by all actions cannot change which wins. Write the scores as 4(1 − x1 )(1 − x2 ) for brake, 2(1 − x1 )x2 for steer, and 4x1 for continue. The six unused sensors have constant factors in this expression, whereas x2 varies. The invariant-factor check certifies J = {1, 2} but fails for I. The two-copy CSP finds the same conflicting pair for I. After removing the isolated diagnostic pairs, one variable group (bag) contains x1 , x2 , x′1 , x′2 , giving width at most three. For J the CSP is unsatisfiable because every agreeing state pair has the same utility. Full coordinate-permutation symmetry is absent: x1 and x2 play different roles, so the histogram check is inapplicable, not inconclusive. Recovering the controller’s original actions therefore needs both hazard sensors, J. If the contract only asks for a unique winner after averaging hidden states, retaining x1 alone, I, is enough.

Without Structure, “It Doesn’t Matter” Climbs the Hierarchy

Once explicit decompositions and symmetry certificates are gone, every shortcut people use to claim an input doesn’t matter hits a complexity wall. Proving even one input doesn’t matter requires ruling out every conflicting pair of admitted states. On a complete product, the smallest sufficient set is unique and keeps exactly the inputs that matter, so auditing a deletion is coNP-complete. On the agreement-only hazard controller, either hazard sensor is enough; in general, missing combinations force an auditor to choose among alternative preserving sets within a budget k and then check every admitted pair that agrees on the choice: ∃I (|I| ≤ k) ∀s, t ∈ S :

sI = tI =⇒ Opt(s) = Opt(t).

Choose inputs, then check every pair: that existential–universal pattern is what places the audit in ΣP2 . A completeness result establishes both an upper bound and matching hardness: the audit can be solved within the named class, and a solver for it would solve every problem in that class through a polynomial-time reduction. These completeness bounds prove that fast evaluation alone never explains why a deletion audit is tractable: whenever simplification is checkable in practice, explicit structure is doing the work. Three complications push the coNP single-deletion baseline (where one conflicting pair refutes a deletion) higher: missing combinations turn the audit into a two-move choose-then-check game (ΣP2 ); observation coverage flips the quantifiers, letting an adversary pick any declared reading and demanding a reachable state behind it (ΠP2 ); and conditional averaging forces an exponential tally across hidden PP states (PP for a majority threshold and coC= P for avoiding an exact tie, rising to NP(NP ) when

choosing inputs within budget so that no reading ties). Table 2 puts these four questions side by side. Question

Model supplied to the auditor

Can this input be deleted?

Boolean product; circuit utility; two actions and coNP-complete at most two optimal-action sets

Can preserving inputs fit a budget?

Circuits specify allowed Boolean states and utility; combinations may be missing

Circuit representation; probabilities sum to one Does the interface preserve, with and have power-of-two denominators (dyadic) support for every declared observation? Can inputs within budget make every observation decisive?

Complexity

ΣP2 -complete ΠP2 -complete

Full product of fields of size at most four; PP circuit representation; two actions; independent NP(NP ) -complete uniform inputs

Table 2: Four input-removal questions. The first is the baseline; the other three expose coordinate choice, support coverage, and weighted comparison. These are decision problems under the stated compact models, not runtime predictions for individual instances. The full classifications appear in

*Table 6.*

Theorem 5.7 classifies missing combinations (ΣP2 -complete), Theorem 5.28 classifies observation PP coverage (ΠP2 -complete), and Theorem 5.34 classifies two-action within-budget decisiveness (NP(NP ) complete even on independent uniform inputs). Theorems 5.38 and 5.40 prove compact inapproximability against greedy hitting set on explicit tables, and Corollary 5.48 lifts preservation up the sequential move-alternation ladder. The supplement’s Fixed-block normalization, Within-Budget Decisiveness Under Conditional Scores, and Product completion sections give the complete transcript, selector and completion derivations.

5.1

Checking an Input Subset: All Combinations vs. Missing Ones

Deleting the second hazard sensor merges a brake state with a steer state. One such pair proves the sensor matters; proving it doesn’t matter must exclude every such pair. On all input combinations, the budget query asks how many inputs matter individually. Missing combinations can instead permit different sufficient choices. The formal queries use the encodings in Remark 3.2. 5.1.1

Product Closure Removes the Coordinate Choice

Think of the three query shapes on the hazard controller’s sensor panel. A proposed-input query asks: can we unplug sensor x2 and keep the rest? A within-budget query asks: we can afford at most k sensors on the board, so does any k-sensor layout work? A some-observation query asks: at least when the dash reads “all clear,” do all hidden states behind that reading want the same move? Problem 5.1 (SUFFICIENCY-CHECK). Given a finite coordinate representation D and I, is I sufficient?

Problem 5.2 (WITHIN-BUDGET-SUFFICIENCY). Given a product-coordinate problem D and budget k, is some |I| ≤ k sufficient? Problem 5.3 (RESTRICTED-WITHIN-BUDGET-SUFFICIENCY). The same budget query on a finite coordinate representation, without product closure. Problem 5.4 (SOME-OBSERVATION-SUFFICIENCY). Given a finite coordinate representation and I, is Opt constant on some realized bucket {s : sI = (s0 )I }? Product closure reduces the budget query to |R| ≤ k for the relevant set R (Proposition 2.12). For Boolean responses, R is the set of variables the response depends on, studied in junta theory (Fischer et al 2004). These coNP classifications (Bassan et al 2024) establish the cost of checking a compactly supplied response (Balcázar et al 1992; Papadimitriou and Yannakakis 1986). Restricted domains, coverage, and conditional scores introduce the additional quantifiers. Theorem 5.5 (Proving one input doesn’t matter is coNP-complete) 19 . Under the compact Boolean-product encoding of Section 3, Sufficiency-Check is coNP-complete. Hardness already holds with two actions, at most two optimizer-set values, and a proposed interface obtained from the full interface by deleting one coordinate. Proof. For membership, whenever I fails, two states s, s′ agree on I while having different optimal actions (Opt(s) ̸= Opt(s′ )). That pair is a short, checkable witness of failure, placing the complement in NP. For hardness, reduce Tautology on n variables to the Boolean product {0, 1}n+1 . Write a state as (x0 , x), propose the interface containing all x-coordinates but not x0 , and use the actions accept and reject. Set U (accept, (0, x)) = 1,

U (accept, (1, x)) = 1[φ(x)],

U (reject, (x0 , x)) = 0.

Every x0 = 0 state has optimizer {accept}. An x0 = 1 state has the same optimizer when φ(x) holds and the tied optimizer {accept, reject} otherwise. Each bucket under the proposed interface consists of (0, x) and (1, x), so the interface is sufficient exactly when φ is a tautology. The validity, projection, and utility circuits have size polynomial in |φ|. ■ Small action sets do not rescue the audit. The hardness persists with just two actions and at most two optimizer-quotient classes. Parameterizing by action count or optimizer-quotient size alone is therefore para-coNP-hard (hard even when that parameter is fixed at two). On a full product, choosing which inputs to keep might look harder than checking one deletion. Because product closure forces one unique smallest set, the extra choice collapses back to coNP. Theorem 5.6 (Full products remove the choice, not the proof ) 20 . Under the compact Booleanproduct encoding of Section 3, the apparent existential layer in Within-Budget-Sufficiency collapses to relevance containment. Consequently, Within-Budget-Sufficiency is coNP-complete.

DQ40

DQ36, SK4-8

Proof. On a product space, an input set works if and only if it includes every relevant input R (Proposition 2.12), so the budget question is simply whether |R| ≤ k. Whenever |R| > k, a short witness lists k + 1 distinct inputs together with a conflicting state pair for each one proving it matters. This places the problem in coNP. For hardness, reuse the Boolean-product construction in the proof of Theorem 5.5 and set k = 0. A sufficient set of size zero exists exactly when its optimizer map is constant, which holds exactly when φ is a tautology. Thus the k = 0 slice is coNP-hard, but its optimum may be zero. The Boolean paired family in Proposition 5.37 replaces that degenerate gap by optimum one versus all p coordinates. ■ 5.1.2

Missing Combinations Restore the Coordinate Choice

On the agreement-only hazard states 00 and 11, either sensor is enough. Neither sensor can flip alone, so neither is mandatory by itself, yet dropping both still loses what matters. In larger circuit-defined domains, choosing a sufficient set within budget must be followed by an audit of every state pair that choice merges. The next theorem proves that this choose-then-check structure has the full ΣP2 worst-case complexity, even when each selectable input is one bit. The hardness construction makes a bit budget enforce whole-block choices. For each choice it provides two blocks of input bits. Omitting a bit from each block hides a conflicting state pair that differs only at those two bits. Keeping one whole block prevents this failure; after retaining the mandatory identifier bits, the budget leaves room for exactly one block per choice. Those choices encode a candidate assignment. The remaining state pairs test whether that assignment works for every setting of the other variables. Theorem 5.7 (Missing combinations keep the choice alive) 21 . Restricted-Within-BudgetSufficiency is ΣP2 -complete under the circuit-defined restricted-state encoding. Hardness already holds when every coordinate is Boolean and the budget counts individual bits. Proof. For membership, first replace k by min{k, n}, which does not change the set of valid coordinate subsets. Then guess I and use a pair of agreeing states with different optimizer sets as the NP witness for failure. The within-budget query is therefore in ΣP2 . For hardness, reduce ∃z ∀x φ(z, x) directly to individually selectable bits. Pad so d = |z| ≥ 1 and u = |x| ≥ 1. The construction uses three disjoint state families, separated by a two-bit marker and h public identifier bits: State family

Public prefix

Calibration edges

nonzero marker (10, 01, 11)

Forcing pairs

00 cj,i,ℓ (cj,i,ℓ

Main states m(z ′ , x, r)

00 0h

Role in the reduction

̸= 0h )

Force all q = h + 2 public bits Force one block Qj,zj per bit (∃z) Pair r ∈ {0, 1} at z ′ = z to test ∀x φ(z, x)

The first two families spend the bit budget to lock in an existential assignment z; the remaining main-state buckets then check ∀x φ(z, x).

LMS1-2

The main states are m(z ′ , x, r) for r ∈ {0, 1}, with two actions and  0, φ(z ′ , x), U (0, m) = 1, U (1, m(z ′ , x, r)) = 2r, ¬φ(z ′ , x), Put T = d + u + 1 and L = T + 1. Each existential bit has two L-bit candidate blocks Qj,0 , Qj,1 . Set  0 x 0d+1 , z ′ = b, j Qj,b (m) = 1 z ′ x r, z ′ ̸= b. j

Selecting block Qj,zj for every j will group the two r-states for each matching (z, x) and expose every off-assignment state. Let F = dL2 , choose h = max{3, ⌈log2 (F +1)⌉}, and prepend two marker bits and h public identifier bits. Main states have public word 00 0h . For every (j, i, ℓ) ∈ [d] × [L] × [L], choose a distinct nonzero cj,i,ℓ ∈ {0, 1}h and add a forcing pair with public word 00 cj,i,ℓ . Its first state has all candidate bits zero; its second has ones exactly at Qj,0 [i] and Qj,1 [ℓ]. Give the two endpoints opposite unique optimizers. The public bits are forced by vertex-disjoint calibration edges whose candidate bits are all zero. For every payload position k, use the edge 10 ek+1 ←→ 10 (ek+1 ⊕ ek ), with subscripts modulo h, where ek is the k-th standard unit bit-vector and ⊕ is bitwise XOR. Add 10 1h ↔ 11 1h and 01 0h ↔ 11 0h for the two marker positions, again with opposite unique optimizers at the endpoints. Because h ≥ 3, these calibration endpoints are distinct from one another; their nonzero markers separate them from main and forcing states. The nonzero forcing identifiers separate the forcing pairs from one another and from the main states. Set the bit budget to q + dL, q = h + 2. Omitting a public bit merges its calibration pair, so all q public bits are mandatory. For each j, the retained candidate bits must cover every edge of the complete bipartite graph between Qj,0 and Qj,1 . Every vertex cover of KL,L has size at least L; a cover of size L is one whole side, since omitting a vertex on each side leaves their edge uncovered. The remaining budget therefore selects exactly one complete block per j and no other candidate bits. Decode those sides as z. For this standard mask, every forcing and calibration state is isolated. The main states with z ′ = z form exactly the two-state buckets indexed by x; if z ′ ̸= z, one retained block contains the exposed identifier 1z ′ xr, so that main state is a singleton. The two matched states both prefer action zero when φ(z, x) holds; otherwise r = 0 prefers zero and r = 1 prefers one. Thus this mask is sufficient exactly when ∀x φ(z, x). A validity circuit recognizes the three disjoint state families by their public words, decodes the exposed main identifier or forcing index, and checks the displayed bit patterns. The number of coordinates, state-name length, utilities, and all circuits are polynomial in the source size. Thus the construction is a polynomial many-one reduction with Boolean coordinates and an

ordinary bit budget. The executable audit exhausts all source predicates and all within-budget masks for one existential and one universal bit. Supplement S1.1 also records the preliminary token-field construction. ■ Missing combinations keep the coordinate choice alive: choose which inputs to retain, then check all allowed state pairs that agree on them. The neighboring logic-minimization precedent is Umans’s ΣP2 -completeness result for minimum equivalent disjunctive normal form (DNF) and shortest implicants (Umans 2001). In practice, claiming that an undocumented subset of plausible combinations makes an input redundant trades one unproved assumption for a strictly harder ΣP2 search problem. The same hardness with a positive tolerance. The utility gaps in the preceding two hardness constructions are integral: every positive single-state regret is at least one. Accepting actions within a tolerance 0 ≤ ε < 1 of the best score therefore changes neither construction’s required responses. Corollary 2.16 transfers the coNP proposed-input lower bound and the ΣP2 restricted-domain classification to Admε . The later approximation construction separating a one-input optimum from an all-input optimum also has integral gaps (Definition 5.36), so its lower bound survives the same tolerance. 5.1.3

One Observation and an Existential–Universal Check

Instead of choosing which inputs to retain, leave the input set fixed and ask whether at least one realized reading is safe: choose one observation realized by an allowed state and check that all states giving that observation share the same complete optimal-action set. That existential–universal pattern again yields ΣP2 , with existential variables choosing the observation and universal variables ranging over the states that produce it (Section 8 compares this query with local explanations for a supplied instance). Theorem 5.8 (One safe reading is no shortcut) 22 . Under the compact Boolean-product encoding of Section 3, Some-Observation-Sufficiency is ΣP2 -complete. Proof. For membership, guess a representative state s0 and verify ∀s ∈ S :

(sI = (s0 )I ) ⇒ Opt(s) = Opt(s0 ).

The action list is polynomial, so both optimizer sets can be computed and compared in polynomial time. The existential guess followed by the universal state check places the problem in ΣP2 . For hardness, reduce from an instance ∃z ∀x ψ(z, x) of ∃∀-SAT. Pad the universal block so that |x| ≥ 1, use the Boolean product state space on (z, x), and retain exactly the z coordinates. Take

DQ98, CC4

actions yes and no, and define  2, ψ(z, x) is true, U (yes, (z, x)) = 0, ψ(z, x) is false,  1, x = 0|x| , U (no, (z, x)) = 0, x ̸= 0|x| . If ψ(z, x) is true for every x, action yes is uniquely optimal throughout the z-bucket. In the other direction, suppose ψ(z, x⋆ ) is false. When x⋆ ̸= 0|x| , the optimizer at (z, x⋆ ) is {yes, no}, while the optimizer at (z, 0|x| ) is a singleton. When x⋆ = 0|x| , the optimizer there is {no}. Choose any nonzero x b, which exists after padding. At (z, x b) the optimizer is either {yes} or {yes, no}, so it again differs. Thus a z-bucket is optimizer-constant exactly when ∀x ψ(z, x), and some realized observation has a constant bucket exactly when the source formula is true. The retained projection and both utilities are computed by circuits of size polynomial in |ψ|. The construction is therefore a polynomial-time many-one reduction. ■

5.2

Requirements at Unreachable Observations

Suppose two inputs report a commanded mode and its confirmed mode. An interlock keeps them in agreement, although the interface schema admits disagreement too. Does knowing what matters require preserving the response only during interlocked operation, or also at the extra settings admitted by the schema? And must every retained reading be able to occur? Example 5.13 will give this situation explicit scores. The first question chooses which states must keep their responses: only those with positive probability (supported states, written supp(P )), or every state the schema admits (declared states). The second asks for observation coverage: every retained reading must have at least one positive-probability state behind it. Removing inputs groups states into buckets, each with one retained reading. A bucket can mix supported and unsupported states or contain no reachable state at all. The definitions distinguish these two requirements. Definition 5.9 (Stochastic Decision Problem). A stochastic decision problem is a tuple DS = (A, X1 , . . . , Xn , U, P ), where P is a probability distribution on S = X1 × · · · × Xn . For a retained coordinate set I, define the unnormalized score and its complete optimizer by FI (s, a) :=

X

Optstoch (s) := arg max FI (s, a). I

P (t)U (a, t),

a∈A

t:tI =sI

On a nonzero-probability bucket, normalization scales every action score by the same positive number, so this is the ordinary conditional optimizer. On a zero-probability bucket, every action has score zero

and Optstoch (s) = A. I Definition 5.10 (Preservation on Supported and Declared States). A coordinate set I preserves on reachable states if ∀s ∈ supp(P ), Optstoch (s) = Opt(s). I It preserves on every declared state if ∀s ∈ S,

Optstoch (s) = Opt(s). I

The first requirement ignores unreachable states. The second tests every state, including unreachable states in nonzero-probability buckets. On zero-probability buckets, it compares the single-state optimizer with the full action set A. For any finite observation map ϕ : S → Y , the same definitions use the bucket ϕ−1 (ϕ(s)) in place of agreement on I. The complexity classifications below use coordinate projections; they do not transfer automatically to arbitrary succinctly represented maps. The zero-probability score rule does not manufacture the complexity jump below: observation coverage (Definition 5.11) avoids null-event conditioning altogether and still hits the same ΠP2 -completeness (Theorem 5.28). Definition 5.11 (Input Sufficiency with Observation Coverage). Write FI (s) = {t : tI = sI }. A coordinate set I is sufficient with observation coverage if 1. I is sufficient, so Opt is constant on every bucket under I; and 2. every declared bucket under I has a nonzero-probability realization: ∀s ∈ S ∃t ∈ FI (s) : P (t) > 0. For the some-observation query, a bucket under I qualifies if it contains a nonzero-probability state and Opt is constant on that bucket. This requirement never evaluates a conditional expectation on a null event. It requires every observation declared by the interface to occur and to recover the complete single-state optimizer set. Definition 5.12 (One Conditional Winner). A coordinate set I is decisive if every declared bucket under I, including zero-probability buckets, has one conditionally optimal action: ∀s ∈ S ∃a ∈ A,

Optstoch (s) = {a}. I

For the some-observation version, this singleton condition need hold on only one declared bucket under I (including zero-probability buckets). Five contracts as rules for a bucket. Dropping a sensor merges states that differed only on that sensor into a single bucket. Each contract in Table 3 specifies what is permitted inside a bucket: • Preservation: every state in a bucket shares the same optimal-action set.

• Coverage: no bucket is empty (no “dead” buckets): every reading allowed by the schema contains at least one reachable state. • Decisiveness: states in a bucket may disagree, provided that averaging their weighted scores yields a single winning action. Table 3 compares all five requirements side by side. Requirement

Question for the retained inputs

Failure mode

Input sufficiency

Do the retained inputs determine the complete optimal-action set at every declared state?

Any two declared states agreeing on I that disagree on Opt

Preservation on reachable states

Do conditional and single-state optimal-action sets agree at every state of positive probability?

Any two reachable states agreeing on I that disagree on Opt

Preservation on every declared state

Do those sets agree at every declared state, Any disagreeing pair, or any dead including zero-probability states under the reading whose states are not a full tie (Opt = A) stated score rule?

Input sufficiency with observation coverage

Are the inputs sufficient, and does every declared observation have positive probability?

One conditional winner

Only a weighted tie (silently flipping Does every declared observation have exactly one optimal action under the stated minority states inside a reading is allowed) score rule?

Any disagreeing pair, or any declared reading that can never occur

Table 3: What each requirement asks and what breaks it. Under full support (when every declared state has positive probability), the four preservation rows coincide, while one conditional winner still asks a different question. On a zero-probability bucket the score rule gives every action score zero. Example 5.13 (Supported and Declared-State Sensor Retention). Let x1 , x2 ∈ {0, 1} record a commanded mode and its confirmed mode, and let A = {H, C} be two control actions. An interlock excludes disagreement during observation, although the interface schema declares all four states. Give the two matched states equal probability: P (0, 0) = P (1, 1) = 12 ,

P (0, 1) = P (1, 0) = 0.

The utility table is (x1 , x2 ) (0, 0) (0, 1) (1, 0) (1, 1)

U (H, x) U (C, x)

so the unmatched states represent a tie under the system’s fallback rule. Retain I = {1}. The two bucket-score vectors are (1, 0) and (0, 1). They reproduce the single-state optimizer at both reachable

states. Figure 6 compares I with the full interface J = {1, 2}. Each bucket under I mixes a supported singleton optimizer with an unmatched tie, so I is not sufficient and does not preserve on every declared state. With J, each state stands alone. It preserves on every declared state because the zero-probability states have both single-state and group optimizer equal to A; it lacks observation coverage because those observations cannot occur. The empty interface and {2} also mix single-state labels. Thus no interface is both sufficient and observation-covering on this product.

Keep I = {1}: two observations

Keep J = {1, 2}: four observations

Filled states have mass 1/2; hollow states have mass zero. Labels show pointwise optimal actions.

00: {H}

10: {H, C}

01: {H, C}

11: {C}

x1 = 0 conditional: {H}

x1 = 1 conditional: {C}

retain x2

Supported states: yes Every declared state: no (hollow states disagree) Sufficient + covered: no (labels differ within groups)

00: {H}

01: {H, C}

10: {H, C}

11: {C}

Conditional and pointwise sets agree. The two hollow observations cannot occur.

Supported states: yes Every declared state: yes (null scores give {H, C}) Sufficient + covered: no (two observations lack support)

Figure 6: The same interlock gives different preservation verdicts. Boxes group states that look the same through the retained inputs. Keeping one sensor recovers the actions on the support; keeping both recovers them at every declared state under the zero-score convention. Neither interface is both sufficient and observation-covering: the first mixes single-state labels, and the second declares unsupported observations. If an application declares its observation space to be exactly the image of supp(P ), coverage is automatic. If the interface schema instead declares the full coordinate product, observation coverage audits the extra observations as well. When each state has one best action and every declared observation is reachable, preservation on every declared state coincides with input sufficiency plus observation coverage. Theorem 5.23 proves the exact general relationship. For a unique conditional winner, restricting the declaration to reachable observations means testing only nonzero-probability buckets. The conditional-winner lower bounds use uniform or strictly positive dyadic distributions. Their upper-bound tests can also check that a state producing the observation has positive probability, so these classifications do not depend on the zero-probability convention. Applying the structural certificates. The earlier input-sufficiency checks also prove decisiveness when every observation has positive probability and all states behind it have the same unique best action (Proposition 5.25). Otherwise conditional uniqueness requires its own bucket-score check.

5.3

Markov Blankets and Preservation on Reachable States

On the positive-probability states, asking which inputs capture everything that matters for Y (s) = Opt(s) is the same question as asking for a Markov blanket: the omitted coordinates S−I must give no further information about Y , a notion Koller and Sahami introduced for sequential feature elimination (Koller and Sahami 1996). Theorem 5.14 (On-support preservation is a Markov blanket) 23 . Assume a finite nonempty action set and nonnegative state probabilities. For every coordinate set I, the following are equivalent: 1. Y is conditionally independent of S−I given SI under P ; 2. Opt is constant on F ∩ supp(P ) for every bucket F under I; and 3. I is preserving on reachable states in the sense of Definition 5.10. Proof. At any positive-probability state (v, w), Y (v, w) is deterministic, so conditioning on (v, w) puts probability 1 on that single value. That distribution depends only on v if and only if Y is constant across every positive-probability state sharing v, proving 1⇔2. Averaging states that share the same optimal set with positive weights keeps that exact optimal set, giving 2⇒3. In the other direction, one averaged group optimizer cannot simultaneously equal two different single-state optimal sets. ■ Corollary 5.15 (Full support turns blankets into sufficiency) 24 . Under full support, the conditions of Theorem 5.14 coincide with input sufficiency and its coNP row in Table 6. Without that promise, preservation on every declared state can be stronger and is ΠP2 -complete. The coNP classification does not include recognizing full support. Proof. Full support turns item 2 into sufficiency. Otherwise all-state preservation also tests unsupported states within positive buckets and imposes the null-group condition of Theorem 5.23; Proposition 5.24 supplies a separation. ■ Corollary 5.16 (Sparse support breaks blanket uniqueness) 25 . Under full support on a product space, the unique minimal Markov blanket for Y = Opt is the relevant-coordinate set. When the positive-probability states do not form a product (without support closure), incomparable minimal optimizer Markov blankets can occur. Proof. Full support reduces the claim to Proposition 2.12. For the separation, take S = {0, 1}2 , put mass 1/2 on 00 and 11, and set U (a, (x1 , x2 )) = 1[a = x1 ]. On the support, either coordinate alone determines Opt = {x1 }, while the empty set does not. Thus {1} and {2} are incomparable minimal blankets. ■

UB15

UB16

UB17-19

5.4

Shared Inputs Preserve Actions, Not Conditional Winners
