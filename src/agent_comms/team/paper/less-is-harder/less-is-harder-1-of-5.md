# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 1 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Less Is Harder Than More: Proving Unnecessary Complexity Tristan Simas McGill University tristan.simas@mail.mcgill.ca

## Abstract

Calling a sensor, feature, or API field “unnecessary complexity” claims it does not matter: removing it never collapses admitted states with different complete optimal-action sets, including ties. Saying an input matters takes one conflicting pair; saying it does not requires certifying every admitted state. Admitting every combination yields one smallest preserving set. Even then, checking one deletion on a circuit-defined Boolean product is coNP-complete, already with two actions and two optimal-action sets. Missing combinations restore alternative preserving sets, making withinbudget selection ΣP2 -complete; requiring positive probability for every declared reading makes certification ΠP2 -complete. Averaging hidden states can pick one conditional winner while flipping PP original decisions; finding a decisive set within budget is NP(NP ) -complete even with two actions and independent uniform inputs. Explicit tables admit logarithmic approximation, whereas compact Boolean products admit no polynomial-time o(Λ/ log Λ) approximation in encoded length Λ, unless P = NP. Explicit structure (decompositions, bounded width, or symmetry) turns exponential audits into polynomial receipts; finding and validating it is separate work. On a frozen digit classifier, 11 blocks are enough on held-out rows while 15 matter on the full product (4 pairs refute the smaller claim); across 7 classic control benchmarks, the empty interface is decisive yet flips 25%–100% of optimal decisions. Without structure or full enumeration, claiming an input does not matter is guesswork.

Introduction

Engineering and AI folklore often treats “unnecessary complexity” as an intuition that needs no proof: “keep it simple,” “prune it,” “you aren’t going to need it.” Intuition is a fine place to start, yet saying a sensor, model feature, or API field doesn’t matter carries an asymmetric proof burden. Saying an input matters asks for one concrete witness: two admitted states that agree everywhere else yet require different responses. Saying that same input doesn’t matter makes a universal claim across every state the system admits. Removing it must never collapse two states that need different answers, now or in future steps. Take a delivery form that records an address and whether a signature is required. Dropping the signature field makes two otherwise identical orders look the same, even though one requires a handover

and the other permits leaving the parcel. No rule reading only the address can recover both instructions. Both claims owe receipts: say “this field matters” and produce the pair it separates; say “it doesn’t matter” and produce a certificate covering every admitted state. We study removing an input channel altogether, not changing a value entered into it. Unused is easy; unnecessary is a universal theorem. If a private parameter is never read, one line of inspection settles its deletion. Once an input enters a system’s computation, claiming “it doesn’t matter” demands a whole-domain proof. Passing tests certify that claim only for the calls that ran. A feature ablation on a frozen model can match every benchmark row and still break on another input admitted by the deployment schema. Removing inputs collapses states that the remaining inputs can no longer tell apart. If any two collapsed states require different responses, the claim of unnecessary complexity is false. A successful deletion and a failed one. Consider two Boolean hazard sensors, x1 and x2 , and three actions: brake, steer, and continue. Give the four hazard configurations equal probability. Figure 1 shows what deleting x2 loses. Six additional diagnostic sensors affect none of the controller’s scores; those six can be removed without changing any required action.

Both sensors

Keep only x1

Average hidden scores

00: brake

x1 = 0: same observation brake ̸= steer

brake unique choice

x1 = 1: same observation continue in both states

continue unique choice

The original actions cannot both be recovered.

A choice is still possible.

01: steer delete x2

10: continue 11: continue

Figure 1: A definite choice can still lose a required answer. Deleting x2 merges 00 (brake) with 01 (steer). No choice based on x1 alone can recover both original decisions. Averaging selects brake for this group and continue for the other: every reading still yields a unique conditional choice, yet the original actions cannot both be recovered. We call recovery of the complete original optimal-action set preservation, including every action tied for the highest score. Averaging over hidden inputs asks a different question. Each observation of x1 gives a unique conditional choice, a property we call decisiveness. Throughout, write Opt(s) for the complete optimal-action set at state s, including ties; an interface is the set of retained inputs, and a bucket (a group of identical-looking states; formally, a fiber ) is the set of states producing the same retained observation. For hazard configurations 00, 01, 10, and 11, the score (utility) vectors in the order brake, steer, continue are (4, 0, 0), (0, 2, 0), (0, 0, 4), (0, 0, 4). Averaging over the hidden x2 gives (2, 1, 0) when x1 = 0

and (0, 0, 4) when x1 = 1. Thus retiring x2 changes the decision at 01, an event of probability 1/4. The eight-sensor controller will remain our running example; its full distribution is uniform. Averaging over all four hazard states gives (1, 1/2, 2). Even the empty interface is therefore decisive, while preservation still needs both hazard sensors. The controller’s scores already explain why the six diagnostic sensors can be omitted: every score is determined by the two hazard readings. Each hazard sensor also has a witness for keeping it. With the second reading fixed at zero, changing the first changes brake to continue. With the first fixed at zero, changing the second changes brake to steer. Thus the score formula establishes that the two readings are enough, and the conflicting pairs establish that neither can be removed. The reasons cover every diagnostic setting; they do not depend on how many example readings we test. From passing tests to checking all admitted inputs. The same question arises for a frozen digit classifier with sixteen image blocks, each taking one of four values. On its 510 distinct held-out inputs, the smallest preserving interface keeps eleven blocks; if the API admits all 416 ≈ 4.29 × 109 combinations, the minimum is fifteen (Figure 2). The four added blocks each have a pair of inputs that exposes the failed deletion. The classifier is unchanged: the second claim covers more inputs. Its decision-tree structure makes the larger audit possible without visiting all 416 inputs. Its leaves cover the product with boxes of allowed input values, each carrying one prediction. Two boxes with different predictions refute a deletion if their allowed values overlap on every retained input: choose agreeing values there, and the two states become indistinguishable. Checking the leaf boxes therefore settles the whole-domain claim. Some product inputs are implausible handwriting, yet narrowing the contract to a non-product set of plausible inputs does not buy a free pass: dropping product closure pushes within-budget certification up from coNP to ΣP2 -complete (Theorem 5.7) unless that restricted domain carries its own checkable structure. Section 4.4.2 gives the model and complete audit. The same gap between decisiveness and preservation appears on standard control tasks. While the digit tree demonstrates symbolic whole-domain certification at four-billion-state scale, seven classic control benchmarks (Section 6.2) provide exact rational ground truth across all 2n interfaces: even the weakest sanity check of asking for one conditional winner after averaging leaves the empty interface decisive on all seven benchmarks while silently flipping 25% to 100% of optimal decisions. Keeping all state-identifying inputs preserves the original optimal-action set without search. Certifying a deletion instead requires ruling out every admitted pair of states that the retained inputs collapse to the same observation. The declared state domain changes the entire audit. Suppose the controller is admitted only at hazard settings 00 and 11. Either hazard sensor distinguishes brake from continue, so either can be kept alone. Admitting the mixed settings makes both sensors mandatory, while the six diagnostic sensors still affect no score. On a complete product (where every combination of input values is admitted), there is always one smallest preserving interface: exactly the inputs that matter, those whose change can alter Opt. Missing combinations break that uniqueness: two inputs can carry the same distinction so neither flips alone, yet dropping both still loses what matters. Building the required response directly from the retained inputs proves why those inputs are enough. That construction does not guarantee minimality, and it must still compute the task’s required response.

Complete 416 product 15 retained blocks

Held-out state domain 11 retained blocks

black = retained 

0 x= 0

black = retained  0  7→ 6 0

  x′ =  0

 0  7→ 2 0

Figure 2: Same classifier, different certificate scope. Eleven blocks are enough on the held-out inputs; fifteen are necessary on all admitted combinations. The two arrays disagree only in the top-left block, which the eleven-block interface omits, but receive different predictions. They refute that deletion on the product. Grid labels number blocks from one to sixteen; array entries are quantized input values. What it buys is an explicit dependence certificate, instead of forcing a later auditor to reverse-engineer dependence from an opaque evaluator. That reverse-engineering bill depends sharply on how the model is handed to the auditor. An explicit table lists every state; a compact circuit evaluates any one state quickly without listing the rest. Theorem 5.5 shows that checking even a single input’s deletion from a Boolean-product circuit is already coNP-complete, with just two actions. Missing combinations restore the choice among preserving interfaces: Theorem 5.7 proves that finding one within a bit budget under circuit-defined restricted states is ΣP2 -complete (choose inputs, then check every state pair). Fast evaluation buys no fast audit. These worst-case bounds do not claim real models are always intractable; they establish the converse, that fast forward evaluation alone cannot be why a deletion audit works. Whenever an audit succeeds in practice (as with the digit tree’s leaf boxes), it succeeds because explicit structure was retained. Nor does relaxing exactness escape the wall: any additive regret tolerance strictly below the narrowest nonzero utility gap leaves every preservation verdict and hardness bound unchanged (Corollary 2.16), while bounding expected regret across hidden states still requires summing over exponentially many configurations and can silently flip rare high-stakes states. At bottom, this paper prices what it costs to know what matters under different system contracts, and separates self-inflicted cost from unavoidable cost. Throwing away structure at build time, mistaking held-out accuracy for whole-domain proof, or weakening preservation to conditional averaging makes knowing what matters prohibitively expensive when it did not have to be. When missing combinations (ΣP2 ), declared unreachable readings (ΠP2 ), or multistep belief coupling (PSPACE) genuinely force that bill, keeping an input costs storage, bandwidth, or sensors while proving it doesn’t matter

costs an intractable proof where even approximation fails. Forwarding an extra field or wiring another sensor owes no whole-domain proof, yet never shows that the extra input was needed. Section 7.2 draws out that asymmetry once the full complexity map is in place. Reading route. Explicit structure turns “it doesn’t matter” from guesswork into a checkable receipt. Sections 2 and 3 formalize preservation and the input encodings; Section 4 develops constructive certificates (decompositions, bounded width, coordinate symmetry, and the classifier’s leaf boxes) and assembles them into a concrete audit in Section 4.4. Section 5 proves what happens without that structure: Table 2 maps the four central questions, Section 5.2 sets out the support and conditional-score contracts, and Theorems 5.7, 5.28, and 5.34 establish the principal classifications. Section 6 extends the audit to future decisions and audits seven classic control benchmarks (Section 6.2), keeping a fixed retained input set across stages (adaptive sensor selection is a different problem). Section 7 collects the full complexity map (Table 6), Section 8 compares this global coordinate audit with local explanations, subcircuit selection, value of information, and planning complexity, and Section 9 separates the Lean-checked finite cores (cited via compact proof-handle footnotes) from the manuscript’s complexity proofs. All completeness claims use polynomial-time many-one reductions; the supplement gives the longest derivations under Fixed-block normalization, Within-Budget Decisiveness Under Conditional Scores, Product completion, and Full Proofs for the Multistep Stochastic Classification.

Formal Setup and the Optimizer Quotient

The hazard controller gives the basic test: states that look the same after deletion must retain the same complete set of best actions, including ties. A sensor records one input coordinate; a state records all their values; utility gives the score of each action. The definitions below make this test precise for finite systems.

2.1

Decision Problems with Named Inputs

Start with all combinations of input values. A second representation will allow some combinations to be absent. Definition 2.1 (Decision Problem). A decision problem with product-coordinate structure is a tuple D = (A, X1 , . . . , Xn , U ) with finite nonempty action set A, finite nonempty coordinate spaces Xi , state space S = X1 × · · · × Xn , and utility U : A × S → Q. Rational or dyadic (power-of-two denominator) utilities permit exact encoded comparisons. Definition 2.2 (Finite Coordinate Representation). A finite coordinate representation (formally, a finite coordinate presentation) consists of a finite nonempty state set S, finite coordinate spaces X1 , . . . , Xn , coordinate maps πi : S → Xi , a finite nonempty action set A, and a utility function U : A × S → Q. A product-coordinate decision problem is the special case S = X1 × · · · × Xn with the standard projections.

Only products guarantee that replacing one coordinate yields another state. Checking whether agreeing states require the same response also works on listed rows with missing combinations, as does the set-cover reduction in Section 5.6. Definition 2.3 (Projection). For s ∈ S and I ⊆ {1, . . . , n}, the projection of s onto I is sI = (πi (s))i∈I . For I = ∅, this is the unique empty tuple, so all states belong to one bucket. Definition 2.4 (Optimizer Map). For s ∈ S, the optimal-action set is Opt(s) = arg max U (a, s). a∈A

2.2

Recovering Responses from Retained Inputs

For a frozen classifier, the required response is its prediction. For a controller, it may be a set of tied best actions. A finite function F : S → O is included by taking A = O and U (a, s) = 1[a = F (s)]: then Opt(s) = {F (s)}. The encoding still determines the cost of checking preservation. Group states by the response they require. The resulting groups record just enough information to recover that response; the formal name is the optimizer quotient. Definition 2.5 (Optimizer Quotient). States s, s′ ∈ S are optimizer-equivalent when Opt(s) = Opt(s′ ). Writing this equivalence as s ≡Opt s′ , the optimizer quotient is QD = S/≡Opt , with quotient map qOpt : S → QD . Write π(s) for what remains visible and h for a rule that recovers the required response from it. Recovery means h(π(s)) = Opt(s) at every state. This recovery criterion also holds for real utilities. The kernel ker(π) records the state pairs that look identical through π, and the theorem says none of them may require different responses. Representation π1 is finer than π2 when π2 can be recovered from π1 (formally, π2 factors through π1 ). Theorem 2.6 (Don’t merge states that disagree) 1 . For every map π : S → Q, ∃ h : Q → 2A \ {∅}, Opt = h ◦ π



⇐⇒

ker(π) ⊆ ≡Opt .

Beyond that, QD is in natural one-to-one correspondence with range(Opt). If π is onto (surjective) and satisfies the equivalent conditions above, there is a unique map u : Q → QD with qOpt = u ◦ π. Consequently, QD is the unique coarsest exact abstraction (merging as many states as any exact abstraction can), up to renaming of classes. Proof. If Opt can be read off from π, any two states with the same π-reading must have the same optimal actions. In the other direction, when equal π-readings force equal optimal actions, setting h(π(s)) := Opt(s) is well defined and can be extended arbitrarily outside range(π). Sending each class

Lean: UB1, QT5-7 (indexed in the supplement’s claim ledger)

[s]Opt in QD to Opt(s) is a one-to-one map onto range(Opt). When π is onto, u(π(s)) = [s]Opt is the unique map collapsing π-readings into QD . ■ Thus a retained observation may merge states only when they require the same response: the optimizer quotient discards every distinction that never changes the best action, and no exact summary can discard more. The brake/steer pair fails exactly this test. The audits below check this exactrecovery test without constructing all response groups. Remark 2.7 (Why ties cannot be dropped). Asking only for one optimal action (a selector g(π(s)) ∈ Opt(s)) rather than the complete tied set Opt(s) breaks three foundations at once. First, Theorem 2.6’s unique coarsest abstraction disappears: on three states with Opt(ℓ) = {a}, Opt(m) = {a, b}, and Opt(r) = {b}, merging {ℓ, m} supports a and merging {m, r} supports b, but their common coarsening merges ℓ and r, which share no optimal action (proved in the Supplement).2 Second, product closure fails: on {0, 1}2 with Opt(0, 0) = {a}, Opt(1, 1) = {b}, and Opt(0, 1) = Opt(1, 0) = {a, b}, both {1} and {2} support an optimal selector while their intersection ∅ does not, destroying the unique smallest sufficient interface of Proposition 2.12. Third, any deterministic pick from a tie breaks action-relabeling symmetry and silently breaks any downstream secondary objective, cost preference, or safety constraint that later selects b over a. If a tie-breaking rule is fixed in advance, it simply defines a new single-valued response whose exact quotient is Theorem 2.6 again.3

2.3

Sufficiency and Relevance

Keeping both hazard sensors preserves the controller’s actions. Keeping only the first merges the brake and steer states, so it is insufficient. Definition 2.8 (Sufficient Coordinate Set). A coordinate set I ⊆ {1, . . . , n} is sufficient when sI = s′I

=⇒

Opt(s) = Opt(s′ )

(s, s′ ∈ S).

A sufficient interface captures everything that matters: no two admitted states agreeing on it require different optimal-action sets. For this static target, we use sufficient and preserving interchangeably; later stochastic contracts qualify preservation explicitly. The empty set is enough exactly when Opt is constant. A conflicting pair agreeing on I witnesses insufficiency.4 By Theorem 2.6, I is sufficient if and only if Opt = hI ◦ πI for some hI assigning each realized observation its common optimizer.5 Definition 2.9 (Minimal Sufficient Set). A sufficient set is minimal when none of its proper subsets is sufficient. Can two sufficient input sets be replaced by just the inputs they share? If this always works, intersecting all sufficient sets leaves one smallest set. The next lemma records that shortcut; admitting every combination of input values (product closure) will justify it.

KP5-9

KP10-13

DP6-7

UB2

Lemma 2.10 (Closure leaves one smallest set) 6 . Let C be a finite coordinate set and let ∅ ̸= F ⊆ P(C) be a nonempty family of subsets of C. If I, J ∈ F implies I ∩ J ∈ F, then IF :=

\

I

I∈F

belongs to F and is its unique least member. Consequently, for every budget k, ∃I ∈ F : |I| ≤ k

⇐⇒

|IF | ≤ k.

Proof. Because F is finite and closed under pairwise intersection, intersecting all of its members yields a set IF that still belongs to F. Every member of F contains IF , making IF the unique smallest member; so some member has size at most k if and only if |IF | ≤ k. ■ Definition 2.11 (Relevant Coordinate). Coordinate i is relevant when ∃s, s′ ∈ S :

  ∀j ̸= i, sj = s′j ∧ Opt(s) ̸= Opt(s′ ).

Coordinate i matters when flipping i alone can change the optimal-action set Opt(s); otherwise, no admitted change to i alone ever changes what is optimal. In the opening controller, each hazard sensor has its own conflicting pair, whereas none of the diagnostic sensors does. When all combinations are admitted, keeping exactly the inputs that matter is both necessary and sufficient. The next statement allows any response specified by an equivalence relation. Proposition 2.12 (On products, keep exactly what matters) 7 . Let S = X1 × · · · × Xn , and let ≡ be any equivalence relation on S. Call I sufficient when sI = s′I implies s ≡ s′ , and call coordinate i relevant when some s, s′ agree outside i and satisfy s ̸≡ s′ . The sufficient sets are closed under finite intersection. The relevant-coordinate set is sufficient and is the unique inclusion-minimal sufficient set. Equivalently, a coordinate set is sufficient exactly when it contains every relevant coordinate. Proof. Let I and J be sufficient, and suppose s and s′ agree on I ∩J. Form the mixed state t that takes its I-coordinates from s and all other coordinates from s′ (valid because the state space is a product). Because t agrees with s on I and with s′ on J, sufficiency of I and J gives Opt(s) = Opt(t) = Opt(s′ ). Thus sufficient sets are closed under intersection and have a unique smallest member K. Every sufficient set must include every relevant input, because dropping a relevant input puts its conflicting witness pair into the same bucket. In the other direction, if some i ∈ K were irrelevant, any two states agreeing on K \ {i} could be matched by changing coordinate i in the first state to match the second: irrelevance leaves the optimal actions unchanged, and the modified state now agrees with the second state on all of K. That would make K \ {i} sufficient, contradicting that K is smallest. So K is exactly the set of relevant inputs. ■ For equality of Opt, this gives Definitions 2.8 and 2.11. Uniqueness does not make the relevance audit cheap: compact inputs can describe exponentially many candidate witnesses.

IC1-4

EF1

Corollary 2.13 (Keeping everything needs no search) 8 . For a product-coordinate decision problem, let R be the set of relevant coordinates. Then {I : I is sufficient} = {I : R ⊆ I ⊆ {1, . . . , n}}. Thus the full interface {1, . . . , n} is sufficient without search, while R is the unique least sufficient interface. Proof. Apply Proposition 2.12: sufficiency is equivalent to containing R. ■ Remark 2.14 (Listed States and Product Closure) 9 . Suppose the only allowed states are (0, 0) and (1, 1), with different optimizer sets. Neither coordinate can flip alone inside the allowed domain, so neither is relevant by Definition 2.11, yet dropping both loses what matters. Either coordinate alone distinguishes the two states, so {1} and {2} are incomparable minimal sufficient sets. The missing mixed states prevent the splice in Proposition 2.12. This models a log of two co-occurring settings; it is also the set-cover instance with one universe element and two duplicate sets.

Only the two listed states

All four combinations admitted

Either input distinguishes the two actions.

The first input is now necessary.

00: {a}

10 absent

01 absent

admit the mixed states

11: {b}

Minimal sufficient sets: {1} and {2}

00: {a}

01: {a}

conflict

conflict

10: {b}

11: {b}

same x2 = 0

same x2 = 1

Keeping only x2 fails; keeping x1 suffices.

Figure 3: Missing combinations can hide a coordinate’s relevance. On the left, either input distinguishes the two listed states. On the right, the newly admitted states have thick borders. Each outlined column groups states agreeing on x2 but requiring different actions. The unique smallest sufficient set is now {1}.

Changing a setting is not removing a channel. Replacing one setting need not make an input removable. If F (1) = F (3) = A and F (2) = B ̸= A, replacing three by one preserves the response, but discarding the count does not. Encoding the count by one mandatory step and two optional Boolean steps (count = 1 + x1 + x2 ) gives responses A, B, B, A at 00, 10, 01, 11: each Boolean input is relevant even though 00 and 11 agree. Budgets count the inputs in the supplied encoding.

EF1

DQ86

On a product, fixing omitted inputs to defaults preserves F exactly when the retained inputs determine it: states agreeing on those inputs have the same reset tuple, and every state agrees with its own reset. Supplement S2 gives the expanded illustration and criteria.10

2.4

Allowed Outputs

For allowed-output (formally, admissible) sets Adm(s), write s ≡Adm s′ if and only if Adm(s) = Adm(s′ ). An empty acceptable set may specify failure. Proposition 2.15 (Any finite spec fits this model) 11 . Let the output set O be finite. For every allowed-output specification Adm : S → P(O), there is a decision problem whose optimizer quotient satisfies s ≡Opt s′ ⇐⇒ Adm(s) = Adm(s′ ). Proof. Use the set of all subsets of O as the action space (P(O)) and make Adm(s) uniquely optimal at s. Then Opt(s) = {Adm(s)}. ■ This construction can require 2|O| actions and need not preserve encoded size. Unlike comparison across families of decision problems (Blackwell 1953; Howard 1966; Raiffa and Schlaifer 1961; Savage 1954), we fix one response. For an additive utility tolerance ε ≥ 0 (Abel et al 2016), the allowed-output set is   Admε (s) :=

a ∈ A : U (a, s) ≥ max U (b, s) − ε . b∈A

Write γ(U ) for the least positive regret (shortfall from the best utility):  γ(U ) := min max U (b, s) − U (a, s) > 0 : a ∈ A, s ∈ S , b∈A

with γ(U ) = +∞ when the set is empty. Thus γ(U ) is the smallest mistake that actually hurts: the narrowest nonzero gap between a best action and a runner-up anywhere in the domain, so any tolerance strictly below γ(U ) admits no new action. Corollary 2.16 (Close enough changes nothing) 12 . For every 0 ≤ ε < γ(U ) and every state s, Admε (s) = Opt(s). Consequently the preservation verdicts are identical throughout this interval whether we check a proposed input set, seek a set within a budget, or ask whether one realized observation has a constant response. Proof. Optimal actions have regret zero; all others have regret at least γ(U ). Below that threshold the two maps agree at every state, so do all three preservation queries. ■ Supplement S3 gives the breakpoint, stability-radius, and tolerance-existence results beyond this fixed positive-gap interval. Relaxing single-state tolerance to a bound on expected regret across hidden states trades a worst-case pair check for an exponential weighted sum over each bucket (Section 5.5) and still allows rare states to flip silently.

IS1-8

QT8-9

EF11

Decisiveness tests uniqueness after scores are aggregated on a bucket. Requiring a conditional ε-allowed set to have a single winner needs a separate margin for every induced bucket and never gets easier (and can get stricter) as the tolerance grows.

Fast Evaluation Buys No Fast Audit

The eight-sensor controller has 28 possible readings. An explicit table lists every reading and its action scores; a compact circuit computes those scores on demand without listing the table. With n Boolean sensors, the table has 2n rows while the circuit stays short. Scanning an explicit table and auditing a compact circuit therefore measure work against exponentially different input lengths. A logged table of observed readings can also omit input combinations altogether. The encodings below specify what the auditor receives and how its size is measured. With query access, the auditor pays for calls to an evaluator. Compact product encoding. An instance gives a polynomial-length list of actions, the coordinatedomain sizes in binary, and a Boolean circuit CU evaluating U (a, s). Arithmetic displays abbreviate polynomial-size bit-circuit implementations; their encoded size includes that implementation. Each coordinate domain is the standard indexed set Xi = [|Xi |] = {0, . . . , |Xi | − 1}; its values are not listed separately. The circuit CU outputs dyadic rationals of polynomial bitlength (equivalently, signed integer numerators over a common power-of-two denominator), so single-state utility comparisons are decidable in polynomial time. Writing enc(A) for the bitlength of the explicit action list, the input length is X L = enc(A) + log |Xi | + |CU | + |CP |, i

with the CP term omitted outside the stochastic setting. Stochastic compact encoding. For stochastic instances, the input also supplies a circuit CP evaluating P (s) as a dyadic rational of polynomial bitlength; CP is promised nonnegative and normalized. So the support predicate P (s) > 0 is decidable in polynomial time. Comparing scores summed over an exponentially large bucket instead requires adding and subtracting exponentially many weighted terms (Section 5.5 formalizes these signed counts as GapP functions). Circuit-defined restricted states. Circuits specify the allowed states, coordinate values and utilities without listing them. Each allowed state has one standard polynomial-length identifier, and projections are total and within their declared domains. The domain is nonempty but may omit combinations. These are semantic promises, not conditions checked by the preservation audit. Sequential encodings also fix a unary horizon (written as h symbols so input length scales with move count). Explicit-state encoding. The full utility table over A × S is listed, with input length Lexp = Θ(|A||S|) up to entry bitlength. Polynomial time in this model may be exponential in the number of Boolean coordinates.

Query access. The solver receives oracle access to Opt(s) or to the utility values needed to reconstruct it. Complexity is measured by query count together with any declared per-query evaluation cost. The auditor can evaluate selected states without receiving either the full table or the circuit that computes it. Definition 3.1 (Promise-Problem Convention). A promise problem is a pair (Y, V ), where V is the set of valid encodings and Y ⊆ V is the set of yes-instances. An algorithm need only be correct on V . A many-one reduction from (Y, V ) to (Y ′ , V ′ ) maps every input in V into V ′ and preserves membership in Y . Some compact encodings above are valid only under semantic conditions, such as normalization of CP or standard state identifiers. Completeness for such an input model is relative to Definition 3.1, and every hardness reduction constructs a valid target instance. A model that specifies how malformed inputs are rejected is an ordinary decision language instead. The multistep encoding in Section 6 uses this second convention. Remark 3.2 (Product-Closure Scope). Proposed-input and some-observation queries allow arbitrary finite coordinate representations. Any within-budget upper bound that invokes the unique relevant-coordinate set assumes a product state space; Theorem 5.7 separately classifies within-budget sufficiency on circuit-defined restricted states. The conditional-winner lower bound covers every input combination: its proof adds the missing states while preserving the required score comparisons. The set-cover approximation theorem instead applies to listed rows.

Tractable Special Cases and Structural Bounds

Explicit structure turns a whole-domain deletion audit from an exponential state scan into a polynomial receipt. The opening controller’s six diagnostic sensors affect no score, so a verified score decomposition proves all six don’t matter in one pass without scanning a single reading. Two other structures buy the same shortcut: small interacting variable groups let local checks settle what matters across the whole domain, and coordinate symmetry lets one histogram stand in for every permutation of the same values. An evaluator only answers one state at a time; these certificates settle the entire declared domain at once. The bounded-width check searches for a conflicting pair via a constraint satisfaction problem (CSP). Table 1 lists what each certificate requires and what it buys. Every runtime bound below counts the supplied factor values, decompositions, or orbit representatives. Each check requires valid certificate data; none includes the cost of discovering that structure inside an arbitrary circuit. Section 5.1 proves that recovering such structure from an opaque circuit is intractable, which is precisely why retaining structure at construction time (as in the decision-tree leaves of Section 4.4.2) pays for itself during auditing. These checks certify input sufficiency. Conditional winners and support coverage need their own tests in Section 5.2. For fixed alphabet size, symmetry gives a polynomial-size representative family, as proved below; without such structure, even two actions do not make compact audits tractable (Theorem 5.5).13

DQ51, DQ72, ACT1

Setting

Algorithmic check

Complexity

Explicit-state baseline

compute optimizer sets once, then scan state pairs

O(|S||A| + |S|2 (n + |A|))

State-independent utility

cancel the action-independent state term

O(1) once the displayed decomposition is trusted or independently verified

Rank-m decomposition with invariant omitted factors

compare each omitted coordinate factor with one reference value

O(mn(b − 1)) comparisons, where b = maxi |Xi |

Factored CSP for a violating pair, of width w

dynamic programming on a supplied tree of variable groups (width-w tree decomposition)

O(NCSP bw+1 ) in CSP size NCSP , plus constraint evaluation

Coordinate symmetry with a histogram certificate

O(|R|2 ) optimizer compare one state per histogram (orbit representatives), comparisons over |R| checking which groups can agree on retained inputs orbit representatives

Table 1: Algorithms and certified structural reductions. The first row is an explicit-input baseline; the remaining rows state sufficient structure or certificate data.

4.1

Two Direct Decomposition Checks

If U (a, s) = f (a) + g(s), then Opt(s) = arg max f (a) a∈A

for every state, so the empty coordinate set is sufficient. More generally, suppose a supplied rank-m decomposition has the form U (a, s) =

m X

wr fr (a)

r=1

n Y

gri (si ).

i=1

For a candidate set I, assume every factor gri with i ∈ / I is constant on the declared value domain of coordinate i. Put b := maxi |Xi |. Comparing every listed value with one reference value decides this condition in at most mn(b − 1) factor comparisons. If the check accepts, states agreeing on I give every product term the same value, so their action utilities and optimal-action sets are equal.14 If this check rejects, the displayed rank decomposition does not certify the proposed interface. For example, let S = {0, 1}2 , A = {a, b}, U (a, s) = s2 , and U (b, s) = 1 − s2 . For the proposed set I = {1}, the omitted factor s2 takes both values zero and one, violating constancy. Independently, the states (0, 0) and (0, 1) give an explicit violating pair: they agree on I and have optimizer sets {b} and {a}.

4.2

Bounded Treewidth

To disprove sufficiency, find two states that agree on the retained inputs but have different optimalaction sets. A CSP can search for those two states directly. If its constraints can be arranged in a tree of small overlapping variable groups, each group can be checked locally and its result passed to its

DQ57, DQ74-77

neighbors. A tree decomposition specifies those groups and their links; its width is one less than the largest group size. The algorithm below is exponential in that size, rather than in the total number of inputs. Proposition 4.1 (Small treewidth makes the audit local) 15 . For a candidate set I, form a CSP with two state-copy variables per coordinate, plus any auxiliary variables from a local factor compilation. Its constraints accept exactly the state pairs that agree on I and have different optimal-action sets. The CSP is satisfiable exactly when I is insufficient. If an equivalent factored CSP (equisatisfiable factorization) of size NCSP has maximum domain size b and a supplied width-w tree decomposition, standard dynamic programming decides sufficiency in O(NCSP bw+1 ) time plus constraint evaluation. Proof. The two copies of the variables represent a pair of states, and an accepting assignment is exactly a pair that agrees on I while having different optimal actions, proving I fails. An equivalent factored CSP has the exact same yes/no answer, and dynamic programming on the supplied tree decomposition runs in the stated time (Bessière et al 2013; Bodlaender 1993; Freuder 1990). For fixed w, a decomposition need not be supplied: Bodlaender’s algorithm tests whether the CSP’s variable-interaction (primal) graph has treewidth at most w and returns a decomposition in f (w)NCSP time (Bodlaender 1996). The statement retains the supplied form because the decomposition is also an independently checkable certificate. The input contract includes correctness of the compilation of the violating-pair predicate (for example, a standard construction or a separately checked derivation trace). A tree decomposition by itself certifies only the width of the supplied CSP, not its equivalence to insufficiency. ■ Example 4.2 (A tree-factored diagnostic decision). Let T be a rooted tree of maximum outdegree ∆, with one Boolean state coordinate sv at every node. Each nonroot node carries a local compatibility predicate cv (spar(v) , sv ), and the root carries a unary predicate cr (sr ). Put H(s) := cr (sr ) ∧

^

cv (spar(v) , sv ).

v∈V (T )\{r}

A diagnostic controller has actions accept and reject, with U (accept, s) = 1[H(s)],

U (reject, s) = 12 .

Thus the optimizer is {accept} exactly on globally compatible states and {reject} otherwise. For a proposed coordinate set I, introduce two state copies s, t and Boolean summary variables hv , h′v . The local constraints recursively set hv to the conjunction of cv and the summaries of the children, and do the same for h′v on t. Add sv = tv for v ∈ I and require hr xor h′r . The resulting CSP is satisfiable exactly when two states agree on I and have different optimizer sets. The decomposition is obtained directly from T . For each nonroot v, use the variable group (bag) {spar(v) , tpar(v) , sv , tv , hv , h′v } ∪ {hc , h′c : c is a child of v}, with the smaller root analogue. Every constraint is contained in one bag, and the bags containing

DQ79-81, DQ87

each variable form a connected subtree. So the width is at most 2∆ + 5, the factorized CSP has linear size, and its tree decomposition is constructed in linear time. Proposition 4.1 therefore decides sufficiency in O(|V (T )| 22∆+6 ) time. This construction applies to the displayed tree-factored utility. An arbitrary factored utility may yield an unbounded-width CSP for violating state pairs because the two-copy compilation adds agreement and optimizer-comparison constraints. The applicable parameter is therefore the width of the compiled CSP, which the auditor must construct and check, rather than the width of the original Bayesian network or factor graph. The extra variables in Figure 4 do useful work: they summarize the existing inputs so that small checks can settle the whole-domain claim. Search for a conflicting pair

Summarize the same inputs

state s

r: cr (sr ) hu

u: cu (sr , su )

hv

sI = t I

local summaries root bit h′r

local summaries root bit hr

v: cv (sr , sv )

hr = cr (sr ) ∧ hu ∧ hv One bit records whether this subtree passes. No new sensors. No change to action scores.

state t

hr ̸= h′r

Same retained inputs, different actions?

Pair found: deletion is unsafe

No such pair: deletion is safe

The complete search combines small local checks along the tree. At fixed branching: linear time in tree size, despite exponentially many states.

Figure 4: More structure, cheaper audit. Each summary bit records whether all checks in its subtree pass. Two copies search for states with the same retained inputs but different actions. Finding a pair refutes deletion; exhausting this search without one certifies preservation. For the tree-factored utility in Example 4.2, dynamic programming combines bounded-size bags in linear time at fixed branching, without enumerating all state pairs.

4.3

Coordinate Symmetry and Histogram Certificates
