# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 3 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

If two sensor selections each capture everything that matters, can we keep only the sensors they share? On a full product, yes: both must contain every individually necessary sensor (Proposition 2.12). The two-row domain in Figure 3 permits alternatives. Requiring a definite conditional choice permits alternatives even on a full product: either sensor can break a tie that returns when both are hidden. The proposition records when keeping only the shared sensors preserves the guarantee. Proposition 5.17 (Two winners can average into a tie) 26 . On Boolean product spaces with nonnegative state weights, both the family of sufficient, observation-covering sets and the family that preserves every declared state are closed under intersection. Decisive coordinate sets need not be intersection-closed, even with two actions, two Boolean coordinates, and a uniform full-support distribution. Proof. Every sufficient and observation-covering set, and every set that preserves on all declared states, is sufficient. Product closure identifies sufficient sets with the supersets of the relevant-coordinate set, so the intersection of two preserving sets remains sufficient. Let J denote that intersection and let I be either preserving set. On a nonzero-probability bucket under J, the static-sufficiency argument makes the single-state optimizer constant, so averaging preserves it. On a zero-probability bucket under J, the bucket under I of any state is a subset of its bucket under J and therefore also has zero mass. Preservation on every declared state by I then forces Opt(s) = A, exactly the condition required for preservation on every declared state by J. Thus J preserves on both kinds of bucket. For observation coverage, every bucket under J is a union of buckets under I, and each bucket under I has a nonzero-probability representative. So every bucket under J is positive as well. For failure of decisiveness closure, let the action gap g = U (a, ·) − U (b, ·) on the four states be x2 = 0 x 2 = 1 x1 = 0 −1 x1 = 1 −1 −1 under the uniform distribution. Retaining either coordinate gives weighted bucket gaps 1/2 and −1/2, so both {1} and {2} are decisive. Their intersection is empty, and its sole bucket has total gap zero, so the two actions tie. Thus the intersection is not decisive. ■ Thus the product-space shortcut for within-budget input sufficiency does not settle within-budget decisiveness. The latter still requires choosing a set and comparing its conditional action scores.

5.5

Stochastic Certification

Hiding a sensor that still matters leaves several possible states behind one reading. The controller then adds their probability-weighted action scores. In the opening example this produces a definite brake choice, even though one hidden state requires steer. Section 5.2 specifies which states must still have their original actions recovered.

DC140-143

5.5.1

Preservation and Decisiveness

The two-action examples below isolate both possibilities: preserving a tie, and obtaining one winner while losing an original response. Example 5.18 (Preservation without Decisiveness). Let S = {s1 , s2 }, A = {a, b}, and U ≡ 0, with positive mass on both states and no retained coordinates. Both optimizer sets are {a, b}: preservation holds, but decisiveness fails.27 Example 5.19 (Decisiveness without Preservation). Let S = {s1 , s2 } and A = {a, b} under the uniform distribution, with U (a, s1 ) = 2,

U (b, s1 ) = 1,

U (a, s2 ) = 0,

U (b, s2 ) = 3.

With no retained coordinates, the expected utilities are (1, 2), uniquely favoring b. Decisiveness holds, but preservation fails at s1 , whose optimizer is {a}.28 Checking preservation starts by comparing the best-action sets within each group of hidden states. To determine whether a conditional winner is unique, the auditor must also add their probabilityweighted scores for each action. 5.5.2

Queries over Reachability and Conditional Scores

Problem 5.20 (Preservation and Observation-Coverage Queries). For each contract in Definitions 5.10 and 5.11, the check query supplies I, the within-budget query asks for some |I| ≤ k, and the some-observation query asks for one qualifying realized bucket under I. Their names are: • On-Support-Preservation-Check, Within-Budget-Support-Preservation, and Some-Observation-Support-Preservation. A qualifying bucket has positive mass and a constant optimizer on its support. • All-State-Preservation-Check, Within-Budget-All-State-Preservation, and stoch Some-Observation-All-State-Preservation. A qualifying bucket has OptI (s) = Opt(s) at every declared state in it. • Sufficiency-With-Coverage-Check, Within-Budget-Sufficiency-With-Coverage, and Some-Observation-Sufficiency-With-Coverage. A qualifying bucket has positive mass and a constant optimizer throughout. 5.5.3

Ignore Impossible States, Keep the Search

Return to the commanded and confirmed modes. If only matched settings can occur and their required responses differ, either input alone determines the response on the support. Admitting all four settings in the schema does not remove that choice once the audit ignores zero-probability states. By contrast,

EX4-5

EX6-7

positive probability on every combination collapses the search to one smallest preserving set. Equivalently, without a full-support promise, finding a small Markov blanket for the optimal-action label stays at full ΣP2 strength. Theorem 5.21 (Ignoring impossible states doesn’t make it easier) 29 . Under the dyadic compact Boolean-product encoding of Section 3, with nonnegative normalized probabilities: 1. On-Support-Preservation-Check is coNP-complete; 2. Within-Budget-Support-Preservation is ΣP2 -complete; and 3. Some-Observation-Support-Preservation is ΣP2 -complete. Equivalently, deciding whether an optimizer Markov blanket of size at most the given budget exists without a full-support promise is ΣP2 -complete. The lower bound already holds with two actions, Boolean coordinates, and dyadic probabilities. Proof. Theorem 5.14 identifies preservation on supported states with constancy of Opt on the nonzeroprobability part of every bucket. A failed proposed input set therefore has a polynomial witness: two nonzero-probability states that agree on I and have different optimizer sets. This puts the proposedinput query in coNP. Guessing I before that check puts the within-budget query in ΣP2 . For the someobservation query, guess a nonzero-probability s0 and universally check every nonzero-probability state agreeing with it on I; this also lies in ΣP2 . Proposed-input and some-observation hardness already hold in the full-support subfamily. Give the Boolean products in Theorems 5.5 and 5.8 their uniform distributions and apply Theorem 5.14. For within-budget hardness, take the Boolean restricted-state instance Lφ ⊆ {0, 1}N constructed in Theorem 5.7. Write d = |z|, u = |x|, L = d + u + 2, F = dL2 , h = max{3, ⌈log2 (F + 1)⌉}, and q = h + 2. The construction has M = 2d+u+1

main states,

K = 2F + 2q

forcing and calibration states.

Choose e = ⌈log2 (2K)⌉, put δ = 2−e , and set µ=

1 − Kδ . M

On the full Boolean cube, assign mass µ to each main state, mass δ to each forcing or calibration state, and zero elsewhere. Then Kδ ≤ 1/2, so every allowed state has positive dyadic mass, and M µ + Kδ = 1. The probability circuit recognizes the same three disjoint state families as the validity circuit and returns one of these two polynomial-bit constants. No model count is computed. Extend both utilities arbitrarily, say by zero, off the support. Nonzero-probability pairs agreeing on an interface are now exactly the allowed pairs of Lφ agreeing on that interface. By Theorem 5.14, an interface is preserving on reachable states exactly when it is sufficient for Lφ . The budget is unchanged, so Theorem 5.7 supplies the ΣP2 lower bound. The state, utility, support, and dyadic-mass circuits all have polynomial encoded size. The executable audit

UB15, LMS1-2

checks the normalized masses, the Boolean forcing geometry, and the on-support equivalence for every one-bit source predicate and every within-budget interface. ■ 5.5.4

If the Schema Declares It, Check Its Support

Keeping both mode inputs distinguishes all four schema readings, yet the interlock still prevents the two unmatched readings from occurring. Telling states apart does not prove a reading has positive probability. The next results isolate that extra support obligation step by step: first when every state has positive mass, then when null buckets appear, and finally its exact complexity. That decomposition avoids summing scores whenever single-state constancy already fixes the winner.30 When every state has positive probability, the support check is automatic and all four preservation contracts agree.31 Theorem 5.22 (Full support collapses all four contracts) 32 . Assume the distribution P has full support and the action set is nonempty. Then: 1. both Within-Budget-Sufficiency-With-Coverage and Within-Budget-All-StatePreservation are equivalent to the underlying Within-Budget-Sufficiency query; 2. for each fixed I, both some-observation variants are equivalent to the underlying SomeObservation-Sufficiency query on I. Consequently, under full support, input sufficiency, preservation on supported states, preservation on every declared state, and sufficiency with observation coverage all have the same coNP-complete withinbudget query. Their some-observation variants all have the same ΣP2 -complete query. The supplement’s Full-support consequences section proves the two underlying equivalences and the full classification. Without full support, the null-score convention adds the following condition.33 Theorem 5.23 (Preservation can hold without observation coverage) 34 . Assume that A is nonempty and P is nonnegative. Write FI (s) = {t : tI = sI }. Then ( I is preserving on every declared state ⇐⇒

Opt is constant on every I-fiber,   ∀s (∄t ∈ FI (s) : P (t) > 0) ⇒ Opt(s) = A .

(1)

By contrast, I is sufficient with observation coverage exactly when the first condition holds and ∀s ∃t ∈ FI (s) : P (t) > 0. Sufficiency with observation coverage implies preservation on every declared state. If Opt(s) ̸= A for every state, then the two predicates are equivalent. In particular, the equivalence holds when every single-state optimizer has one winner and |A| ≥ 2; the two-action requirement (|A| ≥ 2) is necessary because, for |A| = 1, the unique singleton optimizer is A itself.

DC91-93, OU12

DC95-99

DQ94-95

DC108-110, OU14-18

DC113, DC162

Proof. Preservation identifies the common group optimizer with every single-state optimizer in that bucket, so it implies input sufficiency. On a zero-probability bucket every score is zero, making the group optimizer A; preservation there is therefore equivalent to the second condition of (1). In the other direction, suppose both conditions hold. On a nonzero-probability bucket, let O be the common single-state optimizer. Every action in O ties state by state, and every action outside O is strictly worse at each state. Taking a weighted average with nonnegative weights (at least one positive) keeps the exact same winning actions. On a zero-probability bucket, all aggregate scores tie and the second condition gives the same single-state optimizer A. This proves (1). The sufficiency-and-coverage formula is Definition 5.11, written with FI (s). Its coverage condition removes the zero-probability case, so the positive-bucket argument proves preservation on every declared state. In the other direction, if preservation on every declared state holds and some bucket has no nonzero-probability representative, Equation (1) forces Opt(s) = A on that bucket. The stated no-universal-optimizer hypothesis rules this out. ■ Three immediate consequences separate static sufficiency from the stochastic contracts and connect both to decisiveness. Proposition 5.24 (Static sufficiency can fail under zero mass) 35 . There exist instances where the retained inputs determine Opt state by state but fail preservation on every declared state after a distribution P is fixed. Proposition 5.25 (Unique supported winners are automatically decisive) 36 . Suppose that every bucket under I has positive probability and that its single-state optimal-action set is a singleton constant on that bucket. Then I preserves on every declared state and is decisive. Corollary 5.26 (Preservation still needs every relevant input) 37 . Every coordinate set that preserves on every declared state contains every statically relevant coordinate. So, on the Boolean cube, a yes-instance of Within-Budget-All-State-Preservation with budget k has at most k statically relevant coordinates. In the other direction, input sufficiency on I implies preservation on every declared state whenever every bucket under I contains a nonzero-probability state. On one named bucket, optimizer constancy together with positive mass implies preservation on that observation. Proof of Propositions 5.24–5.25 and Corollary 5.26. For the separation, retain the full interface on two states with P (s0 ) = 1, P (s1 ) = 0, and opposite singleton optimizers. Static sufficiency holds, but the null state’s aggregate optimizer is A. Equation (1) proves the positive-bucket implications, including uniqueness for a common singleton. Preservation implies sufficiency, so relevance containment on products and the budget bound; the same averaging argument works on a named positive bucket. ■ Worse, on some sparse distributions no interface at all (not even keeping every single sensor) preserves every declared state under the zero-probability score rule. The reason is direct: keeping every sensor isolates each zero-probability schema state into its own dead reading, where the zeroprobability score rule defaults to a full tie (Optstoch = A), clashing with any state whose single-state I optimal-action set is smaller than A.

DC108

DQ91, DC138

DQ90-91, DQ96-97

Proposition 5.27 (Sometimes even keeping everything fails) 38 . On a Boolean product space, let R be the statically relevant-coordinate set. No coordinate set preserves on every declared state if and only if there is a state s such that Opt(s) ̸= A

and

∄t ∈ FR (s) : P (t) > 0.

In particular, under the all-state convention, the full coordinate set fails exactly when some zeroprobability state s has Opt(s) ̸= A. By contrast, the full coordinate set has observation coverage exactly when every declared state has positive probability. Proof. A preserving I contains R. Every bucket under R is a union of buckets under I with a common single-state optimizer. If it is positive, averaging preserves that optimizer; if null, all its buckets under I are null and preservation forces Opt = A. Thus any preserving interface makes R preserve too. Equation (1) applied to R gives the criterion. Full-buckets are singletons, giving the stated special cases. ■ A smaller interface can restore preservation on every declared state by grouping an unsupported state with a reachable state having the same optimizer. Coverage asks a different question: for every reading the interface admits, can we find a state of positive probability that produces it? That is a for-every-reading, find-a-state test. The theorem proves that this extra support obligation reaches ΠP2 even when each state has one best action. Theorem 5.28 (If the schema allows it, prove it happens) 39 . Under the dyadic compact productstate encoding of Section 3, with nonnegative normalized probabilities: 1. Sufficiency-With-Coverage-Check is ΠP2 -complete; 2. Within-Budget-Sufficiency-With-Coverage is ΠP2 -complete; and 3. Some-Observation-Sufficiency-With-Coverage is ΣP2 -complete. The lower bounds already hold on Boolean product spaces with two actions and dyadic probabilities. The proposed-input and within-budget lower-bound instances have a unique single-state optimizer at every state. Proof. For a proposed set, input sufficiency is a coNP condition and coverage has the form ∀s ∃t :

tI = sI ∧ CP (t) > 0.

The inner predicate is polynomial-time computable, so their conjunction lies in ΠP2 . The someobservation query guesses an observation and a positive representative, then universally checks optimizer constancy on that bucket, placing it in ΣP2 . For the within-budget problem, let R be the unique statically relevant-coordinate set. If I is sufficient with observation coverage and R ⊆ I, every bucket under R is a union of buckets under I

DC126, DC128, DC150

DC126-130

and therefore contains positive mass; sufficiency of R then gives R observation coverage. Thus R is the least sufficient and observation-covering set whenever any one exists, and  ∃I |I| ≤ k ∧ I is sufficient and observation-covering ⇐⇒ |R| ≤ k ∧ R is sufficient and observation-covering.

(2)

The complement of (2) is in ΣP2 . If |R| > k, a certificate lists k + 1 distinct relevant coordinates and a local relevance witness for each. If R fails coverage, a certificate lists a state s and a set W ⊆ R of relevant coordinates, with local relevance witnesses, such that every nonzero-probability state differs from s on some coordinate in W . The local witnesses certify W ⊆ R, while the disagreement condition excludes every nonzero-probability realization of sR . Thus the whole bucket under R contains no nonzero-probability state. In the other direction, when a bucket under R has no nonzero-probability state, W = R is a complete certificate. The remaining test is universal with a polynomial-time quantifier-free check, so the within-budget problem lies in ΠP2 . The matching within-budget reduction below has two separate jobs. Parity and local relevance first pin the only within-budget interface; the support circuit then makes coverage of that interface express ∀x ∃y φ(x, y). For matching hardness of the first two queries, reduce the standard ∀x∃y φ(x, y) problem (Stockmeyer 1976). Use states (x, c, y, b), observe (x, b), and put ψ(x, c, y) = c ∧ φ(x, y). For each (x, c, y), give the unique state with b = ψ(x, c, y) the dyadic atom 2−(|x|+|y|+1) and give its companion mass zero. The distribution is normalized without computing a model count because exactly one state per triple receives an atom. The (x, 0) bucket is always positive: choose c = 0. The (x, 1) bucket is positive exactly when ∃y φ(x, y). For actions a0 , a1 , set U (a1 , x, c, y, b) = 1[b ⊕ parity(x) = 1],

U (a0 , x, c, y, b) = 1 − U (a1 , x, c, y, b).

The unique single-state label is therefore ab⊕parity(x) . This optimizer depends only on the observed coordinates, and toggling any xi or b changes it, so the relevant set is exactly (x, b). The observed interface is therefore sufficient with observation coverage exactly when ∀x∃y φ(x, y), and the budget |x| + 1 forces the same interface in the within-budget query. All circuits and dyadic numbers have polynomial encoded size. Some-observation hardness already holds in the full-support subfamily by the static ΣP2 reduction and Theorem 5.22. ■ Corollary 5.29 (All-state preservation pays the same price) 40 . Under the same encoding, AllState-Preservation-Check and Within-Budget-All-State-Preservation are ΠP2 -complete, and Some-Observation-All-State-Preservation is ΣP2 -complete. Proof. The two-condition rule in Theorem 5.23 gives the proposed-input upper bound. Passing to the relevant-coordinate set gives the within-budget upper bound, and the selected observation is either a

DC126-130

positive constant bucket or a null bucket with universal optimizer, giving the some-observation upper bound. For proposed-input and within-budget hardness, the construction above has a unique singlestate optimizer at every state; sufficiency with observation coverage and preservation on every declared state therefore coincide. Some-observation hardness uses the same full-support static family. ■ The lower-bound instances have unique single-state winners; support coverage supplies the ∀∃ test. 5.5.5

Ask for One Winner Instead of Preservation

Averaging fails on both accuracy and tractability: across the seven control benchmarks audited in Table 5 (including FrozenLake, CliffWalking, Blackjack, and Tiger POMDP), keeping zero sensors remains decisive while flipping 25.0% to 100.0% of optimal decisions, and the audit problem moves into the counting hierarchy below. Problem 5.30 (One-Conditional-Winner Queries). Decisiveness-Check asks whether a supplied I is decisive; Some-Observation-Decisiveness-Check asks whether one declared bucket under I (including zero-probability buckets) has a unique winner; and Within-Budget-Decisive-Set asks for a decisive |I| ≤ k. Decisiveness is a cautionary lower bar, not a safer way to test what matters: weakening preservation to merely asking for one conditional winner per reading gets the worst of both worlds, silently flipping minority states inside a reading while climbing past coNP into counting complexity. For two actions, such as brake and steer, subtract the probability-weighted steer score from the brake score in each hidden state and add the differences. Picture a two-candidate election across exponentially many hidden states: a positive total picks brake, a negative total picks steer, and zero is a dead tie. Asking whether one action wins therefore only tests whether the margin is nonzero; it does not ask which action won. Checking whether candidate A cleared 50% looks like a harder majority test, until you rule out every losing tally one at a time (checking that a count differs from zero, one, two, and three proves it is at least four). With three actions, two identical fallback actions can instead tie at a fixed threshold that a third action must strictly beat. After clearing the common power-of-two denominator, each bucket’s signed score total is a GapP function (the difference between two counts of accepting computation paths). The class C= P tests whether a signed count is zero; its complement, coC= P, tests whether it is nonzero. For a two-action bucket, zero means a tie and nonzero means one winner. These are different counting tests: a PP-hard test of equality on one two-action bucket would imply PP = C= P. That distinction concerns one observation; checking that every observation avoids a tie assigns each losing tally its own observation, recovering a majority threshold with only two actions (Theorem 5.34). Throughout the stochastic counting results, MAJ means weak majority. For a Boolean formula ψ(y), MAJy ψ ⇐⇒ {y : ψ(y)} ≥ 2|y|−1 . (3) Decisiveness implies the some-observation version: choose any state s0 . The optimizer of its bucket under I is a singleton, although the bucket itself may contain many states.41

DC19

Theorem 5.31 (Averaging doesn’t dodge counting) 42 . Under the dyadic compact encoding, Some-Observation-Decisiveness-Check is NPPP -complete even when the action set has exactly three elements. The hardness already holds for the uniform distribution. Proof. Membership follows by guessing a state s0 and an action a, then using PP comparisons to verify that a strictly beats every competitor on the s0 -bucket. For hardness, reduce E-MAJSAT (deciding whether some x makes a formula true for at least half the y assignments), the standard NPPP -complete problem (Littman, Goldsmith, et al 1998). Given φ(x, y), take the uniform state space on (x, y), retain the x coordinates, and set U (accept, x, y) = 1[φ(x, y)],

U (holdL , x, y) = U (holdR , x, y) =

− 2−(|y|+1) .

The bucket indexed by x has a unique optimum exactly when MAJy φ(x, y) holds, so some observation is decisive exactly when ∃x MAJy φ(x, y). ■ 5.5.6

A Common Counting Source for Two Constructions

The budget query combines three jobs: choose sensors, check every retained reading, and tally the scores of the hidden states behind that reading. The reductions encode those three jobs as existential, universal, and majority-counted variable blocks of fixed lengths, adding a representation requirement to counting-quantifier and stochastic SAT (SSAT) settings (Lee et al 2018; Littman, Majercik, et al 2001; Torán 1991; Wagner 1986): the retained coordinates themselves must encode the existential choice. Giving every majority-test reading the same counted-block length lets one threshold cover PP all of them. We use right-associated oracle notation (Kwisthout 2011) (so NP(NP ) denotes an NP machine with adaptive access to an NPPP oracle); the supplement’s Fixed-block normalization section normalizes strict to weak majority and records the supplementary three-action tie-breaking details. Lemma 5.32 (One threshold covers every reading) 43 . The language of Boolean circuits satisfying ∃z ∀x MAJy φ(z, x, y)

(4)

PP

is NP(NP ) -complete under polynomial-time many-one reductions. Here φ is evaluated as a circuit, so no auxiliary gate variables enter the majority block. Beyond that, the reduction from an input w produces a majority block of length ny = p(|w|) for one polynomial p; the length is independent of the values assigned to (z, x). Proof sketch. Choosing the outer assignment leaves the universal/counting test. Padding makes the majority block length independent of the assignments. Complete proof in the supplement’s Supporting Proofs for the Main Results. 5.5.7

Exact Two-Action Classification

Two actions are already enough for the full choose-then-check difficulty. Turning the two-candidate election intuition above into a reduction takes two steps: Lemma 5.33 rewrites a majority threshold as

DC134, OU1, EH4-6

OU13

a list of avoided ties across readings, and the selector gadget below forces the input budget to encode the initial choice. Connecting these guesses to solver calls uses oracle transcripts: an oracle transcript records the questions asked and the replies received, with later questions allowed to depend on earlier replies (adaptive calls). Guessing a complete transcript fixes the questions and leaves every reply to be checked (a yes-reply needs one valid witness; a no-reply must rule out every candidate witness). The supplement’s Exact-Counting Projection Identities identifies the resulting projection forms with the standard adaptive-oracle classes used below (Torán 1991; Wagner 1986). The zero set of a GapP function defines C= P. After padding two nondeterministic machines to the same path length, every GapP function has the form g(w, u) =

X

h(w, u, p) ∈ {−1, 0, 1},

h(w, u, p),

(5)

p∈{0,1}m

where h is computed by a polynomial-size circuit. The relevant complete predicates are ∀x g(w, x) ̸= 0,

∃x g(w, x) ̸= 0,

∃z ∀x g(w, z, x) ̸= 0.

The next observation lets the universal bucket layer recover a threshold without adding a third action. Lemma 5.33 (Every threshold is a list of avoided ties) 44 . Let m ≥ 1, let c = |{y ∈ {0, 1}m : φ(y)}|, and encode ℓ ∈ {0, . . . , 2m−1 − 1} with m − 1 bits. Then c ≥ 2m−1

⇐⇒

∀ℓ < 2m−1 : c − ℓ ̸= 0.

Beyond that, with a signed path (b, v) ∈ {0, 1}m+1 ,  1[φ(v)], b = 0, h(ℓ, b, v) = −1[v < ℓ], b = 1

satisfies

X

h(ℓ, b, v) = c − ℓ.

b,v

Proof. The forbidden values 0, . . . , 2m−1 − 1 are exactly the counts below weak majority. The signedpath identity follows because precisely ℓ strings v ∈ {0, 1}m represent integers below ℓ. ■ Theorem 5.34 (Two actions and fair coins still hit the wall) 45 . Suppose A = {a, b} and define the signed score gap on a bucket under I by GI (s) :=

X

 P (t) U (a, t) − U (b, t) .

t:tI =sI

Then I is decisive if and only if GI (s) ̸= 0 for every state s. Under the compact dyadic product encoding with exactly two actions: 1. Decisiveness-Check is co(NPPP )-complete; 2. Some-Observation-Decisiveness-Check is coC= P-complete; and

DC163

DC154, DC158-159

3. Within-Budget-Decisive-Set is NP(NP

PP

)

-complete.

The lower bounds use an independent uniform distribution on a full product. The first two use Boolean coordinates. The minimum reduction uses coordinate domains of size at most four. For I = ∅, the proposed-input problem specializes to coC= P-completeness. In query language, item 1 asks whether every bucket avoids a tie, item 2 asks whether some bucket avoids a tie, and item 3 first chooses an interface and then asks whether every resulting bucket avoids a tie. Encoding assignments through the input budget. For the within-budget lower bound, turn each majority threshold into the nonzero tests of Lemma 5.33. Write u = (x, ℓ) for the universal bits together with the threshold index, and pad u and the existential assignment z to a common length N ≥ 1. Each candidate input qj,b has four values: a sign bit rj,b and a bit ξj,b of the observation. Selecting one input from each pair (qj,0 , qj,1 ) records zj = b; its observed ξ bits specify u. Hidden coordinates hold another assignment z ′ and a signed path p. Set the two utilities to 1 + d and 1 − d, where d is the signed path value multiplied by the signs selected by z ′ . If an interface misses both inputs of any pair, the hidden sign takes opposite values equally often, cancelling the score gap. That observation ties. Selecting hidden coordinates cannot repair the missing sign. A decisive interface with budget N must therefore select exactly one input from each of the N pairs. For such an interface, every term with z ′ ̸= z cancels at a hidden sign from its first mismatch. The terms with z ′ = z survive. Their gap is a nonzero sign and a positive common factor times g(w, z, u), the signed count from Equation (5). With the threshold construction, this count is cz,x − ℓ, where cz,x counts satisfying assignments of the original ny -bit block. Every observation avoids a tie exactly when every original count reaches its majority threshold. Figure 7 shows these cancellations; the supplement gives the exact factor, circuit sizes, and complete proof. Dropping ties and stripping the problem down to two actions on independent, uniform coin flips does not tame the within-budget audit: choosing PP inputs that avoid every conditional tie stays NP(NP ) -complete. PP

Remark 5.35 (Why the nested class is not simplified). No collapse of NP(NP ) to NPPP is known. The closure facts used above (PP closure under complement and non-adaptive polynomial truth-table reductions, which batch all oracle queries upfront rather than adapting later queries to earlier replies) combine the counting tests inside one fixed oracle transcript. They do not absorb an adaptive outer NP oracle around an NPPP predicate. The theorem therefore states the exact complete class without assuming that the displayed nesting is strict (Torán 1991; Wagner 1986). Since GapP is closed under products, g ̸= 0 is equivalent to g 2 > 0, so coC= P ⊆ PP; PP complement closure also places C= P in PP. The action-count boundary therefore remains only for the some-observation query: two actions give coC= P, whereas three actions give NPPP . Equality of those two classes would imply NPPP = PP. Which distribution restrictions already preserve hardness. The proposed-input, someobservation, and two-action within-budget reductions use independent uniform coordinates. These

Choose one input per bit

Which terms survive?

qj,1 chosen: zj = 1

z′ = z

signed count g(w, z, u)

omit both inputs: hidden signs cancel GI

z ′ ̸= z

hidden sign cancels

qj,0 (rj,0 , ξj,0 )

Two actions: tie or no tie

U (a) = 1 + d, U (b) = 1 − d GI = Cχ(cz,x − ℓ) C > 0, χ ∈ {−1, 1}

all ℓ < 2ny −1 avoid zero ⇐⇒ cz,x ≥ 2ny −1

budget N forces one of each pair

Figure 7: The two-action selector for Theorem 5.34, item 3. Left: each four-valued input carries a sign and an observation bit; omitting an entire pair leaves a cancelling hidden sign, so the budget chooses one input per pair. Middle: hidden assignments inconsistent with that choice cancel; the chosen assignment contributes its signed count. Right: the two action scores tie exactly when that count is zero. Testing every threshold index excludes every count below weak majority. All coordinates are independent and uniform. independent distributions have an edgeless Bayesian network (moral treewidth zero, with no edges between variables), so the hardness survives a stronger restriction than the polytree value-of-information lower bound of Krause and Guestrin (Krause and Guestrin 2009). The separate three-action construction supplies a polynomial-size circuit for its positive dyadic distribution and product completion; it is retained with the horizon-two proof in the supplement’s Three-Action Carrier for Horizon-Two Inheritance. The two-action construction already matches the one-step upper bounds. The ΠP2 observationcoverage reduction still uses an arbitrary compact support circuit. Whether that result survives a polytree or fixed-treewidth bound on the supplied distribution remains open. This restriction concerns the representation of P , independently of how U is checked.46

5.6

Approximation Does Not Rescue Compact Audits

What if we settle for keeping a few extra sensors rather than finding the exact minimum set of inputs that matter? Every original response must still survive: approximation relaxes how many inputs we keep, never the decisions they recover. On explicit tables, that trade works: greedy hitting set tracks the smallest preserving interface within a tight logarithmic factor. On compact Boolean products, approximation fails completely: no polynomial algorithm guarantees a better worst-case ratio than returning every input unless P = NP. Without structure, “just keep everything” is essentially unbeatable in polynomial time: Theorem 5.38 below formalizes the “less is harder than more” barrier and motivates the audit discipline in Section 4.4. Formally, a factor-ρ approximation is a polynomial-time algorithm for the stated promised family that returns an actual interface satisfying the preservation or decisiveness contract and whose size

DC57, OU8-11, OU36-37, EH2-10

is at most ρ times the optimum. The promise includes feasibility and a positive optimum where a multiplicative ratio is used. Probabilistic sufficient reasons provide a neighboring local theory with sharp algorithmic and inapproximability results (Arenas et al 2025; Izza et al 2022; Kozachinskiy 2023). Here one projection must preserve the complete optimizer globally. The sufficiency indicator need not have diminishing returns (submodularity): on two-bit parity, adding the second bit helps only after the first has been selected. Submodular guarantees therefore need an additional hypothesis (Golovin and Krause 2011; Krause and Guestrin 2009). On listed tables, the number of conflicting row pairs distinguished by the retained inputs has diminishing returns, supplying that hypothesis. 5.6.1

Compact Boolean Products: A One-to-p Gap

The next family always needs at least one input. This gives a meaningful approximation ratio even when the earlier construction in Theorem 5.5 can have optimum zero. Definition 5.36 (Paired Tautology Family). Let φ be a Boolean formula on n ≥ 1 variables. A state is (g, x, y) ∈ {0, 1} × {0, 1}n × {0, 1}n , so the representation has p = 2n + 1 Boolean coordinates. There are two actions, accept and reject. Define Fφ (g, x, y) := 1[g = 1] 1[φ(x) = 1 ∨ x = y] , and put U (accept, g, x, y) = Fφ (g, x, y),

U (reject, g, x, y) = 0.

The utility circuit has size polynomial in |φ| + n and takes only the values zero and one. In particular, the gate indicator multiplies both branches of the OR: Fφ (0, x, y) = 0 for every x, y. Proposition 5.37 (One input or all of them) 47 . On the paired tautology family,  1, φ is a tautology, OPT(φ) = p = 2n + 1, p, φ is not a tautology, where OPT is the minimum size of a sufficient coordinate set. In particular, every instance in the family has OPT ≥ 1. Proof. If φ is a tautology, Fφ = g, so the gate alone is necessary and sufficient. Otherwise fix a with φ(a) = 0. The states (0, a, a), (1, a, a) show the gate matters. For each i, (1, a, a⊕i ) ties (where a⊕i flips bit i of a), while (1, a⊕i , a⊕i ) and (1, a, a) strictly prefer accept. These pairs witness relevance of xi and yi , respectively. All p coordinates are therefore necessary. ■ Theorem 5.38 (Nothing beats “just keep everything”) 48 . On the paired tautology family, returning all p coordinates is a polynomial-time factor-p approximation. Unless P = NP, no polynomial-time

PBA1-7

PBA1-7

algorithm has a guarantee ρ(p) < p on all sufficiently large odd p. Thus this nonzero-optimum family has a gap from 1 to p, and no guarantee strictly below p holds uniformly on the family unless P = NP. Proof. Returning the full set has ratio at most p because OPT ≥ 1. A ratio ρ(p) < p returns fewer than p inputs on tautologies and must return all p otherwise, deciding Tautology. Padding with unused formula variables reaches every sufficiently large odd p in polynomial time. ■ Corollary 5.39 (The cliff survives in encoded length) 49 . Let Λ be the total encoded length of a compact minimum-sufficiency instance. Unless P = NP, no polynomial-time algorithm has approximation ratio O(Λ1−ε ) for any constant ε > 0. More generally, no such algorithm has ratio o(Λ/ log Λ). Proof sketch. Bounded-occurrence formulas keep the gate-and-wire encoding nearly linear in the coordinate count. The one-to-all gap then gives the stated encoded-length lower bound. Full derivation in the supplement’s Approximation Transfers. Without structural metadata, paying storage to keep every input is therefore unbeatable up to worst-case polynomial-time approximation. 5.6.2

Within-Budget Decisiveness Has the Same Worst-Case Gap

The construction uses cancellation rather than relevance. Let φ be a Boolean formula on n ≥ 1 variables, put p = n + 1, and use the uniform product on states (g, x) ∈ {0, 1} × {0, 1}n . Define  (−1)g M, φ(x) = 1, P n+1 g+ i xi M =2 , χ(g, x) = (−1) , dφ (g, x) = χ(g, x), φ(x) = 0. For two actions a, b, set U (a) = M + dφ and U (b) = M − dφ . These utilities are nonnegative integers with polynomial bit length. Theorem 5.40 (Averaging hits the same “keep everything” wall) 50 . On the family above,  1, φ is satisfiable, OPTdec (φ) = p, φ is unsatisfiable. Consequently returning all coordinates is a factor-p approximation, while, unless P = NP, no polynomial-time algorithm has guarantee ρ(p) < p on all sufficiently large p. If Λ is the total compact input length, the same assumption rules out every ratio o(Λ/ log Λ) and so every O(Λ1−ε ) for fixed ε > 0. The lower bound already holds with two actions and an independent uniform distribution on Boolean coordinates. Proof sketch. A satisfying assignment makes the gate singleton decisive. Otherwise parity cancellation makes every proper interface tie; bounded-occurrence formulas transfer this gap to encoded length. Full proof in the supplement’s Approximation Transfers.

PBA1-7

DC160-161

5.6.3

Explicit Listed Tables: A Logarithmic Guarantee

For a listed representation and two states with different optimizer labels, define the discernibility set D(s, t) := {i : πi (s) ̸= πi (t)},

D̸= := {D(s, t) : Opt(s) ̸= Opt(t)}.
