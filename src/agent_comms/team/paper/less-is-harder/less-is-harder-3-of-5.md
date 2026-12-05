# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 3 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Proposition 6.18 (Two winners can average into a tie) 24 . On Boolean product spaces with nonnegative state weights, both the family of sufficient, observation-covering sets and the family that preserves every declared state are closed under intersection. Decisive coordinate sets need not be intersection-closed, even with two actions, two Boolean coordinates, and a uniform full-support distribution. Proof. Every sufficient and observation-covering set, and every set that preserves on all declared states, is sufficient. Product closure identifies sufficient sets with the supersets of the relevant-coordinate set, so the intersection of two preserving sets remains sufficient. Let 𝐽 denote that intersection and let 𝐼 be either preserving set. On a positive-mass 𝐽 -fiber, the static-sufficiency argument makes the pointwise optimizer constant, so averaging preserves it. On a zero-mass 𝐽 -fiber, the 𝐼 -fiber of any state is a subset of its 𝐽 -fiber and therefore also has zero mass. Preservation on every declared state by 𝐼 then forces Opt(𝑠) = 𝐴, exactly the condition required for preservation on every declared state by 𝐽 . Thus 𝐽 preserves on both kinds of fiber. For observation coverage, every 𝐽 -fiber is a union of 𝐼 -fibers, and each 𝐼 -fiber has a positive-mass representative. Hence every 𝐽 -fiber is positive as well. For failure of decisiveness closure, let the action gap 𝑔 = 𝑈 (𝑎, ·) − 𝑈 (𝑏, ·) on the four states be

𝑥1 = 0 𝑥1 = 1

𝑥2 = 0 𝑥2 = 1 −1 −1 −1

under the uniform distribution. Retaining either coordinate gives weighted fiber gaps 1/2 and −1/2, so both {1} and {2} are decisive. Their intersection is empty, and its sole fiber has total gap zero, so the two actions tie. Thus the intersection is not decisive. ■ Thus the product-space shortcut for within-budget input sufficiency does not settle within-budget decisiveness. The latter still requires choosing a set and comparing its conditional action scores.

6.5

Stochastic Certification

Hiding a sensor leaves several possible states behind one reading. The controller then adds their probabilityweighted action scores. In the opening example this produces a definite brake choice, even though one hidden state requires steer. Section 6.2 specifies which states must still have their original actions recovered.

#### 6.5.1 Preservation and Decisiveness. The two-action examples below isolate both possibilities: preserving a tie,

and obtaining one winner while losing an original response. Example 6.19 (Preservation without Decisiveness). Let 𝑆 = {𝑠 1, 𝑠 2 }, 𝐴 = {𝑎, 𝑏}, and 𝑈 ≡ 0, with positive mass on both states and no retained coordinates. Both optimizer sets are {𝑎, 𝑏}: preservation holds, but decisiveness fails.25 Example 6.20 (Decisiveness without Preservation). Let 𝑆 = {𝑠 1, 𝑠 2 } and 𝐴 = {𝑎, 𝑏} under the uniform distribution, with 𝑈 (𝑎, 𝑠 1 ) = 2, 𝑈 (𝑏, 𝑠 1 ) = 1, 𝑈 (𝑎, 𝑠 2 ) = 0, 𝑈 (𝑏, 𝑠 2 ) = 3.

DC140-143

EX4-5

•

Simas

With no retained coordinates, the expected utilities are (1, 2), uniquely favoring 𝑏. Decisiveness holds, but preservation fails at 𝑠 1 , whose optimizer is {𝑎}.26 Checking preservation starts by comparing the best-action sets within each group of hidden states. To determine whether a conditional winner is unique, the auditor must also add their probability-weighted scores for each action.

6.5.2

Problem 6.21 (Preservation and Observation-Coverage Queries). For each contract in Definitions 6.11 and 6.12, the check query supplies 𝐼 , the within-budget query asks for some |𝐼 | ≤ 𝑘, and the some-observation query asks for one qualifying realized 𝐼 -fiber. Their names are: • On-Support-Preservation-Check, Within-Budget-Support-Preservation, and Some-ObservationSupport-Preservation. A qualifying fiber has positive mass and a constant optimizer on its support. • All-State-Preservation-Check, Within-Budget-All-State-Preservation, and Some-ObservationAll-State-Preservation. A qualifying fiber has Opt𝐼stoch (𝑠) = Opt(𝑠) at every declared state in it. • Sufficiency-With-Coverage-Check, Within-Budget-Sufficiency-With-Coverage, and SomeObservation-Sufficiency-With-Coverage. A qualifying fiber has positive mass and a constant optimizer throughout.

Queries over Reachability and Conditional Scores.

#### 6.5.3 Ignore Impossible States, Keep the Search. Return to the commanded and confirmed modes. If only matched

settings can occur and their required responses differ, either input alone determines the response on the support. Admitting all four settings in the schema does not remove that choice once the audit ignores zero-probability states. By contrast, positive probability on every combination collapses the search to one smallest preserving set. Equivalently, without a full-support promise, finding a small Markov blanket for the optimal-action label stays at full Σ𝑃2 strength. Theorem 6.22 (Ignoring impossible states doesn’t make it easier) 27 . Under the dyadic succinct Booleanproduct encoding of Section 3, with nonnegative normalized probabilities: (1) On-Support-Preservation-Check is coNP-complete; (2) Within-Budget-Support-Preservation is Σ𝑃2 -complete; and (3) Some-Observation-Support-Preservation is Σ𝑃2 -complete. Equivalently, deciding whether an optimizer Markov blanket of size at most the given budget exists without a full-support promise is Σ𝑃2 -complete. The lower bound already holds with two actions, Boolean coordinates, and dyadic probabilities. Proof. Theorem 6.15 identifies preservation on supported states with constancy of Opt on the positive-mass part of every fiber. A failed proposed input set therefore has a polynomial witness: two positive-mass states that agree on 𝐼 and have different optimizer sets. This puts the proposed-input query in coNP. Guessing 𝐼 before that check puts the within-budget query in Σ𝑃2 . For the some-observation query, guess a positive-mass 𝑠 0 and universally check every positive-mass state agreeing with it on 𝐼 ; this also lies in Σ𝑃2 . Proposed-input and some-observation hardness already hold in the full-support subfamily. Give the Boolean products in Theorems 6.5 and 6.9 their uniform distributions and apply Theorem 6.15. For within-budget hardness, take the Boolean restricted-state instance L𝜑 ⊆ {0, 1}𝑁 constructed in Theorem 6.7. Write 𝑑 = |𝑧|, 𝑢 = |𝑥 |, 𝐿 = 𝑑 + 𝑢 + 2, 𝐹 = 𝑑𝐿 2 , ℎ = max{3, ⌈log2 (𝐹 + 1)⌉}, and 𝑞 = ℎ + 2. The construction has 𝑀 = 2𝑑+𝑢+1

EX6-7

main states,

𝐾 = 2𝐹 + 2𝑞

forcing and calibration states.

UB15, LMS1-2

Proving Unnecessary Complexity

•

Choose 𝑒 = ⌈log2 (2𝐾)⌉, put 𝛿 = 2−𝑒 , and set

1 − 𝐾𝛿 . 𝑀 On the full Boolean cube, assign mass 𝜇 to each main codeword, mass 𝛿 to each forcing or calibration codeword, and zero elsewhere. Then 𝐾𝛿 ≤ 1/2, so every allowed codeword has positive dyadic mass, and 𝑀𝜇 + 𝐾𝛿 = 1. The probability circuit recognizes the same three disjoint codeword families as the validity circuit and returns one of these two polynomial-bit constants. No model count is computed. Extend both utilities arbitrarily, say by zero, off the support. Positive-mass pairs agreeing on an interface are now exactly the allowed pairs of L𝜑 agreeing on that interface. By Theorem 6.15, an interface is preserving on supported states exactly when it is sufficient for L𝜑 . The budget is unchanged, so Theorem 6.7 supplies the Σ𝑃2 lower bound. The state, utility, support, and dyadic-mass circuits all have polynomial encoded size. The executable audit checks the normalized masses, the Boolean forcing geometry, and the on-support equivalence for every one-bit source predicate and every budget-feasible interface. ■ 𝜇=

#### 6.5.4 If the Schema Declares It, Check Its Support. Keeping both mode inputs distinguishes all four schema

readings, yet the interlock still prevents the two unmatched readings from occurring. Telling states apart does not prove a reading has positive probability. The next results isolate that extra support obligation step by step: first when every state has positive mass, then when null fibers appear, and finally its exact complexity. That decomposition avoids summing scores whenever pointwise constancy already fixes the winner.28 When every state has positive probability, the support check is automatic and all four preservation contracts agree.29 Theorem 6.23 (Full support collapses all four contracts) 30 . Assume the distribution 𝑃 has full support and the action set is nonempty. Then: (1) both Within-Budget-Sufficiency-With-Coverage and Within-Budget-All-State-Preservation are equivalent to the underlying Within-Budget-Sufficiency query; (2) for each fixed 𝐼 , both some-observation variants are equivalent to the underlying Some-ObservationSufficiency query on 𝐼 . Consequently, under full support, input sufficiency, preservation on supported states, preservation on every declared state, and sufficiency with observation coverage all have the same coNP-complete within-budget query; their someobservation variants all have the same Σ𝑃2 -complete query. The supplement’s Full-support consequences section proves the two underlying equivalences and the full classification. Without full support, the null-score convention adds the following condition.31

Theorem 6.24 (Preservation can hold without observation coverage) 32 . Assume that 𝐴 is nonempty and 𝑃 is nonnegative. Write F𝐼 (𝑠) = {𝑡 : 𝑡𝐼 = 𝑠𝐼 }. Then  Opt is constant on every 𝐼 -fiber,  𝐼 is preserving on every declared state ⇐⇒ (1) ∀𝑠 (∄𝑡 ∈ F𝐼 (𝑠) : 𝑃 (𝑡) > 0) ⇒ Opt(𝑠) = 𝐴 .

By contrast, 𝐼 is sufficient with observation coverage exactly when the first conjunct holds and

∀𝑠 ∃𝑡 ∈ F𝐼 (𝑠) : 𝑃 (𝑡) > 0. Sufficiency with observation coverage implies preservation on every declared state. If Opt(𝑠) ≠ 𝐴 for every state, then the two predicates are equivalent. In particular, the equivalence holds when every pointwise optimizer is a singleton and |𝐴| ≥ 2; the action cardinality assumption is necessary because, for |𝐴| = 1, the unique singleton optimizer is 𝐴 itself.

DC91-93, OU12

DC95-99

DQ94-95

DC108-110, OU14-18

DC113, DC162

•

Simas

Proof. Preservation identifies the common fiber optimizer with every pointwise optimizer in that fiber, so it implies input sufficiency. On a zero-mass fiber every score is zero, making the fiber optimizer 𝐴; preservation there is therefore equivalent to the second conjunct of (1). Conversely, suppose both conjuncts hold. On a positive-mass fiber, let 𝑂 be the common pointwise optimizer. Every action in 𝑂 ties pointwise, and every action outside 𝑂 is strictly worse at each state. Nonnegative averaging with at least one positive coefficient preserves exactly that argmax set. On a zero-mass fiber, all aggregate scores tie and the second conjunct gives the same pointwise optimizer 𝐴. This proves (1). The sufficiency-and-coverage formula is Definition 6.12, written with F𝐼 (𝑠). Its coverage conjunct removes the zero-mass case, so the positive-fiber argument proves preservation on every declared state. Conversely, if preservation on every declared state holds and some fiber has no positive-mass representative, the normal form forces Opt(𝑠) = 𝐴 on that fiber. The stated no-universal-optimizer hypothesis rules this out. ■ Three immediate consequences separate static sufficiency from the stochastic contracts and connect both to decisiveness. Proposition 6.25 (Static sufficiency can fail under zero mass) 33 . There exist instances where the retained inputs determine Opt pointwise but fail preservation on every declared state after a distribution 𝑃 is fixed. Proposition 6.26 (Unique supported winners are automatically decisive) 34 . Suppose that every 𝐼 -fiber has positive probability and that its pointwise optimal-action set is a singleton constant on that fiber. Then 𝐼 preserves on every declared state and is decisive. Corollary 6.27 (Preservation still needs every relevant input) 35 . Every coordinate set that preserves on every declared state contains every statically relevant coordinate. Hence, on the Boolean cube, a yes-instance of Within-Budget-All-State-Preservation with budget 𝑘 has at most 𝑘 statically relevant coordinates. Conversely, input sufficiency on 𝐼 implies preservation on every declared state whenever every 𝐼 -fiber contains a positive-mass state. On one named fiber, optimizer constancy together with positive mass implies preservation on that observation. Proof of Propositions 6.25–6.26 and Corollary 6.27. For the separation, retain the full interface on two states with 𝑃 (𝑠 0 ) = 1, 𝑃 (𝑠 1 ) = 0, and opposite singleton optimizers. Static sufficiency holds, but the null state’s aggregate optimizer is 𝐴. The normal form proves the positive-fiber implications, including uniqueness for a common singleton. Preservation implies sufficiency, hence relevance containment on products and the budget bound; the same averaging argument works on a named positive fiber. ■ Worse, on some sparse distributions no interface at all—not even keeping every single sensor—preserves every declared state under the zero-mass score rule. Proposition 6.28 (Sometimes even keeping everything fails) 36 . On a Boolean product space, let 𝑅 be the statically relevant-coordinate set. No coordinate set preserves on every declared state if and only if there is a state 𝑠 such that Opt(𝑠) ≠ 𝐴 and ∄𝑡 ∈ F𝑅 (𝑠) : 𝑃 (𝑡) > 0. In particular, under the all-state convention, the full coordinate set fails exactly when some zero-probability state 𝑠 has Opt(𝑠) ≠ 𝐴. By contrast, the full coordinate set has observation coverage exactly when every declared state has positive probability. Proof. A preserving 𝐼 contains 𝑅. Every 𝑅-fiber is a union of 𝐼 -fibers with a common pointwise optimizer. If it is positive, averaging preserves that optimizer; if null, all its 𝐼 -fibers are null and preservation forces Opt = 𝐴. Thus

DC108

DQ91, DC138

DQ90-91, DQ96-97

DC126, DC128, DC150

Proving Unnecessary Complexity

A smaller interface can restore preservation on every declared state by grouping an unsupported state with a supported state having the same optimizer. Coverage asks a different question: for every reading the interface admits, can we find a state of positive probability that produces it? That is a for-every-reading, find-a-state test. The theorem proves that this extra support obligation reaches Π𝑃2 even when each state has one best action. Theorem 6.29 (If the schema allows it, prove it happens) 37 . Under the dyadic succinct product-state encoding of Section 3, with nonnegative normalized probabilities: (1) Sufficiency-With-Coverage-Check is Π𝑃2 -complete; (2) Within-Budget-Sufficiency-With-Coverage is Π𝑃2 -complete; and (3) Some-Observation-Sufficiency-With-Coverage is Σ𝑃2 -complete. The lower bounds already hold on Boolean product spaces with two actions and dyadic probabilities. The proposed-input and within-budget lower-bound instances have a unique pointwise optimizer at every state. Proof. For a proposed set, input sufficiency is a coNP condition and coverage has the form

any preserving interface makes 𝑅 preserve too. The normal form applied to 𝑅 gives the criterion. Full-interface fibers are singletons, giving the stated special cases. ■

•

∀𝑠 ∃𝑡 :

𝑡𝐼 = 𝑠𝐼 ∧ 𝐶𝑃 (𝑡) > 0.

The matrix is polynomial-time computable, so their conjunction lies in Π𝑃2 . The some-observation query guesses an observation and a positive representative, then universally checks optimizer constancy on that fiber, placing it in Σ𝑃2 . For the within-budget problem, let 𝑅 be the unique statically relevant-coordinate set. If 𝐼 is sufficient with observation coverage and 𝑅 ⊆ 𝐼 , every 𝑅-fiber is a union of 𝐼 -fibers and therefore contains positive mass; sufficiency of 𝑅 then gives 𝑅 observation coverage. Thus 𝑅 is the least sufficient and observation-covering set whenever any one exists, and  ∃𝐼 |𝐼 | ≤ 𝑘 ∧ 𝐼 is sufficient and observation-covering (2) ⇐⇒ |𝑅| ≤ 𝑘 ∧ 𝑅 is sufficient and observation-covering.

The complement of (2) is in Σ𝑃2 . If |𝑅| > 𝑘, a certificate lists 𝑘 + 1 distinct relevant coordinates and a local relevance witness for each. If 𝑅 fails coverage, a certificate lists a state 𝑠 and a set 𝑊 ⊆ 𝑅 of relevant coordinates, with local relevance witnesses, such that every positive-mass state differs from 𝑠 on some coordinate in 𝑊 . The local witnesses certify 𝑊 ⊆ 𝑅, while the disagreement condition excludes every positive-mass realization of 𝑠𝑅 . Thus the whole 𝑅-fiber contains no positive-mass state. Conversely, when an 𝑅-fiber has no positive-mass state, 𝑊 = 𝑅 is a complete certificate. The remaining test is universal with a polynomial-time matrix, so the within-budget problem lies in Π𝑃2 . The matching within-budget reduction below has two separate jobs. Parity and local relevance first pin the only budget-feasible interface; the support circuit then makes coverage of that interface express ∀𝑥 ∃𝑦 𝜑 (𝑥, 𝑦). For matching hardness of the first two queries, reduce the standard ∀𝑥∃𝑦 𝜑 (𝑥, 𝑦) problem (Stockmeyer 1976). Use states (𝑥, 𝑐, 𝑦, 𝑏), observe (𝑥, 𝑏), and put

𝜓 (𝑥, 𝑐, 𝑦) = 𝑐 ∧ 𝜑 (𝑥, 𝑦).

For each (𝑥, 𝑐, 𝑦), give the unique state with 𝑏 = 𝜓 (𝑥, 𝑐, 𝑦) the dyadic atom 2− ( |𝑥 |+|𝑦 |+1) and give its companion mass zero. The distribution is normalized without computing a model count because exactly one state per triple

DC126-130

•

Simas

receives an atom. The (𝑥, 0) fiber is always positive: choose 𝑐 = 0. The (𝑥, 1) fiber is positive exactly when ∃𝑦 𝜑 (𝑥, 𝑦). For actions 𝑎 0, 𝑎 1 , set

𝑈 (𝑎 1, 𝑥, 𝑐, 𝑦, 𝑏) = 1[𝑏 ⊕ parity(𝑥) = 1],

The unique pointwise label is therefore 𝑎𝑏 ⊕parity(𝑥 ) . This optimizer depends only on the observed coordinates, and toggling any 𝑥𝑖 or 𝑏 changes it, so the relevant set is exactly (𝑥, 𝑏). The observed interface is therefore sufficient with observation coverage exactly when ∀𝑥∃𝑦 𝜑 (𝑥, 𝑦), and the budget |𝑥 | + 1 forces the same interface in the within-budget query. All circuits and dyadic numbers have polynomial encoded size. Some-observation hardness already holds in the full-support subfamily by the static Σ𝑃2 reduction and Theorem 6.23. ■ Corollary 6.30 (All-state preservation pays the same price) 38 . Under the same encoding, All-StatePreservation-Check and Within-Budget-All-State-Preservation are Π𝑃2 -complete, and Some-ObservationAll-State-Preservation is Σ𝑃2 -complete. Proof. The normal form in Theorem 6.24 gives the proposed-input upper bound. Passing to the relevantcoordinate set gives the within-budget upper bound, and the selected observation is either a positive constant fiber or a null fiber with universal optimizer, giving the some-observation upper bound. For proposed-input and within-budget hardness, the construction above has a unique pointwise optimizer at every state; sufficiency with observation coverage and preservation on every declared state therefore coincide. Some-observation hardness uses the same full-support static family. ■ The lower-bound instances have unique pointwise winners; support coverage supplies the ∀∃ test.

Problem 6.31 (One-Conditional-Winner Queries). Decisiveness-Check asks whether a supplied 𝐼 is decisive; Some-Observation-Decisiveness-Check asks whether one combinatorial 𝐼 -fiber has a unique winner; and Within-Budget-Decisive-Set asks for a decisive |𝐼 | ≤ 𝑘. 6.5.5 Ask for One Winner Instead of Preservation. For two actions, such as brake and steer, subtract the probabilityweighted steer score from the brake score in each hidden state and add the differences. A positive total selects brake, a negative total selects steer, and zero is a tie. Asking for one winner therefore tests whether this total is nonzero; it does not ask which action wins. With three actions, two holds can instead tie at a threshold that accept must exceed. The class C=P tests whether a signed count is zero; its complement, coC=P, tests whether it is nonzero. For a two-action fiber, zero means a tie and nonzero means one winner. These are different counting tests. A PP-hard test of equality on one two-action fiber would imply PP = C=P. This boundary concerns one observation: the construction assigns each forbidden smaller count its own observation, where equality produces a tie. Checking that every observation avoids a tie therefore expresses a threshold with two actions, giving the proposed-input and within-budget classes (Theorem 6.35). The individual-bit horizon-two reduction will reuse the three-action score mechanism on its own restricted state set. Throughout the stochastic counting results, MAJ means weak majority. For a Boolean formula 𝜓 (𝑦), MAJ𝑦 𝜓

𝑈 (𝑎 0, 𝑥, 𝑐, 𝑦, 𝑏) = 1 − 𝑈 (𝑎 1, 𝑥, 𝑐, 𝑦, 𝑏).

⇐⇒

{𝑦 : 𝜓 (𝑦)} ≥ 2 |𝑦 | −1 .

(3)

For a language class C, write ∃·C for polynomially bounded existential projection: an input is accepted exactly when some polynomial-length string makes the paired input belong to a language in C (Torán 1991; Wagner 1986).

DC126-130

Proving Unnecessary Complexity

Connecting these guesses to solver calls uses oracle transcripts. An oracle transcript records the questions asked and the replies received. Calls are adaptive when a later question depends on an earlier reply. Guessing a complete transcript fixes the questions, but leaves every reply to be checked. For an oracle that asks whether a witness exists, a yes-reply needs one valid witness; a no-reply must rule out every candidate witness. The supplement, Exact-Counting Projection Identities, gives the adaptive-oracle identities and their derivation. Decisiveness implies the some-observation version: choose any state 𝑠 0 . The optimizer of its 𝐼 -fiber is a singleton, although the fiber itself may contain many states.39 Theorem 6.32 (Averaging doesn’t dodge counting) 40 . Under the dyadic succinct encoding, Some-ObservationDecisiveness-Check is NPPP -complete even when the action set has exactly three elements. The hardness already holds for the uniform distribution. Proof. Membership follows by guessing a state 𝑠 0 and an action 𝑎, then using PP comparisons to verify that 𝑎 strictly beats every competitor on the 𝑠 0 -fiber. For hardness, reduce E-MAJSAT, the canonical NPPP -complete problem (Littman, Goldsmith, et al 1998). Given 𝜑 (𝑥, 𝑦), take the uniform state space on (𝑥, 𝑦), retain the 𝑥 coordinates, and set 𝑈 (accept, 𝑥, 𝑦) = 1[𝜑 (𝑥, 𝑦)], 𝑈 (hold𝐿 , 𝑥, 𝑦) = 𝑈 (hold𝑅 , 𝑥, 𝑦) = − 2− ( |𝑦 |+1) . The fiber indexed by 𝑥 has a unique optimum exactly when MAJ𝑦 𝜑 (𝑥, 𝑦) holds, so some observation is decisive exactly when ∃𝑥 MAJ𝑦 𝜑 (𝑥, 𝑦). ■

#### 6.5.6 A Common Counting Source for Two Constructions. The budget query combines three jobs: choose sensors,

check every retained reading, and add the scores of the hidden states behind that reading. The reductions encode those jobs by existential, universal, and counted variables of fixed lengths. This adds a representation requirement to the counting-quantifier and SSAT settings (Lee et al 2018; Littman, Majercik, et al 2001; Torán 1991; Wagner 1986): retained coordinates must encode the existential assignment. The majority-test observations use counted blocks of equal length so that they share one threshold. In the supplementary three-action construction, exposed singleton observations have separate tie-breaking scores; they are not additional majority tests. We use rightassociated oracle notation (Kwisthout 2011); complementing an oracle leaves its adaptive power unchanged. The supplement’s Fixed-block normalization section also normalizes strict to weak majority. Lemma 6.33 (One threshold covers every reading) 41 . The language of Boolean circuits satisfying ∃𝑧 ∀𝑥 MAJ𝑦 𝜑 (𝑧, 𝑥, 𝑦)

•

(4)

(NPPP )

is NP -complete under polynomial-time many-one reductions. Here 𝜑 is evaluated as a circuit, so no auxiliary gate variables enter the majority block. Moreover, the reduction from an input 𝑤 produces a majority block of length 𝑛 𝑦 = 𝑝 (|𝑤 |) for one polynomial 𝑝; the length is independent of the values assigned to (𝑧, 𝑥). Why this holds. Choosing the outer assignment leaves the universal/counting test. Padding makes the majority block length independent of the assignments. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result.

#### 6.5.7 Exact Two-Action Classification. Two actions are enough for the full choose-then-check difficulty. Although

one reading only tests for a tie, a check over every reading can rule out every count below a threshold. For example, a count is at least four exactly when it differs from each of zero, one, two, and three. The threshold lemma below formalizes this step; the selector construction makes the input budget encode the initial choice.

DC19

DC134, OU1, EH4-6

OU13

•

Simas

The supplement’s Exact-Counting Projection Identities identifies the resulting projection forms with the standard oracle classes used below (Torán 1991; Wagner 1986). The zero set of a GapP function defines C=P. After padding two nondeterministic machines to the same path length, every GapP function has the form ∑︁ 𝑔(𝑤, 𝑢) = ℎ(𝑤, 𝑢, 𝑝), ℎ(𝑤, 𝑢, 𝑝) ∈ {−1, 0, 1}, (5) 𝑝 ∈ {0,1}𝑚

where ℎ is computed by a polynomial-size circuit. The relevant complete predicates are ∀𝑥 𝑔(𝑤, 𝑥) ≠ 0,

∃𝑧 ∀𝑥 𝑔(𝑤, 𝑧, 𝑥) ≠ 0.

The next observation lets the universal fiber layer recover a threshold without adding a third action. Lemma 6.34 (Every threshold is a list of avoided ties) 42 . Let 𝑚 ≥ 1, let 𝑐 = |{𝑦 ∈ {0, 1}𝑚 : 𝜑 (𝑦)}|, and encode ℓ ∈ {0, . . . , 2𝑚−1 − 1} with 𝑚 − 1 bits. Then

∃𝑥 𝑔(𝑤, 𝑥) ≠ 0,

𝑐 ≥ 2𝑚−1

⇐⇒

Moreover, with a signed path (𝑏, 𝑣) ∈ {0, 1}𝑚+1 , ( 1[𝜑 (𝑣)], 𝑏 = 0, ℎ(ℓ, 𝑏, 𝑣) = −1[𝑣 < ℓ], 𝑏 = 1

∀ℓ < 2𝑚−1 : 𝑐 − ℓ ≠ 0.

satisfies

∑︁

ℎ(ℓ, 𝑏, 𝑣) = 𝑐 − ℓ.

𝑏,𝑣

Proof. The forbidden values 0, . . . , 2𝑚−1 − 1 are exactly the counts below weak majority. The signed-path identity follows because precisely ℓ strings 𝑣 ∈ {0, 1}𝑚 represent integers below ℓ. ■ Theorem 6.35 (Two actions and fair coins still hit the wall) 43 . Suppose 𝐴 = {𝑎, 𝑏} and define the signed score gap on an 𝐼 -fiber by ∑︁  𝐺 𝐼 (𝑠) := 𝑃 (𝑡) 𝑈 (𝑎, 𝑡) − 𝑈 (𝑏, 𝑡) . 𝑡 :𝑡𝐼 =𝑠𝐼

Then 𝐼 is decisive if and only if 𝐺 𝐼 (𝑠) ≠ 0 for every state 𝑠. Under the succinct dyadic product encoding with exactly two actions: (1) Decisiveness-Check is co(NPPP )-complete; (2) Some-Observation-Decisiveness-Check is coC=P-complete; and PP (3) Within-Budget-Decisive-Set is NP (NP ) -complete. The lower bounds use an independent uniform distribution on a full product. The first two use Boolean coordinates. The minimum reduction uses coordinate domains of size at most four. For 𝐼 = ∅, the proposed-input problem specializes to coC=P-completeness. In query language, item 1 asks whether every fiber avoids a tie, item 2 asks whether some fiber avoids a tie, and item 3 first chooses an interface and then asks whether every resulting fiber avoids a tie.

How the input budget chooses an assignment. For the within-budget lower bound, turn each majority threshold into the nonzero tests of Lemma 6.34. Write 𝑢 = (𝑥, ℓ) for the universal bits together with the threshold index, and pad 𝑢 and the existential assignment 𝑧 to a common length 𝑁 ≥ 1. Each candidate input 𝑞 𝑗,𝑏 has four values: a sign bit 𝑟 𝑗,𝑏 and a bit 𝜉 𝑗,𝑏 of the observation. Selecting one input from each pair (𝑞 𝑗,0, 𝑞 𝑗,1 ) records 𝑧 𝑗 = 𝑏; its observed 𝜉 bits specify 𝑢. Hidden coordinates hold another assignment 𝑧 ′ and a signed path 𝑝. Set the two utilities to 1 + 𝑑 and 1 − 𝑑, where 𝑑 is the signed path value multiplied by the signs selected by 𝑧 ′ . If an interface misses both inputs of any

DC163

DC154, DC158-159

Proving Unnecessary Complexity

•

pair, the hidden sign takes opposite values equally often, cancelling the score gap. That observation ties. Selecting hidden coordinates cannot repair the missing sign. A decisive interface with budget 𝑁 must therefore select exactly one input from each of the 𝑁 pairs. For such an interface, every term with 𝑧 ′ ≠ 𝑧 cancels at a hidden sign from its first mismatch. The terms with 𝑧 ′ = 𝑧 survive. Their gap is a nonzero sign and a positive common factor times 𝑔(𝑤, 𝑧, 𝑢), the signed count from Equation (5). With the threshold construction, this count is 𝑐𝑧,𝑥 − ℓ, where 𝑐𝑧,𝑥 counts satisfying assignments of the original 𝑛 𝑦 -bit block. Every observation avoids a tie exactly when every original count reaches its majority threshold. Figure 7 shows these cancellations; the supplement gives the exact factor, circuit sizes, and complete proof. The takeaway is blunt: dropping ties and stripping the problem down to two actions on completely independent, uniform coin flips does not tame the within-budget audit. Choosing inputs that avoid PP every conditional tie stays NP (NP ) -complete.

Choose one input per bit

𝑞 𝑗,0 (𝑟 𝑗,0, 𝜉 𝑗,0 )

𝑞 𝑗,1 chosen: 𝑧𝑗 = 1

𝑧′ = 𝑧

signed count 𝑔(𝑤, 𝑧, 𝑢)

𝑧′ ≠ 𝑧

hidden sign cancels

omit both inputs: hidden signs cancel 𝐺 𝐼

Two actions: tie or no tie

Which terms survive?

𝑈 (𝑎) = 1 + 𝑑, 𝑈 (𝑏) = 1 − 𝑑 𝐺 𝐼 = 𝐶 𝜒 (𝑐𝑧,𝑥 − ℓ) 𝐶 > 0, 𝜒 ∈ {−1, 1}

all ℓ < 2𝑛 𝑦 −1 avoid zero iff 𝑐𝑧,𝑥 ≥ 2𝑛 𝑦 −1

budget 𝑁 forces one of each pair

*Fig. 7. The two-action selector for Theorem 6.35, item 3. Left: each four-valued input carries a sign and an observation bit;*

omitting an entire pair leaves a cancelling hidden sign, so the budget chooses one input per pair. Middle: hidden assignments inconsistent with that choice cancel; the chosen assignment contributes its signed count. Right: the two action scores tie exactly when that count is zero. Testing every threshold index excludes every count below weak majority. All coordinates are independent and uniform. PP

Remark 6.36 (Why the nested class is not simplified). No collapse of NP (NP ) to NPPP is known. The closure facts used above—PP closure under complement and polynomial truth-table reductions—combine the counting tests inside one fixed oracle transcript. They do not absorb an adaptive outer NP oracle around an NPPP predicate. The theorem therefore states the exact complete class without assuming that the displayed nesting is strict (Torán 1991; Wagner 1986). Since GapP is closed under products, 𝑔 ≠ 0 is equivalent to 𝑔2 > 0, so coC=P ⊆ PP; PP complement closure also places C=P in PP. The action-count boundary therefore remains only for the some-observation query: two actions give coC=P, whereas three actions give NPPP . Equality of those two classes would imply NPPP = PP. Which distribution restrictions already preserve hardness. The proposed-input, some-observation, and two-action within-budget reductions use independent uniform coordinates. These distributions have Bayesian networks of moral treewidth zero, so the hardness survives a stronger restriction than the polytree value-of-information lower

•

Simas

bound of Krause and Guestrin (Krause and Guestrin 2009). The separate three-action construction supplies a polynomial-size circuit for its positive dyadic distribution and product completion; it is retained with the horizontwo proof in the supplement’s Three-Action Carrier for Horizon-Two Inheritance. The two-action construction already matches the one-step upper bounds. The Π𝑃2 observation-coverage reduction still uses an arbitrary succinct support circuit. Whether that result survives a polytree or fixed-treewidth bound on the supplied distribution remains open. This restriction concerns the representation of 𝑃, independently of how 𝑈 is checked.44

6.6

What if we settle for keeping a few extra sensors rather than finding the exact minimum? Every original response must still survive: approximation relaxes how many inputs we keep, never the decisions they recover. On explicit tables, that trade works—greedy hitting set tracks the smallest preserving interface within a tight logarithmic factor. On succinct Boolean products, approximation fails completely: no polynomial algorithm beats returning every input unless P = NP—without structure, “just keep everything” is essentially unbeatable in polynomial time. Formally, a factor-𝜌 approximation is a polynomial-time algorithm for the stated promised family that returns an actual interface satisfying the preservation or decisiveness contract and whose cardinality is at most 𝜌 times the optimum. The promise includes feasibility and a positive optimum where a multiplicative ratio is used. Probabilistic sufficient reasons provide a neighboring local theory with sharp algorithmic and inapproximability results (Arenas et al 2025; Izza et al 2022; Kozachinskiy 2023). Here one projection must preserve the complete optimizer globally. The sufficiency indicator need not have diminishing returns: on two-bit parity, adding the second bit helps only after the first has been selected. Submodular guarantees therefore need an additional hypothesis (Golovin and Krause 2011; Krause and Guestrin 2009). On listed tables, the number of conflicting row pairs distinguished by the retained inputs has diminishing returns, supplying that hypothesis.

Approximation Does Not Rescue Succinct Audits

#### 6.6.1 Succinct Boolean Products: A One-to-𝑝 Gap. The next family always needs at least one input. This gives a

meaningful approximation ratio even when the earlier construction in Theorem 6.5 can have optimum zero. Definition 6.37 (Paired Tautology Family). Let 𝜑 be a Boolean formula on 𝑛 ≥ 1 variables. A state is (𝑔, 𝑥, 𝑦) ∈ {0, 1} × {0, 1}𝑛 × {0, 1}𝑛 , so the presentation has 𝑝 = 2𝑛 + 1 Boolean coordinates. There are two actions, accept and reject. Define 𝐹𝜑 (𝑔, 𝑥, 𝑦) := 1[𝑔 = 1] 1[𝜑 (𝑥) = 1 ∨ 𝑥 = 𝑦] , and put 𝑈 (accept, 𝑔, 𝑥, 𝑦) = 𝐹𝜑 (𝑔, 𝑥, 𝑦), 𝑈 (reject, 𝑔, 𝑥, 𝑦) = 0. The utility circuit has size polynomial in |𝜑 | + 𝑛 and takes only the values zero and one. In particular, the gate indicator multiplies the whole disjunction: 𝐹𝜑 (0, 𝑥, 𝑦) = 0 for every 𝑥, 𝑦. Proposition 6.38 (One input or all of them) 45 . On the paired tautology family, ( 1, 𝜑 is a tautology, OPT(𝜑) = 𝑝 = 2𝑛 + 1, 𝑝, 𝜑 is not a tautology, where OPT denotes the minimum cardinality of a sufficient coordinate set. In particular, every instance in the family has OPT ≥ 1.

DC57, OU8-11, OU36-37, EH2-10

PBA1-7

Proving Unnecessary Complexity

•

Proof. If 𝜑 is a tautology, 𝐹𝜑 = 𝑔, so the gate alone is necessary and sufficient. Otherwise fix 𝑎 with 𝜑 (𝑎) = 0. The states (0, 𝑎, 𝑎), (1, 𝑎, 𝑎) witness gate relevance. For each 𝑖, (1, 𝑎, 𝑎 ⊕𝑖 ) ties, while (1, 𝑎 ⊕𝑖 , 𝑎 ⊕𝑖 ) and (1, 𝑎, 𝑎) strictly prefer accept. These pairs witness relevance of 𝑥𝑖 and 𝑦𝑖 , respectively. All 𝑝 coordinates are therefore necessary. ■ Theorem 6.39 (Nothing beats “just keep everything”) 46 . On the paired tautology family, returning all 𝑝 coordinates is a polynomial-time factor-𝑝 approximation. Unless P = NP, no polynomial-time algorithm has a guarantee 𝜌 (𝑝) < 𝑝 on all sufficiently large odd 𝑝. Thus this nonzero-optimum family has a gap from 1 to 𝑝, and no guarantee strictly below 𝑝 holds uniformly on the family unless P = NP. Proof. Returning the full set has ratio at most 𝑝 because OPT ≥ 1. A ratio 𝜌 (𝑝) < 𝑝 returns fewer than 𝑝 inputs on tautologies and must return all 𝑝 otherwise, deciding Tautology. Padding with unused formula variables reaches every sufficiently large odd 𝑝 in polynomial time. ■ Corollary 6.40 (The cliff survives in encoded length) 47 . Let Λ be the total encoded length of a succinct minimum-sufficiency instance. Unless P = NP, no polynomial-time algorithm has approximation ratio 𝑂 (Λ1−𝜀 ) for any constant 𝜀 > 0. More generally, no such algorithm has ratio 𝑜 (Λ/log Λ). Why this holds. Bounded-occurrence formulas keep the gate-and-wire encoding nearly linear in the coordinate count. The one-to-all gap then gives the stated encoded-length obstruction. The supplement’s section Approximation Transfers gives the complete proof of this result.

#### 6.6.2 Within-Budget Decisiveness Has the Same Worst-Case Gap. The construction uses cancellation rather than

relevance. Let 𝜑 be a Boolean formula on 𝑛 ≥ 1 variables, put 𝑝 = 𝑛 + 1, and use the uniform product on states (𝑔, 𝑥) ∈ {0, 1} × {0, 1}𝑛 . Define ( Í (−1)𝑔 𝑀, 𝜑 (𝑥) = 1, 𝑀 = 2𝑛+1, 𝜒 (𝑔, 𝑥) = (−1)𝑔+ 𝑖 𝑥𝑖 , 𝑑𝜑 (𝑔, 𝑥) = 𝜒 (𝑔, 𝑥), 𝜑 (𝑥) = 0. For two actions 𝑎, 𝑏, set 𝑈 (𝑎) = 𝑀 + 𝑑𝜑 and 𝑈 (𝑏) = 𝑀 − 𝑑𝜑 . These utilities are nonnegative integers with polynomial bit length. Theorem 6.41 (Averaging hits the same “keep everything” wall) 48 . On the family above, ( 1, 𝜑 is satisfiable, OPTdec (𝜑) = 𝑝, 𝜑 is unsatisfiable. Consequently returning all coordinates is a factor-𝑝 approximation, while, unless P = NP, no polynomial-time algorithm has guarantee 𝜌 (𝑝) < 𝑝 on all sufficiently large 𝑝. If Λ is the total succinct input length, the same assumption rules out every ratio 𝑜 (Λ/log Λ) and hence every 𝑂 (Λ1−𝜀 ) for fixed 𝜀 > 0. The lower bound already holds with two actions and an independent uniform distribution on Boolean coordinates.

Why this holds. A satisfying assignment makes the gate singleton decisive. Otherwise parity cancellation makes every proper interface tie; bounded-occurrence formulas transfer this gap to encoded length. The supplement’s section Approximation Transfers gives the complete proof of this result.

PBA1-7

PBA1-7

DC160-161

•

Simas

#### 6.6.3 Explicit Listed Tables: A Logarithmic Guarantee. For a listed presentation and two states with different

optimizer labels, define the discernibility set

𝐷 (𝑠, 𝑡) := {𝑖 : 𝜋𝑖 (𝑠) ≠ 𝜋𝑖 (𝑡)},

D≠ := {𝐷 (𝑠, 𝑡) : Opt(𝑠) ≠ Opt(𝑡)}.

This is the classical rough-set discernibility construction (Skowron and Rauszer 1992). Proposition 6.42 (Explicit tables pay only a log factor) 49 . A coordinate set 𝐼 is sufficient for an explicit listed table if and only if it hits every member of D≠ . An empty member certifies that no sufficient coordinate set exists because the coordinate maps fail to separate two different optimizer labels; otherwise finding the smallest sufficient set is exactly the minimum hitting-set problem for D≠ . If ∅ ∉ D≠ and the table has 𝑁 states and 𝑀 = |D≠ | ≥ 1 distinct discernibility constraints, the greedy covering algorithm returns a sufficient set of size at most    𝑁 𝐻𝑀 OPT ≤ (1 + ln 𝑀) OPT ≤ 1 + ln OPT, in polynomial time (Chvátal 1979). When 𝑀 = 0, the empty set is optimal. Proof. A conflicting pair agrees on 𝐼 iff 𝐼 misses its discernibility set. An empty constraint is therefore  infeasible. Otherwise apply greedy set cover to the 𝑀 ≤ 𝑁2 constraints, one covering set per coordinate. ■ An exhaustive finite census covers all 7,773 antichains of nonempty subsets on at most five coordinates under the declared greedy tie-break. Greedy is exact through four coordinates; its first and largest gap is 3/2 at five coordinates, where it returns three inputs against an optimum of two. Supplement S4 records the protocol and checks. Theorem 6.43 (Listed tables are Set Cover in disguise) 50 . The set-cover gadget uses the listed state set 𝑆 = {false, true} × U with one coordinate map for each set 𝑆𝑖 in the instance:

𝑞𝑖 (𝑏, 𝑢) = 𝑏 ∧ 1[𝑢 ∈ 𝑆𝑖 ].

The optimizer is {accept} on every false-tagged state and {accept, reject} on every true-tagged state. On this family, a coordinate set is sufficient if and only if the corresponding set family is a cover. Feasible solutions are in bijection, and optimum cardinalities coincide.
