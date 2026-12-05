# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 2 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Symmetry makes Opt constant on each orbit.14 For a complete representative family, the certificate is polynomial in the number of inputs 𝑑 when the alphabet size 𝑘 is fixed. On a full product, symmetry also carries any single-coordinate relevance witness to every coordinate. By Proposition 2.11, the least sufficient interface is therefore empty when Opt is constant and full otherwise. Testing the empty interface with the histogram test below distinguishes these cases. Proposition 4.3 (When order doesn’t matter, count histograms) 15 . Let R contain one representative of every orbit type occurring in the finite state family. Two representatives are compatible on 𝐼 when their orbits contain states in the family that agree on 𝐼 . Under symmetric utility, 𝐼 is sufficient if and only if every compatible representative pair has equal optimizer sets. On an explicitly listed state family, exact compatibility is computed by hashing each state by its 𝐼 -projection and recording the orbit types in each bucket. Constructing the buckets takes 𝑂 (|𝑆 |𝑑) time, and recording all compatible type pairs takes at most 𝑂 (|𝑆 | 2 ) additional time. The following histogram test is a directly checkable sufficient condition on an arbitrary listed family: for every 𝑟, 𝑟 ′ ∈ R, |𝐼 | ≤ cm(𝑟, 𝑟 ′ ) =⇒ Opt(𝑟 ) = Opt(𝑟 ′ ). Then 𝐼 is sufficient. The checker performs one optimizer comparison per ordered representative pair. If R contains one representative for each occurring orbit type, then    2 𝑑 +𝑘 −1 𝑑 +𝑘 −1 |R| ≤ , |R| ≤ . 𝑘 −1 𝑘 −1 On the full product 𝑆 = {0, . . . , 𝑘 −1}𝑑 , the histogram implication is also necessary: two orbit types have representatives agreeing on 𝐼 if and only if |𝐼 | ≤ cm(𝑟, 𝑟 ′ ). The histogram test is therefore exact on the full product and merely sufficient on an arbitrary listed subfamily. Proof. States in one orbit have equal optimizer sets. A pair agreeing on 𝐼 maps to a compatible representative pair; compatibility supplies the converse witness. This proves the exact representative test. For the histogram certificate, if states 𝑠, 𝑠 ′ agree on 𝐼 , the multiset of their values on 𝐼 is a submultiset of both state histograms. Therefore |𝐼 | ≤ cm(𝑠, 𝑠 ′ ). Choose representatives 𝑟, 𝑟 ′ of their orbit types. Symmetry transfers Opt(𝑠) and Opt(𝑠 ′ ) to the representative optimizer sets, while orbit invariance transfers common multiplicity. The certificate hypothesis gives Opt(𝑟 ) = Opt(𝑟 ′ ), hence Opt(𝑠) = Opt(𝑠 ′ ).

DQ82

DQ83-85, SYM1-7

•

Simas

On the full product, the converse compatibility statement follows by choosing any common submultiset of size |𝐼 | from the two histograms, placing it on the coordinates of 𝐼 in both states, and arranging the remaining symbols on the other coordinates. Thus |𝐼 | ≤ cm(𝑟, 𝑟 ′ ) is exactly the compatibility condition there. Orbit types are multisets of 𝑑 values from a 𝑘-element alphabet. The stars-and-bars count bounds a family −1 with one representative per orbit type by 𝑑+𝑘 𝑘 −1 . Its square gives the comparison count, which is polynomial in 𝑑 for fixed 𝑘.16 ■ Single-action, bounded-state, strict-dominance, and constant-optimizer instances give further elementary boundary cases.

4.4

An Audit Procedure

Figure 5 turns these certificates into a preservation audit with three possible outcomes.

Fix the retained inputs I and the admitted states. Required response: the complete original optimal-action set.

yes

Verified utility factorization through I?

no such proof available

Audit I on the declared domain

Explicit table: scan agreeing state pairs. Otherwise: use an applicable, validated structural check (cancellation, rank factors, bounded width, or symmetry).

preservation certificate

conflicting pair

no conclusive result

Deletion proved safe Every required answer survives.

Deletion refuted Two agreeing states need different answers.

Unresolved No verdict from the checks performed.

*Fig. 5. A preservation audit has three outcomes: a certificate, a conflicting pair, or no verdict. Minimality, support coverage,*

and decisiveness require their own checks.

#### 4.4.1 Contract and Checks. Record the response, declared states and observations, supplied encoding, and

candidate 𝐼 . A listed audit covers its rows; a product audit covers all combinations. Absence from a sample does not establish zero probability. For stochastic or sequential audits also record normalized probabilities, support obligations, horizon, and any alternation promise. A verified factorization 𝑈 (𝑎, 𝑠) = 𝑈b (𝑎, 𝑠𝐼 ) certifies sufficiency by Theorem 2.6. Without one, scan agreeing pairs if the table is explicit; otherwise try the applicable decomposition, bounded-width, or symmetry checks above. Validate their prerequisites: the compiled CSP must encode the conflicting pairs, and symmetry needs a

DQ82-85, SYM1-7

Proving Unnecessary Complexity

•

checked presentation, proof, or trusted contract. A failed sufficient check is not a refutation; unequal histogram labels refute deletion only if their orbits contain agreeing states. The preceding proofs establish correctness and Table 1 gives the costs, excluding certificate discovery and validation. Explicit value lists are required where values are compared; a binary domain-size declaration does not supply them. To certify inclusion-minimality, test every single-input deletion 𝐼 \ {𝑖} and require each to fail preservation. Coverage and decisiveness require their separate contracts (Section 6.2).

#### 4.4.2 Auditing the Same Classifier on Two State Domains. We audited one frozen decision tree on two declared

domains, using the UCI digits data distributed by scikit-learn (Alpaydin and Kaynak 1998; Pedregosa et al 2011). Each 8 × 8 image was pooled into sixteen 2 × 2 block sums and quantized to four values at cut points 8, 24, 40: intervals [0, 8), [8, 24), [24, 40), and [40, 64]. A stratified 70/30 split with seed 1729 gave 1,257 training and 540 held-out images. The tree used Gini splitting, maximum depth ten, and a three-sample leaf floor. The fitted tree had depth ten, 121 leaves, and accuracy 414/540 = 76.7%. The preservation target is its frozen prediction, not the data label. The listed domain contains 510 distinct held-out inputs. Each differently predicted pair contributes the blocks distinguishing it. The 21,203 distinct sets reduce to nineteen constraints after removing those implied by smaller sets. Exhausting all 216 interfaces gives minimum eleven, with five smallest and nine inclusion-minimal interfaces. Greedy selection, which repeatedly adds the block covering the most remaining constraints, also returns eleven with deterministic tie-breaking. The product domain admits all 416 quantized inputs. Comparing the tree’s leaf boxes—the regions of block values reaching each leaf—finds fifteen relevant blocks, which form the unique smallest sufficient interface by Proposition 2.11. It retains every block except block 13. Blocks are numbered from one to sixteen in row-major order, as in Figure 2. Four blocks absent from the selected eleven-block minimum become necessary: blocks 1, 4, 5, and 14. For each, the artifact supplies a pair differing only in that block with different predictions. Figure 2 shows one such pair; the four pairs refute the listed certificate on the product. The symbolic audit checks overlaps between differently labelled leaf boxes, covering all 416 product inputs without enumerating them. Some product inputs are implausible handwriting; restricting the declaration to independently justified plausible inputs defines a different domain and requires its own audit. Same frozen tree, two declared domains: eleven blocks suffice on the held-out rows, fifteen are necessary across the full product, and four conflicting pairs refute the smaller interface. The archive records the canonical interfaces, tree configuration and hash, rows, witnesses, and replay command. Greedy’s general guarantee comes from the hitting-set theorem (Proposition 6.42), not its success on this instance. Data and Code Availability locates the archive. 4.4.3

Running the Audit on the Sensor Controller.

Example 4.4 (End-to-end pre-flight audit of the sensor controller). For the opening controller, 𝐼 = {1} is decisive but not preserving: (0, 0, 06 ) and (0, 1, 06 ) agree on 𝐼 and require brake and steer. The additive decomposition check cannot certify 𝐼 : a state term shared by all actions cannot change which wins. Write the scores as 4(1 − 𝑥 1 ) (1 − 𝑥 2 ) for brake, 2(1 − 𝑥 1 )𝑥 2 for steer, and 4𝑥 1 for continue. The six unused sensors have constant factors in this expression, whereas 𝑥 2 varies. The invariant-factor check certifies 𝐽 = {1, 2} but fails for 𝐼 . The two-copy CSP finds the same conflicting pair for 𝐼 . After removing the isolated diagnostic pairs, one bag contains 𝑥 1, 𝑥 2, 𝑥 1′ , 𝑥 2′ , giving width at most three. For 𝐽 the CSP is unsatisfiable because every agreeing state pair has the same utility. Full coordinate-permutation symmetry is absent: 𝑥 1 and 𝑥 2 play different roles, so the histogram check is inapplicable, not inconclusive. Recovering the controller’s original actions therefore needs both hazard sensors, 𝐽 . If the contract only asks for a unique winner after averaging hidden states, retaining 𝑥 1 alone, 𝐼 , suffices.

•

Simas

## 5 What You Have to Prove to Say “It Doesn’t Matter”

### 5.1 Choosing Inputs and Checking States

The agreement-only controller leaves a choice: keep either hazard sensor. With missing combinations, an auditor may likewise have to choose among different sufficient input sets. Once a set is chosen, every admitted pair that looks the same through it must require the same complete optimal-action set. Formally, when circuits specify the states and utility and 𝑘 is the budget,

∃𝐼 (|𝐼 | ≤ 𝑘)

𝑠𝐼 = 𝑡𝐼 =⇒ Opt(𝑠) = Opt(𝑡).

Choose inputs, then check every pair: that existential–universal pattern is what places the audit in Σ𝑃2 . A completeness result establishes both an upper bound and matching hardness: the audit can be solved within the named class, and a solver for it would solve every problem in that class through a polynomial-time reduction. On a complete product, the smallest sufficient set is unique and keeps exactly the inputs that matter. Each omitted input must still be proved not to matter. The classification below shows that this audit is coNP-complete, while missing combinations retain the harder choice between alternative sufficient sets. Table 2 separates the four central questions. For deletion, one conflicting pair witnesses failure (coNP). Support coverage asks whether every reading admitted by the interface can actually arise: each needs a positive-probability state behind it (Π𝑃2 ). A unique conditional winner instead requires adding the scores of hidden states and comparing the totals (PP). The budget query must choose inputs that give every observation one winner. The nested class in the last row records those operations in order: choose the inputs, search for an observation that fails the requirement, and compare its weighted scores. Question

Model supplied to the auditor

Complexity

Can this input be deleted?

Boolean product; circuit utility; two actions and at most two optimal-action sets

coNP-complete

Can preserving inputs fit a budget?

Circuits specify allowed Boolean states and utility; combinations may be missing

Σ𝑃2 -complete

Circuit presentation; probabilities sum to one and have power-of-two denominators (dyadic)

Π𝑃2 -complete

∀𝑠, 𝑡 ∈ 𝑆 :

Does the interface preserve, with support for every declared observation?

PP Full product of fields of size at most four; circuit Can inputs within budget make every NP (NP ) -complete presentation; two actions; independent uniform inputs observation decisive?

*Table 2. Four input-removal questions. The first is the baseline; the other three expose coordinate choice, support coverage,*

and weighted comparison. These are decision problems under the stated succinct models, not runtime predictions for individual instances. The full classifications appear in Table 5.

5.2

Relation to Existing Complexity Results

We keep the decision rule fixed and ask which inputs recover all its best actions. How the states are supplied changes the difficulty: choosing preserving columns within a budget on listed rows is NP-complete, while a full product has one least sufficient set (Bassan et al 2024; Wong and Ziarko 1985). Theorem 6.7 classifies the missing-combinations case with ordinary Boolean bit budgets. Bassan et al. study a local reason for one MLP prediction. Selecting an internal neural subcircuit that remains faithful globally is the task of Adolfi et al., while

Proving Unnecessary Complexity

•

Umans minimizes the size of an equivalent Boolean formula. These problems differ in what the auditor is allowed to select (Adolfi et al 2025; Bassan et al 2024; Umans 2001). Preserving columns are reducts in an optimizer-labelled table; a backdoor to constant-optimizer problems asks for the same constancy. The supplement’s Input Preservation in Existing AI Models gives the exact identifications and separates this target from selecting one action or preserving numerical values. Wäldchen et al. choose variables that determine one supplied binary prediction with a prescribed probability; their within-budget query is NPPP -complete (Wäldchen et al 2021). Probabilistic decision-tree explanations also concern one supplied input (Arenas et al 2025). Here the retained inputs must give every observation a unique conditional winner. Choosing those inputs therefore leaves a universal observation audit, giving the nested PP NP (NP ) classification. Compact finite-horizon POMDP planning is already PSPACE-complete (Mundhenk et al 2000). Theorem 7.7 instead compares the full and projected complete optimizer sets at roots or histories and selects one fixed coordinate interface within a budget. Krause and Guestrin optimize scalar value of information and prove NPPP -hardness even for polytrees (Krause and Guestrin 2009). Same-decision probability asks whether hidden information would change a threshold decision and supports stopping and feature selection (Chen et al 2014; A. Choi et al 2012; Y. Choi et al 2017). Decisiveness here requires a unique conditional winner at every observation; preservation instead recovers the complete, possibly tied optimal-action set.

Once explicit decompositions and symmetry certificates are gone, every shortcut people use to claim an input doesn’t matter hits a complexity wall. Proving even one input doesn’t matter requires ruling out every conflicting pair of admitted states. Three natural complications push that baseline higher: choosing among alternative preserving sets when input combinations are missing, proving every declared observation can actually occur, and comparing weighted scores to guarantee one conditional winner. Table 2 lists the four questions side by side. Five results carry this section, closing each dodge in turn. Theorem 6.7 proves that missing state combinations keep the input-selection layer alive (Σ𝑃2 -complete), while Theorem 6.29 proves that requiring every declared observation to occur lifts certification to Π𝑃2 -complete. Theorem 6.35 proves that asking for one conditional winner PP within budget is NP (NP ) -complete even with two actions and independent uniform inputs. Theorems 6.39 and 6.41 close the approximation escape route on succinct Boolean products against greedy hitting set on explicit tables, and Corollary 6.49 lifts preservation up the sequential move-alternation ladder. The supplement’s Fixedblock normalization, Within-Budget Decisiveness Under Conditional Scores, and Product completion sections give the complete transcript, selector and completion derivations.

Without Structure, “It Doesn’t Matter” Climbs the Hierarchy

6.1

Input Sufficiency: Product Closure Versus Missing Combinations

Deleting the second hazard sensor merges a brake state with a steer state. One such pair proves the sensor matters; proving it doesn’t matter must exclude every such pair. On all input combinations, the budget query asks how many inputs matter individually. Missing combinations can instead permit different sufficient choices. The formal queries use the encodings in Remark 3.2. 6.1.1

Product Closure Removes the Coordinate Choice.

Problem 6.1 (SUFFICIENCY-CHECK). Given a finite coordinate presentation D and 𝐼 , is 𝐼 sufficient? Problem 6.2 (WITHIN-BUDGET-SUFFICIENCY). Given a product-coordinate problem D and budget 𝑘, is some |𝐼 | ≤ 𝑘 sufficient?

•

Simas

Problem 6.3 (RESTRICTED-WITHIN-BUDGET-SUFFICIENCY). The same budget query on a finite coordinate presentation, without product closure. Problem 6.4 (SOME-OBSERVATION-SUFFICIENCY). Given a finite coordinate presentation and 𝐼 , is Opt constant on some realized fiber {𝑠 : 𝑠𝐼 = (𝑠 0 )𝐼 }? Product closure reduces the budget query to |𝑅| ≤ 𝑘 for the relevant set 𝑅 (Proposition 2.11). For Boolean responses, 𝑅 is the set of variables the response depends on, studied in junta theory (Fischer et al 2004). These coNP classifications (Bassan et al 2024) establish the cost of checking a compactly supplied response (Balcázar et al 1992; Papadimitriou and Yannakakis 1986). Restricted domains, coverage, and conditional scores introduce the additional quantifiers. Theorem 6.5 (Proving one input doesn’t matter is coNP-complete) 17 . Under the succinct Boolean-product encoding of Section 3, Sufficiency-Check is coNP-complete. Hardness already holds with two actions, at most two optimizer-set values, and a proposed interface obtained from the full interface by deleting one coordinate. Proof. For membership, negating Definition 2.7 gives a polynomial witness (𝑠, 𝑠 ′ ) with 𝑠𝐼 = 𝑠𝐼′ and Opt(𝑠) ≠ Opt(𝑠 ′ ) whenever 𝐼 is not sufficient, so the complement is in NP. For hardness, reduce Tautology on 𝑛 variables to the Boolean product {0, 1}𝑛+1 . Write a state as (𝑥 0, 𝑥), propose the interface containing all 𝑥-coordinates but not 𝑥 0 , and use the actions accept and reject. Set

𝑈 (accept, (0, 𝑥)) = 1,

𝑈 (accept, (1, 𝑥)) = 1[𝜑 (𝑥)],

𝑈 (reject, (𝑥 0, 𝑥)) = 0.

Every 𝑥 0 = 0 state has optimizer {accept}. An 𝑥 0 = 1 state has the same optimizer when 𝜑 (𝑥) holds and the tied optimizer {accept, reject} otherwise. Each proposed-interface fiber consists of (0, 𝑥) and (1, 𝑥), so the interface is sufficient exactly when 𝜑 is a tautology. The validity, projection, and utility circuits have size polynomial in |𝜑 |. ■ Small action sets do not rescue the audit. The hardness persists with just two actions and at most two optimizerquotient classes. Parameterizing by action count or optimizer-quotient size alone is therefore para-coNP-hard (hard even when that parameter is fixed at two). On a full product, choosing which inputs to keep might look harder than checking one deletion. Because product closure forces one unique smallest set, the extra choice collapses back to coNP. Theorem 6.6 (Full products remove the choice, not the proof) 18 . Under the succinct Boolean-product encoding of Section 3, the apparent existential layer in Within-Budget-Sufficiency collapses to relevance containment. Consequently, Within-Budget-Sufficiency is coNP-complete. Proof. Proposition 2.11 identifies sufficient sets on a product space with the supersets of the relevantcoordinate set 𝑅. The within-budget query therefore asks whether |𝑅| ≤ 𝑘. Its complement has a polynomial certificate: list 𝑘 + 1 distinct coordinates and, for each one, a state pair witnessing relevance. This certificate places the problem in coNP. For hardness, reuse the Boolean-product construction in the proof of Theorem 6.5 and set 𝑘 = 0. A sufficient set of size zero exists exactly when its optimizer map is constant, which holds exactly when 𝜑 is a tautology. Thus the 𝑘 = 0 slice is coNP-hard, but its optimum may be zero. The Boolean paired family in Proposition 6.38 replaces that degenerate gap by optimum one versus all 𝑝 coordinates. ■

#### 6.1.2 Missing Combinations Restore the Coordinate Choice. On the agreement-only hazard states 00 and 11,

either sensor suffices. Neither sensor can flip alone, so neither is mandatory by itself, yet dropping both still loses what matters. In larger circuit-defined domains, choosing a sufficient set within budget must be followed by an

DQ40

DQ36, SK4-8

Proving Unnecessary Complexity

•

audit of every state pair that choice merges. The next theorem proves that this choose-then-check structure has the full Σ𝑃2 worst-case complexity, even when each selectable input is one bit. The hardness construction makes a bit budget enforce whole-block choices. For each choice it provides two blocks of input bits. Omitting a bit from each block hides a conflicting state pair that differs only at those two bits. Keeping one whole block prevents this failure; after retaining the mandatory identifier bits, the budget leaves room for exactly one block per choice. Those choices encode a candidate assignment. The remaining state pairs test whether that assignment works for every setting of the other variables. Theorem 6.7 (Missing combinations keep the choice alive) 19 . Restricted-Within-Budget-Sufficiency is Σ𝑃2 -complete under the circuit-defined restricted-state encoding. Hardness already holds when every coordinate is Boolean and the budget counts individual bits. Proof. For membership, first replace 𝑘 by min{𝑘, 𝑛}, which does not change the set of feasible coordinate subsets. Then guess 𝐼 and use a pair of agreeing states with different optimizer sets as the NP witness for failure. The within-budget query is therefore in Σ𝑃2 . For hardness, reduce ∃𝑧 ∀𝑥 𝜑 (𝑧, 𝑥) directly to individually selectable bits. Pad so 𝑑 = |𝑧| ≥ 1 and 𝑢 = |𝑥 | ≥ 1. The main states are 𝑚(𝑧 ′, 𝑥, 𝑟 ) for 𝑟 ∈ {0, 1}, with two actions and ( 0, 𝜑 (𝑧 ′, 𝑥), ′ 𝑈 (0, 𝑚) = 1, 𝑈 (1, 𝑚(𝑧 , 𝑥, 𝑟 )) = 2𝑟, ¬𝜑 (𝑧 ′, 𝑥), Put 𝑇 = 𝑑 + 𝑢 + 1 and 𝐿 = 𝑇 + 1. Each existential bit has two 𝐿-bit candidate blocks 𝑄 𝑗,0, 𝑄 𝑗,1 . Set ( 0 𝑥 0𝑑+1, 𝑧 ′𝑗 = 𝑏, 𝑄 𝑗,𝑏 (𝑚) = 1 𝑧 ′ 𝑥 𝑟, 𝑧 ′𝑗 ≠ 𝑏. Selecting block 𝑄 𝑗,𝑧 𝑗 for every 𝑗 will group the two 𝑟 -states for each matching (𝑧, 𝑥) and expose every offassignment state. Let 𝐹 = 𝑑𝐿 2 , choose ℎ = max{3, ⌈log2 (𝐹 + 1)⌉}, and prepend two marker bits and ℎ public identifier bits. Main states have public word 00 0ℎ . For every ( 𝑗, 𝑖, ℓ) ∈ [𝑑] × [𝐿] × [𝐿], choose a distinct nonzero 𝑐 𝑗,𝑖,ℓ ∈ {0, 1}ℎ and add a forcing pair with public word 00 𝑐 𝑗,𝑖,ℓ . Its first state has all candidate bits zero; its second has ones exactly at 𝑄 𝑗,0 [𝑖] and 𝑄 𝑗,1 [ℓ]. Give the two endpoints opposite unique optimizers. The public bits are forced by vertex-disjoint calibration edges whose candidate bits are all zero. For every payload position 𝑘, use the edge 10 𝑒𝑘+1 ←→ 10 (𝑒𝑘+1 ⊕ 𝑒𝑘 ), with subscripts modulo ℎ. Add 10 1ℎ ↔ 11 1ℎ and 01 0ℎ ↔ 11 0ℎ for the two marker positions, again with opposite unique optimizers at the endpoints. Because ℎ ≥ 3, these calibration endpoints are distinct from one another; their nonzero markers separate them from main and forcing states. The nonzero forcing identifiers separate the forcing pairs from one another and from the main states. Set the bit budget to 𝑞 + 𝑑𝐿, 𝑞 = ℎ + 2. Omitting a public bit merges its calibration pair, so all 𝑞 public bits are mandatory. For each 𝑗, the retained candidate bits must cover every edge of the complete bipartite graph between 𝑄 𝑗,0 and 𝑄 𝑗,1 . Every vertex cover of 𝐾𝐿,𝐿 has size at least 𝐿; a cover of size 𝐿 is one whole side, since omitting a vertex on each side leaves their edge uncovered. The remaining budget therefore selects exactly one complete block per 𝑗 and no other candidate bits. Decode those sides as 𝑧.

LMS1-2

•

Simas

For this canonical mask, every forcing and calibration state is isolated. The main states with 𝑧 ′ = 𝑧 form exactly the two-state fibers indexed by 𝑥; if 𝑧 ′ ≠ 𝑧, one retained block contains the exposed identifier 1𝑧 ′𝑥𝑟 , so that main state is a singleton. The two matched states both prefer action zero when 𝜑 (𝑧, 𝑥) holds; otherwise 𝑟 = 0 prefers zero and 𝑟 = 1 prefers one. Thus this mask is sufficient exactly when ∀𝑥 𝜑 (𝑧, 𝑥). A validity circuit recognizes the three disjoint state families by their public words, decodes the exposed main identifier or forcing index, and checks the displayed bit patterns. The number of coordinates, state-name length, utilities, and all circuits are polynomial in the source size. Thus the construction is a polynomial many-one reduction with Boolean coordinates and an ordinary bit budget. The executable audit exhausts all source predicates and all budget-feasible masks for one existential and one universal bit. Supplement S1.1 also records the preliminary token-field construction. ■ Missing combinations keep the coordinate choice alive: choose which inputs to retain, then check all allowed state pairs that agree on them. The neighboring logic-minimization precedent is Umans’s Σ𝑃2 -completeness result for minimum equivalent DNF and shortest implicants (Umans 2001). The same hardness with a positive tolerance. The utility gaps in the preceding two hardness constructions are integral: every positive pointwise regret is at least one. Accepting actions within a tolerance 0 ≤ 𝜀 < 1 of the best score therefore changes neither construction’s required responses. Corollary 2.15 transfers the coNP proposed-input lower bound and the Σ𝑃2 restricted-domain classification to Adm𝜀 . The later approximation construction separating a one-input optimum from an all-input optimum also has integral gaps (Definition 6.37), so its lower bound survives the same tolerance. Remark 6.8 (Rough-Set Search versus Product-Closed Certification). On listed rows, the auditor may still have to choose between different preserving input sets. A full product fixes the smallest set to the relevant coordinates. The next query leaves the inputs fixed and asks the auditor to choose one reading instead.

#### 6.1.3 One Observation and an Existential–Universal Check. For a fixed retained input set, choose one observation

realized by an allowed state. Check that all states giving that observation have the same complete optimal-action set. The resulting existential–universal pattern yields Σ𝑃2 . In the reduction, existential variables choose the observation and universal variables range over the states that produce it. The algorithm chooses the observation to certify. Anchor and abductive explanations make a related local choice (Darwiche and Hirth 2023; Ignatiev et al 2019; Marques-Silva and Ignatiev 2022; Ribeiro et al 2018). The predecessor comparisons are in Section 5.2. Theorem 6.9 (One safe reading is no shortcut) 20 . Under the succinct Boolean-product encoding of Section 3, Some-Observation-Sufficiency is Σ𝑃2 -complete. Proof. For membership, guess a representative state 𝑠 0 and verify

∀𝑠 ∈ 𝑆 :

(𝑠𝐼 = (𝑠 0 )𝐼 ) ⇒ Opt(𝑠) = Opt(𝑠 0 ).

The action list is polynomial, so both optimizer sets can be computed and compared in polynomial time. The existential guess followed by the universal state check places the problem in Σ𝑃2 .

DQ98, CC4

Proving Unnecessary Complexity

•

For hardness, reduce from an instance ∃𝑧 ∀𝑥 𝜓 (𝑧, 𝑥) of ∃∀-SAT. Pad the universal block so that |𝑥 | ≥ 1, use the Boolean product state space on (𝑧, 𝑥), and retain exactly the 𝑧 coordinates. Take actions yes and no, and define ( 2, 𝜓 (𝑧, 𝑥) is true, 𝑈 (yes, (𝑧, 𝑥)) = 0, 𝜓 (𝑧, 𝑥) is false, ( 1, 𝑥 = 0 |𝑥 | , 𝑈 (no, (𝑧, 𝑥)) = 0, 𝑥 ≠ 0 |𝑥 | . If 𝜓 (𝑧, 𝑥) is true for every 𝑥, action yes is uniquely optimal throughout the 𝑧-fiber. Conversely, suppose 𝜓 (𝑧, 𝑥 ★) is false. When 𝑥 ★ ≠ 0 |𝑥 | , the optimizer at (𝑧, 𝑥 ★) is {yes, no}, while the optimizer at (𝑧, 0 |𝑥 | ) is a singleton. When 𝑥 ★ = 0 |𝑥 | , the optimizer there is {no}. Choose any nonzero 𝑥b, which exists after padding. At (𝑧, 𝑥b) the optimizer is either {yes} or {yes, no}, so it again differs. Thus a 𝑧-fiber is optimizer-constant exactly when ∀𝑥 𝜓 (𝑧, 𝑥), and some realized observation has a constant fiber exactly when the source formula is true. The retained projection and both utilities are computed by circuits of size polynomial in |𝜓 |. The construction is therefore a polynomial-time many-one reduction. ■

6.2

Suppose two inputs report a commanded mode and its confirmed mode. An interlock keeps them in agreement, although the interface schema admits disagreement too. Does deletion have to preserve the response only during interlocked operation, or also at the extra settings admitted by the schema? And must every retained reading be able to occur? Example 6.14 will give this situation explicit scores. The first question chooses which states must keep their responses: only those with positive probability (supported states), or every state the schema admits (declared states). The second asks for observation coverage: every retained reading must have at least one positive-probability state behind it. Removing inputs groups states into fibers, each with one retained reading. A fiber can mix supported and unsupported states or contain no supported state at all. The definitions distinguish these two requirements.

What to Require at Unreachable Observations

Definition 6.10 (Stochastic Decision Problem). A stochastic decision problem is a tuple

D𝑆 = (𝐴, 𝑋 1, . . . , 𝑋𝑛 , 𝑈 , 𝑃), where 𝑃 ∈ Δ(𝑆) is a distribution on 𝑆 = 𝑋 1 × · · · × 𝑋𝑛 . For a retained coordinate set 𝐼 , define the unnormalized score and its complete optimizer by ∑︁ 𝐹𝐼 (𝑠, 𝑎) := 𝑃 (𝑡)𝑈 (𝑎, 𝑡), Opt𝐼stoch (𝑠) := arg max 𝐹𝐼 (𝑠, 𝑎). 𝑡 :𝑡𝐼 =𝑠𝐼

𝑎∈𝐴

On a positive-mass fiber, normalization scales every action score by the same positive number, so this is the ordinary conditional optimizer. On a zero-mass fiber, every action has score zero and Opt𝐼stoch (𝑠) = 𝐴. Definition 6.11 (Preservation on Supported and Declared States). A coordinate set 𝐼 preserves on supported states if ∀𝑠 ∈ supp(𝑃), Opt𝐼stoch (𝑠) = Opt(𝑠). It preserves on every declared state if ∀𝑠 ∈ 𝑆,

Opt𝐼stoch (𝑠) = Opt(𝑠).

The first requirement ignores unreachable states. The second tests every state, including unreachable states in positive-mass fibers. On zero-mass fibers, it compares the pointwise optimizer with the full action set 𝐴.

•

Simas

For any finite observation map 𝜙 : 𝑆 → 𝑌 , the same definitions use the fiber 𝜙 −1 (𝜙 (𝑠)) in place of agreement on 𝐼 . The complexity classifications below use coordinate projections; they do not transfer automatically to arbitrary succinctly represented maps. Definition 6.12 (Input Sufficiency with Observation Coverage). Write F𝐼 (𝑠) = {𝑡 : 𝑡𝐼 = 𝑠𝐼 }. A coordinate set 𝐼 is sufficient with observation coverage if (1) 𝐼 is sufficient, so Opt is constant on every 𝐼 -fiber; and (2) every declared 𝐼 -fiber has a positive-mass realization:

∀𝑠 ∈ 𝑆 ∃𝑡 ∈ F𝐼 (𝑠) : 𝑃 (𝑡) > 0.

For the some-observation query, an 𝐼 -fiber qualifies if it contains a positive-mass state and Opt is constant on that fiber. This requirement never evaluates a conditional expectation on a null event. It requires every observation declared by the interface to occur and to recover the complete pointwise optimizer set.

Definition 6.13 (One Conditional Winner). A coordinate set 𝐼 is decisive if every combinatorial fiber has one conditionally optimal action: ∀𝑠 ∈ 𝑆 ∃𝑎 ∈ 𝐴, Opt𝐼stoch (𝑠) = {𝑎}. For the some-observation version, this singleton condition need hold on only one combinatorial 𝐼 -fiber. Requirement

Question for the retained inputs

Input sufficiency

Do the retained inputs determine the complete optimal-action set at every declared state?

Preservation on supported states

Do conditional and pointwise optimal-action sets agree at every state of positive probability?

Preservation on every declared Do those sets agree at every declared state, including zero-probability states under the state stated score rule? Input sufficiency with observation coverage

Are the inputs sufficient, and does every declared observation have positive probability?

One conditional winner

Does every declared observation have exactly one optimal action under the stated score rule?

*Table 3. What each requirement asks. Under full support the four preservation rows coincide; one conditional winner still*

asks a different question. On a zero-mass fiber the score rule gives every action score zero.

Example 6.14 (Supported and Declared-State Sensor Retention). Let 𝑥 1, 𝑥 2 ∈ {0, 1} record a commanded mode and its confirmed mode, and let 𝐴 = {𝐻, 𝐶} be two control actions. An interlock excludes disagreement during observation, although the interface schema declares all four states. Give the two matched states equal probability: 𝑃 (0, 0) = 𝑃 (1, 1) = 12 , 𝑃 (0, 1) = 𝑃 (1, 0) = 0. The utility table is (𝑥 1, 𝑥 2 ) 𝑈 (𝐻, 𝑥) 𝑈 (𝐶, 𝑥) (0, 0) (0, 1) (1, 0) (1, 1)

Proving Unnecessary Complexity

•

so the unmatched states represent a tie under the system’s fallback rule. Retain 𝐼 = {1}. The two fiber-score vectors are (1, 0) and (0, 1). They reproduce the pointwise optimizer at both supported states. Figure 6 compares 𝐼 with the full interface 𝐽 = {1, 2}. Each 𝐼 -fiber mixes a supported singleton optimizer with an unmatched tie, so 𝐼 is not sufficient and does not preserve on every declared state. With 𝐽 , each state stands alone. It preserves on every declared state because the zero-mass states have both pointwise and fiber optimizer equal to 𝐴; it lacks observation coverage because those observations cannot occur. The empty interface and {2} also mix pointwise labels. Thus no interface is both sufficient and observation-covering on this product.

Keep I = {1}: two observations

Filled states have mass 1/2; hollow states have mass zero. Labels show pointwise optimal actions.

Keep J = {1, 2}: four observations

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

*Fig. 6. The same interlock gives different preservation verdicts. Boxes group states that look the same through the retained*

inputs. Keeping one sensor recovers the actions on the support; keeping both recovers them at every declared state under the zero-score convention. Neither interface is both sufficient and observation-covering: the first mixes pointwise labels, and the second declares unsupported observations.

If an application declares its observation space to be exactly the image of supp(𝑃), coverage is automatic. If the interface schema instead declares the full coordinate product, observation coverage audits the extra observations as well. When each state has one best action and every declared observation is reachable, preservation on every declared state coincides with input sufficiency plus observation coverage; the exact general relationship is proved in Theorem 6.24. For a unique conditional winner, restricting the declaration to reachable observations means testing only positive-mass fibers. The conditional-winner lower bounds use uniform or strictly positive dyadic distributions. Their upper-bound tests can also check that a state producing the observation has positive probability, so these classifications do not depend on the zero-mass convention. Applying the structural certificates. The earlier input-sufficiency checks also prove decisiveness when every observation has positive probability and all states behind it have the same unique best action (Proposition 6.26). Otherwise conditional uniqueness requires its own fiber-score check.

6.3

Markov Blankets and Preservation on Supported States

Set 𝑌 (𝑠) = Opt(𝑠) and let 𝑆 −𝐼 denote the omitted coordinates. A Markov blanket requires that they give no further information about 𝑌 .

•

Simas

Theorem 6.15 (On-support preservation is a Markov blanket) 21 . Assume a finite nonempty action set and nonnegative state probabilities. For every coordinate set 𝐼 , the following are equivalent: (1) 𝑌 is conditionally independent of 𝑆 −𝐼 given 𝑆𝐼 under 𝑃; (2) Opt is constant on 𝐹 ∩ supp(𝑃) for every 𝐼 -fiber 𝐹 ; and (3) 𝐼 is preserving on supported states in the sense of Definition 6.11. Proof. Given a positive-mass (𝑣, 𝑤), the law of 𝑌 is the point mass at 𝑌 (𝑣, 𝑤). Conditional independence holds iff this depends only on 𝑣, proving 1⇔2. Averaging a common optimizer set with positive weights preserves exactly that set, giving 2⇒3. Conversely, a single fiber optimizer cannot equal two different supported pointwise sets. ■ Corollary 6.16 (Full support turns blankets into sufficiency) 22 . Under full support, the conditions of Theorem 6.15 coincide with input sufficiency and its coNP row in Table 5. Without that promise, preservation on every declared state can be stronger and is Π𝑃2 -complete. The coNP classification does not include recognizing full support. Proof. Full support turns item 2 into sufficiency. Otherwise all-state preservation also tests unsupported states within positive fibers and imposes the null-fiber condition of Theorem 6.24; Proposition 6.25 supplies a separation. ■ Corollary 6.17 (Sparse support breaks blanket uniqueness) 23 . Under full support on a product space, the unique minimal Markov blanket for 𝑌 = Opt is the relevant-coordinate set. Without support closure, incomparable minimal optimizer Markov blankets can occur. Proof. Full support reduces the claim to Proposition 2.11. For the separation, take 𝑆 = {0, 1}2 , put mass 1/2 on 00 and 11, and set 𝑈 (𝑎, (𝑥 1, 𝑥 2 )) = 1[𝑎 = 𝑥 1 ]. On the support, either coordinate alone determines Opt = {𝑥 1 }, while the empty set does not. Thus {1} and {2} are incomparable minimal blankets. ■ Koller and Sahami use Markov blankets for sequential feature elimination (Koller and Sahami 1996).

UB15

UB16

UB17-19

Proving Unnecessary Complexity

•

6.4

If two sensor selections each preserve the original actions, can we keep only the sensors they share? On a full product, yes: both must contain every individually necessary sensor (Proposition 2.11). The two-row domain in Figure 3 permits alternatives. Requiring a definite conditional choice permits alternatives even on a full product: either sensor can break a tie that returns when both are hidden. The proposition records when keeping only the shared sensors preserves the guarantee.

Shared Inputs Preserve Actions, Not Conditional Winners
