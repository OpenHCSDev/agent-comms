# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 1 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Less Is Harder Than More: Proving Unnecessary Complexity TRISTAN SIMAS, McGill University, Canada Problem. Calling a sensor, feature, or API field “unnecessary complexity” means claiming it does not matter: removing it never collapses admitted states with different complete optimal-action sets, including ties. That intuition owes a universal proof. Saying an input matters takes one conflicting pair; saying it does not requires certifying every admitted state. Results. Admitting every combination yields one smallest preserving set: the inputs that matter. Even then, checking one deletion on a circuit-defined Boolean product is coNP-complete, already with two actions and at most two optimal-action sets. Missing combinations restore alternative preserving sets, forcing an auditor to choose inputs within budget and check them; requiring positive probability for every declared reading adds a support check. We classify both exactly for circuit-defined Boolean models. Averaging hidden states can pick one conditional winner while silently changing original decisions. Finding a decisive set PP within budget is NP (NP ) -complete even with two actions and independent uniform inputs. Explicit tables admit logarithmic approximation; succinct Boolean products admit no polynomial-time 𝑜 (Λ/log Λ) approximation in encoded length Λ, unless P = NP. Consequence. Explicit structure—decompositions, bounded width, or symmetry—turns exponential audits into polynomial receipts, though finding and validating it is separate work. For a frozen digit classifier, eleven blocks suffice on held-out rows while fifteen matter on the full product; four pairs refute the smaller claim. Without structure, saying an input does not matter is guesswork. Keep the structure that proves what matters. JAIR Associate Editor: JAIR Reference Format: Tristan Simas. 2026. Less Is Harder Than More: Proving Unnecessary Complexity. Journal of Artificial Intelligence Research (September 2026), 50 pages.

Introduction

Engineering and AI folklore often treats “unnecessary complexity” as an intuition that needs no proof: “keep it simple,” “prune it,” “you aren’t going to need it.” Intuition is a fine place to start, yet saying a sensor, model feature, or API field doesn’t matter carries an asymmetric proof burden. Saying an input matters asks for one concrete witness—two admitted states that agree everywhere else yet require different responses. Saying that same input doesn’t matter makes a universal claim across every state the interface admits: removing it must never collapse two states that need different answers, now or in future steps. Take a delivery form that records an address and whether a signature is required. Dropping the signature field makes two otherwise identical orders look the same, even though one requires a handover and the other permits leaving the parcel. No rule reading only the address can recover both instructions. Both claims owe receipts: say “this field matters” and produce the pair it separates; say “it doesn’t matter” and produce a certificate covering every admitted state. We study removing a channel altogether, not changing a value entered into it. Author’s Contact Information: Tristan Simas, McGill University, Montreal, Quebec, Canada, tristan.simas@mail.mcgill.ca. This work is licensed under a Creative Commons Attribution International 4.0 License. © 2026 Copyright held by the owner/author(s). doi:

•

Simas

Unused is easy; unnecessary is a universal theorem. If a private parameter is never read, one line of inspection settles its deletion. Once an input enters a system’s computation, claiming “it doesn’t matter” demands a wholedomain proof. Passing tests certify that claim only for the calls that ran. A feature ablation on a frozen model can match every benchmark row and still break on another input admitted by the deployment schema. Removing inputs collapses states that the remaining inputs can no longer tell apart. If any two collapsed states require different responses, the claim of unnecessary complexity is false. A successful deletion and a failed one. Consider two Boolean hazard sensors, 𝑥 1 and 𝑥 2 , and three actions: brake, steer, and continue. Give the four hazard configurations equal probability. Figure 1 shows what deleting 𝑥 2 loses. Six additional diagnostic sensors affect none of the controller’s scores; those six can be removed without changing any required action.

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

*Fig. 1. A definite choice can still lose a required answer. Deleting 𝑥 2 merges 00 (brake) with 01 (steer). No choice based on 𝑥 1*

alone can recover both original decisions. Averaging selects brake for this group and continue for the other: decisiveness holds, but preservation fails.

We call recovery of the complete original optimal-action set preservation, including every action tied for the highest score. Averaging over hidden inputs asks a different question. Each observation of 𝑥 1 gives a unique conditional choice, a property we call decisiveness. For hazard configurations 00, 01, 10, and 11, the utility vectors in the order brake, steer, continue are (4, 0, 0), (0, 2, 0), (0, 0, 4), (0, 0, 4). Averaging over the hidden 𝑥 2 gives (2, 1, 0) when 𝑥 1 = 0 and (0, 0, 4) when 𝑥 1 = 1. Thus retiring 𝑥 2 changes the decision at 01, an event of probability 1/4. The eight-sensor controller will remain our running example; its full distribution is uniform. Averaging over all four hazard states gives (1, 1/2, 2). Even the empty interface is therefore decisive, while preservation still needs both hazard sensors. The controller’s scores already explain why the six diagnostic sensors can be omitted: every score is determined by the two hazard readings. Each hazard sensor also has a witness for keeping it. With the second reading fixed at zero, changing the first changes brake to continue. With the first fixed at zero, changing the second changes brake to steer. Thus the construction establishes that the two readings suffice, and the conflicting pairs establish that neither can be removed. The reasons cover every diagnostic setting; they do not depend on how many example readings we test.

Proving Unnecessary Complexity

Complete 416 product 15 retained blocks

Held-out state domain 11 retained blocks

•

black = retained © ­0 𝑥 =­0 «0

black = retained ª 0® ® ↦→ 6 0® 1¬

© ­0 «0

­0 𝑥′ =

ª 0® ® ↦→ 2 0® 1¬

*Fig. 2. Same classifier, different certificate scope. Eleven blocks suffice on the held-out inputs; fifteen are necessary on all*

admitted combinations. The two arrays disagree only in the top-left block, which the eleven-block interface omits, but receive different predictions. They refute that deletion on the product. Grid labels number blocks from one to sixteen; array entries are quantized input values.

From passing tests to checking all admitted inputs. The same question arises for a frozen digit classifier with sixteen image blocks, each taking one of four values. On its 510 distinct held-out inputs, the smallest preserving interface keeps eleven blocks; if the API admits all 416 combinations, the minimum is fifteen (Figure 2). The four added blocks each have a pair of inputs that exposes the failed deletion. The classifier is unchanged: the second claim covers more inputs. Its decision-tree structure makes the larger audit possible without visiting all 416 inputs. Its leaves cover the product with boxes of allowed input values, each carrying one prediction. Two boxes with different predictions refute a deletion if their allowed values overlap on every retained input: choose agreeing values there, and the two states become indistinguishable. Checking the leaf boxes therefore settles the whole-domain claim. Section 4.4.2 gives the model and complete audit. Keeping all state-identifying inputs preserves the original optimal-action set without search. Certifying a deletion instead requires ruling out every admitted pair of states that the retained inputs collapse to the same observation. Write Opt(𝑠) for the complete optimal-action set, including ties. An interface is the set of retained inputs; a fiber is the set of states producing the same retained observation. The declared state domain changes the entire audit. Suppose the controller is admitted only at hazard settings 00 and 11. Either hazard sensor distinguishes brake from continue, so either can be kept alone. Admitting the mixed settings makes both sensors mandatory, while the six diagnostic sensors still affect no score. On a complete product—where every combination of input values is admitted—there is always one smallest preserving interface: exactly the inputs that matter, those whose change can alter Opt. Missing combinations break that uniqueness: two inputs can carry the same distinction so neither flips alone, yet dropping both still loses what matters. Building the required response directly from the retained inputs proves why those inputs suffice. That construction does not guarantee minimality, and it must still compute the task’s required response. What it buys

•

Simas

is an explicit dependence certificate, instead of forcing a later auditor to reverse-engineer dependence from an opaque evaluator. That reverse-engineering bill depends sharply on how the model is handed to the auditor. An explicit table lists every state; a compact circuit evaluates any one state quickly without listing the rest. Theorem 6.5 shows that checking even a single input’s deletion from a Boolean-product circuit is already coNP-complete, with just two actions. Missing combinations restore the choice among preserving interfaces: Theorem 6.7 proves that finding one within a bit budget under circuit-defined restricted states is Σ𝑃2 -complete. Fast evaluation buys no fast audit. Keeping an input costs storage, bandwidth, or sensors; proving it doesn’t matter costs reasoning. That asymmetry cuts both ways. Forwarding an extra field, adding another sensor, or—in the same operational spirit—throwing more parameters at an opaque model is cheap in designer reasoning because adding capacity owes no wholedomain proof. Paying that storage bill never proves the extra capacity was necessary. Conversely, deleting an input without structure trades a linear storage cost for an exponential reasoning bill where even approximating the answer is intractable. Neither blind addition nor blind pruning is a substitute for understanding. Structure is what makes the claim checkable in both directions. Explicit structure is what turns “it doesn’t matter” from guesswork into a checkable receipt. Decompositions, coordinate symmetry, and the classifier’s leaf boxes let an auditor settle whole-domain claims without enumerating states. Section 4 develops those constructive certificates first, and Section 4.4 assembles them into a concrete audit returning a preservation certificate, a conflicting pair, or no verdict. Sections 5–7 then prove what happens when that structure is absent, when every declared observation must actually occur, when hidden-state scores are averaged, or when a deleted input guides a future move (overview in Table 2; stochastic contracts in Section 6.2). Explaining one supplied prediction and recovering a fixed response across every admitted state are different tasks. Section 5.2 compares this global coordinate audit with particular local-explanation tasks, internal-subcircuit selection, value of information, and planning complexity. Each compact proof-handle footnote points to a finite Lean declaration; Section 9 distinguishes those checks from the manuscript’s complexity proofs. Reading route. For preservation and practical audits, read Sections 2 and 4; then read Section 6.2 for support and conditional scores. The principal classifications are Theorems 6.7, 6.29, and 6.35; Table 5 collects the exact queries. Section 7 extends the audit to future decisions. The supplement gives the longest derivations under Fixed-block normalization, Within-Budget Decisiveness Under Conditional Scores, Product completion, and Full Proofs for the Multistep Stochastic Classification. All completeness claims use polynomial-time many-one reductions. Each model is specified where its audit is introduced. Throughout the multistep audit, the retained input set stays fixed; selecting different sensors as events unfold is a different problem.

What “Unnecessary” Actually Means

The hazard controller gives the basic test: states that look the same after deletion must retain the same complete set of best actions, including ties. A sensor records one input coordinate; a state records all their values; utility gives the score of each action. The definitions below make this test precise for finite systems.

2.1

Decision Problems with Coordinate Structure

Start with all combinations of input values. A second presentation will allow some combinations to be absent. Definition 2.1 (Decision Problem). A decision problem with product-coordinate structure is a tuple D = (𝐴, 𝑋 1, . . . , 𝑋𝑛 , 𝑈 ) with finite nonempty action set 𝐴, finite nonempty coordinate spaces 𝑋𝑖 , state space 𝑆 = 𝑋 1 × · · · × 𝑋𝑛 , and utility 𝑈 : 𝐴 × 𝑆 → Q. Rational or dyadic utilities permit exact encoded comparisons.

Proving Unnecessary Complexity

•

Definition 2.2 (Finite Coordinate Presentation). A finite coordinate presentation consists of a finite nonempty state set 𝑆, finite coordinate spaces 𝑋 1, . . . , 𝑋𝑛 , coordinate maps 𝜋𝑖 : 𝑆 → 𝑋𝑖 , a finite nonempty action set 𝐴, and a utility function 𝑈 : 𝐴 × 𝑆 → Q. A product-coordinate decision problem is the special case 𝑆 = 𝑋 1 × · · · × 𝑋𝑛 with the canonical projections. Only products guarantee that replacing one coordinate yields another state. Checking whether agreeing states require the same response also works on listed rows with missing combinations, as does the set-cover reduction in Section 6.6. Definition 2.3 (Projection). For 𝑠 ∈ 𝑆 and 𝐼 ⊆ {1, . . . , 𝑛}, the projection of 𝑠 onto 𝐼 is 𝑠𝐼 = (𝜋𝑖 (𝑠))𝑖 ∈𝐼 . For 𝐼 = ∅, this is the unique empty tuple, so all states belong to one projection fiber. Definition 2.4 (Optimizer Map). For 𝑠 ∈ 𝑆, the optimal-action set is Opt(𝑠) = arg max 𝑈 (𝑎, 𝑠).

𝑎∈𝐴

2.2

For a frozen classifier, the required response is its prediction. For a controller, it may be a set of tied best actions. A finite function 𝐹 : 𝑆 → 𝑂 is included by taking 𝐴 = 𝑂 and 𝑈 (𝑎, 𝑠) = 1[𝑎 = 𝐹 (𝑠)]: then Opt(𝑠) = {𝐹 (𝑠)}. The encoding still determines the cost of checking preservation. Group states by the response they require. The resulting groups record just enough information to recover that response; the formal name is the optimizer quotient.

Recovering Responses from Retained Inputs

Definition 2.5 (Optimizer Quotient). States 𝑠, 𝑠 ′ ∈ 𝑆 are optimizer-equivalent when Opt(𝑠) = Opt(𝑠 ′ ). Writing this kernel relation as 𝑠 ≡Opt 𝑠 ′ , the optimizer quotient is

𝑄 D = 𝑆/≡Opt,

with quotient map 𝑞 Opt : 𝑆 → 𝑄 D . Write 𝜋 (𝑠) for what remains visible and ℎ for a rule that recovers the required response from it. Recovery means ℎ(𝜋 (𝑠)) = Opt(𝑠) at every state. This recovery criterion also holds for real utilities. The kernel ker(𝜋) records the pairs that look identical through 𝜋; the theorem says none may require different responses. Representation 𝜋1 is finer than 𝜋2 when 𝜋2 can be recovered from 𝜋1 ; formally, 𝜋2 factors through 𝜋 1 . Theorem 2.6 (Don’t merge states that disagree) 1 . For every map 𝜋 : 𝑆 → 𝑄,  ∃ ℎ : 𝑄 → 2𝐴 \ {∅}, Opt = ℎ ◦ 𝜋 ⇐⇒ ker(𝜋) ⊆ ≡Opt . Moreover, 𝑄 D is canonically isomorphic to range(Opt). If 𝜋 is surjective and satisfies the equivalent conditions above, there is a unique map 𝑢 : 𝑄 → 𝑄 D with 𝑞 Opt = 𝑢 ◦ 𝜋. Consequently, 𝑄 D is the unique coarsest exact abstraction, up to canonical isomorphism. Proof. Factorization through 𝜋 implies kernel containment. Under kernel containment, ℎ(𝜋 (𝑠)) := Opt(𝑠) is well defined. The map ℎ may be extended arbitrarily off range(𝜋). The canonical bijection from 𝑄 D to range(Opt) sends [𝑠] Opt to Opt(𝑠). For surjective 𝜋, the unique quotient map is 𝑢 (𝜋 (𝑠)) = [𝑠] Opt . ■ Thus a retained observation may merge states only when they require the same response. The brake/steer pair fails exactly this test. The audits below check the familiar factorization criterion without constructing all response groups.

Lean: UB1, QT5-7

•

Simas

2.3

Keeping both hazard sensors preserves the controller’s actions. Keeping only the first merges the brake and steer states, so it is insufficient.

Sufficiency and Relevance

Definition 2.7 (Sufficient Coordinate Set). A coordinate set 𝐼 ⊆ {1, . . . , 𝑛} is sufficient when

𝑠𝐼 = 𝑠𝐼′

=⇒

Opt(𝑠) = Opt(𝑠 ′ )

(𝑠, 𝑠 ′ ∈ 𝑆).

In plain terms, a sufficient interface captures everything that matters: no two admitted states agreeing on it require different optimal-action sets. For this static target, we use sufficient and preserving interchangeably; later stochastic contracts qualify preservation explicitly. The empty set suffices exactly when Opt is constant. A conflicting pair agreeing on 𝐼 witnesses insufficiency.2

Definition 2.8 (Minimal Sufficient Set). A sufficient set is minimal when none of its proper subsets is sufficient.

Can two sufficient input sets be replaced by just the inputs they share? If this always works, intersecting all sufficient sets leaves one smallest set. The next lemma records that shortcut; product closure will justify it. Lemma 2.9 (Closure leaves one smallest set) 3 . Let 𝐶 be a finite coordinate set and let ∅ ≠ F ⊆ P (𝐶). If 𝐼, 𝐽 ∈ F implies 𝐼 ∩ 𝐽 ∈ F , then Ù 𝐼 F := 𝐼 𝐼∈F

belongs to F and is its unique least member. Consequently, for every budget 𝑘, ∃𝐼 ∈ F : |𝐼 | ≤ 𝑘

⇐⇒

|𝐼 F | ≤ 𝑘.

Proof. Finiteness and pairwise closure place the intersection of all members in F . This intersection is the unique least member. Its containment in every 𝐼 ∈ F gives the budget equivalence. ■ Definition 2.10 (Relevant Coordinate). Coordinate 𝑖 is relevant when   ∃𝑠, 𝑠 ′ ∈ 𝑆 : ∀𝑗 ≠ 𝑖, 𝑠 𝑗 = 𝑠 ′𝑗 ∧ Opt(𝑠) ≠ Opt(𝑠 ′ ). In plain terms, coordinate 𝑖 matters when flipping 𝑖 alone can change the optimal-action set Opt(𝑠); otherwise, no admitted change to 𝑖 alone ever changes what is optimal. In the opening controller, each hazard sensor has its own conflicting pair, whereas none of the diagnostic sensors does. When all combinations are admitted, keeping exactly the inputs that matter is both necessary and sufficient. The next statement allows any response specified by an equivalence relation. Proposition 2.11 (On products, keep exactly what matters) 4 . Let 𝑆 = 𝑋 1 × · · · × 𝑋𝑛 , and let ≡ be any equivalence relation on 𝑆. Call 𝐼 sufficient when 𝑠𝐼 = 𝑠𝐼′ implies 𝑠 ≡ 𝑠 ′ , and call coordinate 𝑖 relevant when some 𝑠, 𝑠 ′ agree outside 𝑖 and satisfy 𝑠 . 𝑠 ′ . The sufficient sets are closed under finite intersection. The relevant-coordinate set is sufficient and is the unique inclusion-minimal sufficient set. Equivalently, a coordinate set is sufficient exactly when it contains every relevant coordinate.

Proof. Let 𝐼 and 𝐽 be sufficient, and suppose 𝑠, 𝑠 ′ agree on 𝐼 ∩ 𝐽 . Let 𝑡 splice the 𝐼 -coordinates of 𝑠 into 𝑠 ′ . Sufficiency of 𝐼 and 𝐽 gives 𝑠 ≡ 𝑡 ≡ 𝑠 ′ . Hence the sufficient sets are intersection-closed and have a unique least member 𝐾. Every sufficient set contains each relevant coordinate, since omitting one retains its witness pair in a single fiber. Conversely, if 𝑖 ∈ 𝐾 were irrelevant, replace coordinate 𝑖 in one state by its value in another. Irrelevance

DP6-7

IC1-4

EF1

Proving Unnecessary Complexity

For equality of Opt, this gives Definitions 2.7 and 2.10. Uniqueness does not make the relevance audit cheap: succinct inputs can describe exponentially many candidate witnesses. Corollary 2.12 (Keeping everything costs storage; deleting costs reasoning) 5 . For a product-coordinate decision problem, let 𝑅 be the set of relevant coordinates. Then {𝐼 : 𝐼 is sufficient} = {𝐼 : 𝑅 ⊆ 𝐼 ⊆ [𝑛]}.

Thus the full interface [𝑛] is sufficient without search, while 𝑅 is the unique least sufficient interface.

Proof. Apply Proposition 2.11: sufficiency is equivalent to containing 𝑅. ■

relates the original state to the replacement, and the replacement agrees with the second state on 𝐾. Hence 𝐾 \ {𝑖} would be sufficient, contradicting leastness. Therefore 𝐾 is exactly the relevant-coordinate set. ■

•

Remark 2.13 (Listed States and Product Closure) 6 . Suppose the only allowed states are (0, 0) and (1, 1), with different optimizer sets. Neither coordinate can flip alone inside the allowed domain, so neither is relevant by Definition 2.10, yet dropping both loses what matters. Either coordinate alone distinguishes the two states, so {1} and {2} are incomparable minimal sufficient sets. The missing mixed states prevent the splice in Proposition 2.11. This models a log of two co-occurring settings; it is also the set-cover instance with one universe element and two duplicate sets.

Only the two listed states

All four combinations admitted

Either input distinguishes the two actions.

The first input is now necessary.

00: {a}

01 absent

10 absent

11: {b}

Minimal sufficient sets: {1} and {2}

admit the mixed states

00: {a}

01: {a}

conflict

conflict

10: {b}

11: {b}

same x2 = 0

same x2 = 1

Keeping only x2 fails; keeping x1 suffices.

*Fig. 3. Missing combinations can hide a coordinate’s relevance. On the left, either input distinguishes the two listed states.*

On the right, the newly admitted states have thick borders. Each outlined column groups states agreeing on 𝑥 2 but requiring different actions. The unique smallest sufficient set is now {1}.

By Theorem 2.6, 𝐼 is sufficient if and only if Opt = ℎ𝐼 ◦ 𝜋𝐼 for some ℎ𝐼 assigning each realized observation its common optimizer.7

EF1

DQ86

UB2

•

Simas

Changing a setting is not removing a channel. Replacing one setting need not make an input removable. If 𝐹 (1) = 𝐹 (3) = A and 𝐹 (2) = B ≠ A, replacing three by one preserves the response, but discarding the count does not. Encoding the count by one mandatory step and two optional Boolean steps gives responses A, B, B, A at 00, 10, 01, 11: each Boolean input is relevant even though 00 and 11 agree. Budgets count the inputs in the supplied encoding. On a product, fixing omitted inputs to defaults preserves 𝐹 exactly when the retained inputs determine it: states agreeing on those inputs have the same reset tuple, and every state agrees with its own reset. Supplement S2 gives the expanded illustration and criteria.8

2.4

For acceptable-output sets Adm(𝑠), write 𝑠 ∼Adm 𝑠 ′ iff Adm(𝑠) = Adm(𝑠 ′ ). An empty acceptable set may specify failure.

Admissible Outputs

Proposition 2.14 (Any finite spec fits this model) 9 . Let the output set 𝑂 be finite. For every admissible-output specification Adm : 𝑆 → P (𝑂), there is a decision problem whose optimizer quotient satisfies 𝑠 ∼Opt 𝑠 ′

Adm(𝑠) = Adm(𝑠 ′ ).

Proof. Use action space P (𝑂) and make Adm(𝑠) uniquely optimal at 𝑠. Then Opt(𝑠) = {Adm(𝑠)}. ■ This construction can require 2 |𝑂 | actions and need not preserve encoded size. Unlike comparison across families of decision problems (Blackwell 1953; Howard 1966; Raiffa and Schlaifer 1961; Savage 1954), we fix one response. For additive tolerance (Abel et al 2016), it is   Adm𝜀 (𝑠) := 𝑎 ∈ 𝐴 : 𝑈 (𝑎, 𝑠) ≥ max 𝑈 (𝑏, 𝑠) − 𝜀 . 𝑏 ∈𝐴

Write 𝛾 (𝑈 ) for the least positive regret (shortfall from the best utility):  𝛾 (𝑈 ) := min max 𝑈 (𝑏, 𝑠) − 𝑈 (𝑎, 𝑠) > 0 : 𝑎 ∈ 𝐴, 𝑠 ∈ 𝑆 , 𝑏 ∈𝐴

with 𝛾 (𝑈 ) = +∞ when the set is empty. Corollary 2.15 (Close enough changes nothing) 10 . For every 0 ≤ 𝜀 < 𝛾 (𝑈 ) and every state 𝑠, Adm𝜀 (𝑠) = Opt(𝑠).

⇐⇒

Consequently the preservation verdicts are identical throughout this interval whether we check a proposed input set, seek a set within a budget, or ask whether one realized observation has a constant response. Proof. Optimal actions have regret zero; all others have regret at least 𝛾 (𝑈 ). Below that threshold the two correspondences agree at every state, hence so do all three preservation queries. ■

Supplement S3 gives the breakpoint, stability-radius, and tolerance-existence results beyond this fixed positivegap interval. Decisiveness tests uniqueness after scores are aggregated on a fiber. Requiring a conditional 𝜀-admissible set to be a singleton needs a separate margin for every induced fiber and becomes weakly more demanding as the tolerance grows.

IS1-8

QT8-9

EF11

Proving Unnecessary Complexity

•

The eight-sensor controller has 28 possible readings. An explicit table lists every reading and its action scores; a compact circuit computes those scores on demand without listing the table. With 𝑛 Boolean sensors, the table has 2𝑛 rows while the circuit stays short. Scanning an explicit table and auditing a compact circuit therefore measure work against exponentially different input lengths. A logged table of observed readings can also omit input combinations altogether.

3.1

Fast Evaluation Buys No Fast Audit

Input Models

The encodings specify what the auditor receives and how its size is measured. With query access, the auditor pays for calls to an evaluator. Succinct product encoding. An instance gives a polynomial-length list of actions, the coordinate-domain sizes in binary, and a Boolean circuit 𝐶𝑈 evaluating 𝑈 (𝑎, 𝑠). Arithmetic displays abbreviate polynomial-size bit-circuit implementations; their encoded size includes that implementation. Each coordinate domain is the canonical indexed set 𝑋𝑖 = [|𝑋𝑖 |] = {0, . . . , |𝑋𝑖 | − 1}; its values are not listed separately. For stochastic instances it also gives a circuit 𝐶𝑃 evaluating 𝑃 (𝑠). Both circuits output dyadic rationals of polynomial bitlength (equivalently, signed integer numerators over a common power-of-two denominator); 𝐶𝑃 is promised nonnegative and normalized. Hence the predicates 𝑃 (𝑠) > 0 and pointwise utility comparisons are decidable in polynomial time. Comparing scores summed over an exponentially large fiber instead requires differences of weighted counts. After clearing the common denominator, these differences are GapP functions: differences between two counts of accepting computation paths. Writing enc(𝐴) for the bitlength of the explicit action list, the input length is ∑︁ 𝐿 = enc(𝐴) + log |𝑋𝑖 | + |𝐶𝑈 | + |𝐶𝑃 |, 𝑖

with the 𝐶𝑃 term omitted outside the stochastic setting. Circuit-defined restricted states. Circuits specify the allowed states, coordinate values and utilities without listing them. Each allowed state has one canonical polynomial-length identifier, and projections are total and within their declared domains. The domain is nonempty but may omit combinations. These are semantic promises, not conditions checked by the preservation audit. Sequential encodings also fix a unary horizon. Definition 3.1 (Promise-Problem Convention). A promise problem is a pair (𝑌 , 𝑉 ), where 𝑉 is the set of valid encodings and 𝑌 ⊆ 𝑉 is the set of yes-instances. An algorithm need only be correct on 𝑉 . A many-one reduction from (𝑌 , 𝑉 ) to (𝑌 ′, 𝑉 ′ ) maps every input in 𝑉 into 𝑉 ′ and preserves membership in 𝑌 . Some succinct encodings below are valid only under semantic conditions, such as normalization of 𝐶𝑃 or canonical state identifiers. Completeness for such an input model is relative to Definition 3.1, and every hardness reduction constructs a valid target instance. A model that specifies how malformed inputs are rejected is an ordinary decision language instead. The multistep encoding in Section 7 uses this second convention. Explicit-state encoding. The full utility table over 𝐴 × 𝑆 is listed, with input length 𝐿exp = Θ(|𝐴||𝑆 |) up to entry bitlength. Polynomial time in this model may be exponential in the number of Boolean coordinates. Query access. The solver receives oracle access to Opt(𝑠) or to the utility values needed to reconstruct it. Complexity is measured by query count together with any declared per-query evaluation cost. The auditor can evaluate selected states without receiving either the full table or the circuit that computes it. Remark 3.2 (Product-Closure Scope). Proposed-input and some-observation queries allow arbitrary finite coordinate presentations. Any within-budget upper bound that invokes the unique relevant-coordinate set

•

Simas

assumes a product state space; Theorem 6.7 separately classifies within-budget sufficiency on circuit-defined restricted states. The conditional-winner lower bound covers every input combination: its proof adds the missing states while preserving the required score comparisons. The set-cover approximation theorem instead applies to listed rows.

Keeping an input costs storage; proving it doesn’t matter costs reasoning. Without structure, every deletion claim is guesswork and every “just keep it” is an uncertified safety tax. Explicit structure is what makes the audit cheap. The opening controller’s six diagnostic sensors affect no score, so a verified score decomposition proves all six don’t matter in one pass without scanning a single reading. Two other structures buy the same shortcut: small interacting variable groups let local checks settle what matters across the whole domain, and coordinate symmetry lets one histogram stand in for every permutation of the same values. An evaluator only answers one state at a time; these certificates settle the entire declared domain at once. The bounded-width check searches for a conflicting pair via a constraint satisfaction problem (CSP). Table 1 lists what each certificate requires and what it buys. Every runtime bound below counts the supplied factor values, decompositions, or orbit representatives. Each check requires valid certificate data; none includes the cost of discovering that structure inside an arbitrary circuit. These checks certify input sufficiency. Conditional winners and support coverage need their own tests in Section 6.2.

Structure Is How You Prove What Matters

Setting

Algorithmic mechanism

Complexity

Explicit-state baseline

compute optimizer sets once, then scan state pairs

𝑂 (|𝑆 ||𝐴| + |𝑆 | 2 (𝑛 + |𝐴|))

State-independent utility

cancel the action-independent state term

𝑂 (1) once the displayed decomposition is trusted or independently verified

Rank decomposition with invariant omitted factors

compare each omitted coordinate factor with one reference value

𝑂 (𝑅𝑛(𝑏 − 1)) comparisons, where 𝑏 = max𝑖 |𝑋𝑖 |

Factored CSP for a violating pair, of width 𝑤

dynamic programming on a supplied width-𝑤 tree decomposition

𝑂 (𝑁 CSP𝑏 𝑤+1 ) plus constraint evaluation

Coordinate symmetry with compare one state per histogram (orbit representatives), a histogram certificate checking which groups can agree on retained inputs

𝑂 (|R| 2 ) optimizer comparisons

*Table 1. Algorithms and certified structural reductions. The first row is an explicit-input baseline; the remaining rows state*

sufficient structure or certificate data.

For fixed alphabet size, symmetry gives a polynomial-size representative family, as proved below. The succinct coNP-hard family in Theorem 6.5 already uses only two actions.11

4.1

If 𝑈 (𝑎, 𝑠) = 𝑓 (𝑎) + 𝑔(𝑠), then

Two Direct Decomposition Checks

Opt(𝑠) = arg max 𝑓 (𝑎) 𝑎∈𝐴

DQ51, DQ72, ACT1

Proving Unnecessary Complexity

𝑈 (𝑎, 𝑠) =

for every state, so the empty coordinate set is sufficient. More generally, suppose a supplied rank-𝑅 decomposition has the form

•

𝑅 ∑︁

𝑤𝑟 𝑓𝑟 (𝑎)

𝑟 =1

𝑛 Ö

𝑔𝑟𝑖 (𝑠𝑖 ).

𝑖=1

For a candidate set 𝐼 , assume every factor 𝑔𝑟𝑖 with 𝑖 ∉ 𝐼 is constant on the declared value domain of coordinate 𝑖. Put 𝑏 := max𝑖 |𝑋𝑖 |. Comparing every listed value with one reference value decides this condition in at most 𝑅𝑛(𝑏 − 1) factor comparisons. If the check accepts, states agreeing on 𝐼 give every product term the same value, so their action utilities and optimal-action sets are equal.12 If this check rejects, the displayed rank decomposition does not certify the proposed interface. For example, let 𝑆 = {0, 1}2 , 𝐴 = {𝑎, 𝑏}, 𝑈 (𝑎, 𝑠) = 𝑠 2 , and 𝑈 (𝑏, 𝑠) = 1 − 𝑠 2 . For the proposed set 𝐼 = {1}, the omitted factor 𝑠 2 takes both values zero and one, violating constancy. Independently, the states (0, 0) and (0, 1) give an explicit violating pair: they agree on 𝐼 and have optimizer sets {𝑏} and {𝑎}.

4.2

To disprove sufficiency, find two states that agree on the retained inputs but have different optimal-action sets. A CSP can search for those two states directly. If its constraints can be arranged in a tree of small overlapping variable groups, each group can be checked locally and its result passed to its neighbors. A tree decomposition specifies those groups and their links; its width is one less than the largest group size. The algorithm below is exponential in that size, rather than in the total number of inputs.

Bounded Treewidth

Proposition 4.1 (Small treewidth makes the audit local) 13 . For a candidate set 𝐼 , form a CSP with two state-copy variables per coordinate, together with any auxiliary variables introduced by a local factor compilation, and constraints accepting exactly the state pairs that agree on 𝐼 and have different optimal-action sets. The CSP is satisfiable exactly when 𝐼 is insufficient. If an equisatisfiable factorization of size 𝑁 CSP has maximum domain size 𝑏 and a supplied width-𝑤 tree decomposition, standard dynamic programming decides sufficiency in 𝑂 (𝑁 CSP𝑏 𝑤+1 ) time plus constraint evaluation. Proof. The two variable copies encode the candidate state pair. The accepting constraint is precisely a witness of insufficiency. Equisatisfiability preserves that verdict, and dynamic programming on the supplied decomposition has the stated bound (Bessière et al 2013; Bodlaender 1993; Freuder 1990). For fixed 𝑤, a decomposition need not be supplied: Bodlaender’s algorithm tests whether the CSP primal graph has treewidth at most 𝑤 and returns a decomposition in 𝑓 (𝑤)𝑁 CSP time (Bodlaender 1996). The statement retains the supplied form because the decomposition is also an independently checkable certificate. The input contract includes correctness of the compilation of the violating-pair predicate—for example, a canonical construction or a separately checked derivation trace. A tree decomposition by itself certifies only the width of the supplied CSP, not its equivalence to insufficiency. ■ Example 4.2 (A tree-factored diagnostic decision). Let 𝑇 be a rooted tree of maximum out-degree Δ, with one Boolean state coordinate 𝑠 𝑣 at every node. Each nonroot node carries a local compatibility predicate 𝑐 𝑣 (𝑠 par(𝑣) , 𝑠 𝑣 ), and the root carries a unary predicate 𝑐𝑟 (𝑠𝑟 ). Put Û 𝐻 (𝑠) := 𝑐𝑟 (𝑠𝑟 ) ∧ 𝑐 𝑣 (𝑠 par(𝑣) , 𝑠 𝑣 ). 𝑣 ∈𝑉 (𝑇 )\{𝑟 }

A diagnostic controller has actions accept and reject, with 𝑈 (accept, 𝑠) = 1[𝐻 (𝑠)],

DQ57, DQ74-77

𝑈 (reject, 𝑠) = 12 .

DQ79-81, DQ87

•

Simas

Thus the optimizer is {accept} exactly on globally compatible states and {reject} otherwise. For a proposed coordinate set 𝐼 , introduce two state copies 𝑠, 𝑡 and Boolean summary variables ℎ 𝑣 , ℎ ′𝑣 . The local constraints recursively set ℎ 𝑣 to the conjunction of 𝑐 𝑣 and the summaries of the children, and do the same for ℎ ′𝑣 on 𝑡. Add 𝑠 𝑣 = 𝑡 𝑣 for 𝑣 ∈ 𝐼 and require ℎ𝑟 xor ℎ𝑟′ . The resulting CSP is satisfiable exactly when two states agree on 𝐼 and have different optimizer sets. The decomposition is obtained directly from 𝑇 . For each nonroot 𝑣, use the bag

{𝑠 par(𝑣) , 𝑡 par(𝑣) , 𝑠 𝑣 , 𝑡 𝑣 , ℎ 𝑣 , ℎ ′𝑣 } ∪ {ℎ𝑐 , ℎ𝑐′ : 𝑐 is a child of 𝑣 }, with the smaller root analogue. Every constraint is contained in one bag, and the bags containing each variable form a connected subtree. Hence the width is at most 2Δ + 5, the factorized CSP has linear size, and its tree decomposition is constructed in linear time. Proposition 4.1 therefore decides sufficiency in 𝑂 (|𝑉 (𝑇 )| 22Δ+6 ) time. This construction applies to the displayed tree-factored utility. An arbitrary factored utility may yield an unbounded-width CSP for violating state pairs because the two-copy compilation adds agreement and optimizercomparison constraints. The applicable parameter is therefore the width of the compiled CSP, which the auditor must construct and check, rather than the width of the original Bayesian network or factor graph. The extra variables in Figure 4 do useful work: they summarize the existing inputs so that small checks can settle the whole-domain claim.

Summarize the same inputs

state s

r: cr (sr )

Search for a conflicting pair sI = t I

state t

hu

hv

u: cu (sr , su )

v: cv (sr , sv )

local summaries root bit h′r

local summaries root bit hr

hr = cr (sr ) ∧ hu ∧ hv One bit records whether this subtree passes. No new sensors. No change to action scores.

No such pair: deletion is safe

The complete search combines small local checks along the tree. At fixed branching: linear time in tree size, despite exponentially many states.

Same retained inputs, different actions?

Pair found: deletion is unsafe

hr ̸= h′r

*Fig. 4. More structure, cheaper audit. Each summary bit records whether all checks in its subtree pass. Two copies search for*

states with the same retained inputs but different actions. Finding a pair refutes deletion; exhausting this search without one certifies preservation. For the tree-factored utility in Example 4.2, dynamic programming combines bounded-size bags in linear time at fixed branching, without enumerating all state pairs.

4.3

Coordinate Symmetry and Histogram Certificates

If permuting coordinates leaves every utility unchanged, states with the same histogram have the same optimal actions. We can therefore compare histograms instead of all states when checking a proposed input set.

Proving Unnecessary Complexity

cm(𝑠, 𝑠 ) :=

′

For an arbitrary succinct utility this subsection is a promise-class result. A directly checkable sufficient contract is a coefficient or factor presentation unchanged by coordinate permutations—for example, all unary coordinate coefficients in each action score are equal and all pairwise coefficients are equal. Alternatively the model may supply an independently checked symmetry proof. Once invariance is established, the histogram certificate below is polynomial in the supplied representative family. Let 𝑆 be a finite family of 𝑑-tuples over {0, . . . , 𝑘 − 1}. Here permutation invariance means that for every coordinate permutation 𝜎 and every 𝑠 ∈ 𝑆 with 𝜎𝑠 ∈ 𝑆, 𝑈 (𝑎, 𝜎𝑠) = 𝑈 (𝑎, 𝑠) for every action 𝑎. On the full product this is the usual action of the complete symmetric group; on a listed state family it is only required for pairs that both belong to the declaration. The orbit type of a state is its coordinate histogram ℎ𝑠 . Equal histograms are equivalent to membership in the same permutation orbit. For two states define their common multiplicity by

•

𝑘 −1 ∑︁

min{ℎ𝑠 (𝑣), ℎ𝑠 ′ (𝑣)}.

𝑣=0
