# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 4 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

Proof. An uncovered 𝑢 leaves (false, 𝑢) and (true, 𝑢) indistinguishable despite their different labels. Conversely, a cover separates every opposite-tag pair: a selected set containing its true-tagged element returns one there and zero on the false-tagged state. Equal-tag states have equal labels. This proves both directions without changing cardinality. The presentation need not be product-closed: duplicate singleton sets already omit mixed coordinate vectors, so Proposition 2.11 does not apply.51 ■

6.7

Future Moves Change What Matters Now

An action can have the same immediate payoff in two sensor states yet lead to different later opportunities. To decide whether a sensor is unnecessary, the controller must compare those continuations too. Here the controller chooses moves and the environment may respond adversarially; the worked two-move example below shows how this makes an input necessary at the root. Formally, replace immediate utility by a state-indexed game and work backward: backward induction 𝑠 ↦−→ (𝐺𝑠,𝑎 )𝑎∈𝐴 −−−−−−−−−−−−−−→ (𝑄 (𝑠, 𝑎))𝑎∈𝐴 ↦−→ Optseq (𝑠).

DSC1

DQ11, DQ34, DQ86

DQ86

Proving Unnecessary Complexity

The audit preserves the complete induced root optimizer. Imperfect-recall abstraction instead controls game-value loss (Čermák et al 2020). Example 6.44 (A coordinate revealed after two moves). Let the root state be one Boolean coordinate ℎ, and let the root actions be Carry and Leave. The immediate utility vector is (2, 1) at both ℎ = 0 and ℎ = 1, so the immediate optimizer is always {Carry} and the empty coordinate set is sufficient. Replace the value of Carry by a horizon-two arena. The controller chooses a row, the environment chooses a column, and the terminal payoff matrix is     2 2 0 2 𝐺0 = when ℎ = 0, 𝐺1 = when ℎ = 1. 0 3 −1 3 The induced value is the maximum row minimum. It equals 2 for 𝐺 0 and 0 for 𝐺 1 . Let Leave terminate with payoff 1 at both states. Backward induction therefore gives Optseq (0) = {Carry},

Optseq (1) = {Leave}.

The coordinate has no effect on the immediate optimizer and becomes relevant at the root after the controller and environment moves are evaluated. Proposition 6.45 (Doesn’t matter today, matters tomorrow) 52 . There exist instances where 𝐼 is sufficient for the immediate optimizer and fails to be sufficient for the optimizer induced by a sequential arena. Proof. Example 6.44 has a constant immediate optimizer and different induced root optimizers at its two states. Thus the empty coordinate set is immediately sufficient and fails sequential sufficiency. ■ Each switch between choosing a move and checking every environment response adds another layer to the game evaluation. Certification must then compare its root actions across states that look the same. The number of such move blocks controls the complexity ladder in Table 6.

#### 6.7.1 Sequential Decision Problems. The formal model records whose move comes next, which successors are

available, and when the payoff is evaluated. Its horizon is written in unary: allowing ℎ moves contributes ℎ symbols to the input length. The complexity bound therefore counts the available number of moves, rather than treating an exponentially long game as a short binary number. Definition 6.46 (Sequential Decision Problem). A succinct instance gives finite root actions 𝐴, a product state space, one unary horizon ℎ, and circuits describing each arena 𝐺𝑠,𝑎 . Positions have polynomial-length ℓ-bit names. Total circuits on these names compute ownership (controller or environment), two labelled successors, a terminal predicate, a rational payoff 𝑟 , and root code 𝑣𝑠,𝑎 . The payoff applies at terminals or when the horizon expires; successors are valid ℓ-bit positions. For a position 𝑣 with 𝑡 steps remaining, define   𝑟 (𝑣), 𝑣 terminal or 𝑡 = 0,    𝑉𝑡 (𝑣) = max𝑏 ∈ {0,1} 𝑉𝑡 −1 (succ(𝑣, 𝑏)), 𝑣 controlled by the decision maker,    min𝑏 ∈ {0,1} 𝑉𝑡 −1 (succ(𝑣, 𝑏)), 𝑣 controlled by the environment.  The induced root value is 𝑄 (𝑠, 𝑎) = 𝑉ℎ (𝑣𝑠,𝑎 ), and Optseq (𝑠) = arg max 𝑄 (𝑠, 𝑎).

•

𝑎∈𝐴

A quantifier block is a maximal consecutive run of nonterminal positions with the same owner in the depth-ℎ unfolding from a root. The arena block bound is the maximum number of such runs along every unfolded history

DQ62

•

Simas

of length at most ℎ, where a declared terminal or a depth-ℎ cutoff ends the history. Thus cyclic arenas and paths that do not reach a declared terminal are still covered by the promise. A terminal root has zero blocks. Definition 6.47 (Sequential Sufficiency). For a sequential instance Dseq , a coordinate set 𝐼 is sequentially sufficient if ∀𝑠, 𝑠 ′ ∈ 𝑆 : 𝑠𝐼 = 𝑠𝐼′ =⇒ Optseq (𝑠) = Optseq (𝑠 ′ ). The equality defines certification at the declared root states. The proposed-input query supplies 𝐼 and asks whether this equality holds. The within-budget query asks whether it holds for some 𝐼 of size at most 𝑘. The some-observation query asks whether one 𝐼 -fiber has a constant induced root optimizer. These are the three static queries with Opt replaced by Optseq . Proposition 6.48 (Sequential products still reduce to relevance) 53 . Assume the state space is product-closed, so single-coordinate replacements remain valid states. The sequentially sufficient sets have a unique least member, and it is exactly the set of coordinates relevant for the induced root optimizer. Proof. Sequential sufficiency is ordinary sufficiency of the induced root optimizer map on a product-closed state space. The static minimal-set/relevance equivalence therefore applies. ■

#### 6.7.2 Bounded Control Alternation. Fix a constant 𝑑 ≥ 0, with Σ𝑃0 = Π𝑃0 = P. The pathwise block bound is a

promise on the succinct arena descriptions. Recognizing that promise is not part of the decision problems. Completeness uses the promise-problem convention of Definition 3.1; every generated arena satisfies the declared block bound. Corollary 6.49 (Each turn climbs one hierarchy level) 54 . Under the promise that every succinct arena on a Boolean product state space has at most 𝑑 quantifier blocks: 𝑃 -complete; (1) Sequential-Sufficiency-Check is Π𝑑+1 𝑃 -complete; and (2) the sequential within-budget query is Π𝑑+1 𝑃 -complete. (3) the sequential some-observation query is Σ𝑑+2 The lower bounds use two root actions and arenas with a Boolean terminal payoff. Why this holds. Threshold evaluation follows the promised arena blocks; conflicting pairs or relevance witnesses add the certification quantifiers. The wrapper adds no internal arena block. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result. At 𝑑 = 0 this is the static coNP/coNP/Σ𝑃2 row. Each extra owner block raises the row by one level. Corollary 6.50 (Unbounded turns reach PSPACE) 55 . When the number of arena quantifier blocks may grow polynomially with the input, the proposed-input, product within-budget, and some-observation sequential queries are all PSPACE-complete. Why this holds. Depth-first evaluation uses polynomial space. The same constant-size base/test wrapper gives the empty-interface, zero-budget and sole-observation lower bounds. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result.

You’ll Need It Tomorrow

Both sensor states may call for continuing now, while requiring different actions later. Hiding the sensor can then make continuation less valuable and change even today’s choice. The next example isolates this effect. The

DC49-50

DC155-157

DC46, DC114-125

Proving Unnecessary Complexity

•

audit keeps one fixed input set at every stage and checks the resulting beliefs and choices; the horizon is encoded in unary. Example 7.1 (One-step constancy does not compose through a belief update). Let a hidden bit ℎ be uniform and fully observed in the original model. At the first of two decision epochs, action Exit terminates with reward 3/4, while Continue moves to a second epoch with no immediate reward. At that epoch, actions 𝑎 0, 𝑎 1 receive reward one exactly when their index equals ℎ, and zero otherwise. Figure 8 compares the two information sets. With the bit, Continue wins at both states; without it, Exit wins. Agreement of the original root optimizers does not settle deletion when the deleted input also guides a later action.

Keep the bit at both decisions

Hide the bit at both decisions

First decision see h

First decision h hidden

Exit

Stop reward 3/4

Continue

Second decision see h; choose ah

Exit

Stop reward 3/4

Continue

Second decision guess h; choose a0 or a1

Correct for either bit value: expected reward 1 Continue wins at h = 0 and h = 1.

Correct for half the hidden states: expected reward 1/2 Exit now wins: 3/4 > 1/2.

*Fig. 8. A sensor can matter later even when today’s action is the same in both states. The bit ℎ is equally likely to be zero or*

one. Guessing it correctly pays one; a wrong guess pays zero. Keeping it makes continuation worth one. Hiding it at both decisions reduces that value to 1/2, below the exit reward 3/4. Thick green branches mark the best initial actions.

There are two choices about the audit. Do we compare the first decision only, or every later decision as well? And do we include only histories that can occur, or every history admitted by the model? Table 4 keeps the timing and support requirements separate. Definition 7.2 (Succinct Unary-Horizon POMDP Encoding). A succinct interface instance has polynomiallength Boolean state names, a listed action set, a unary horizon 𝐻 , and polynomial-size circuits for the dyadic initial distribution, stage-indexed dyadic transition probabilities, and stage-indexed state–action–successor rewards. Rewards are accumulated without discount through horizon 𝐻 . Stages 𝑡 = 0, . . . , 𝐻 − 1 are decision stages, and stage 𝐻 is terminal. The input is a valid-POMDP encoding: masses are nonnegative, the initial masses sum to one, and, for every declared state and every listed action at a decision stage, the outgoing masses over declared stage-(𝑡 + 1) successors sum to one. Separate Boolean circuits declare the initial-state domain and the permitted transitions; the probability circuit is zero outside those declarations. Probability zero is therefore distinct from absence from the model. This is a deterministic-observation POMDP: the full-information model observes the Boolean state name, and interface 𝐼 applies the same fixed coordinate projection to that name at every stage. Arbitrary observation kernels and adaptive sensor-selection policies are outside the model.

•

Simas

Audit choice

Requirement

Temporal scope: root

stage-zero decision histories

Temporal scope: historywise

decision histories at every stage before the horizon

Supported-state preservation

compare full and projected optimizers at supported full histories

Sufficiency with coverage

compare at all declared full histories; every declared projection needs a supported lift

All-declared-state preservation

compare at all declared full histories; assign optimizer 𝐴 to a null projection

Decisiveness

a singleton optimizer at each supported projected history

*Table 4. Multistep scopes and contracts. Scope specifies when to test; the contract specifies which histories and support*

obligations to include.

After deletion, the agent remembers its retained readings and past actions. Several full histories may fit that record; their probabilities determine the posterior used for the next decision. A decision history records the states and actions so far. Its Bellman continuation compares the best expected reward available from each next action through the remaining stages, using the observations still available. Definition 7.3 (Decision Histories and Optimizers). A full decision history at stage 𝑡 < 𝐻 has the form

ℎ = (𝑠 0, 𝑎 0, 𝑠 1, . . . , 𝑎𝑡 −1, 𝑠𝑡 ). Actions are recorded interventions, including suboptimal actions. Stage 𝐻 is terminal and is not audited for a next action. Í A root history is the observed stage-zero state, not the pre-observation empty history. Write 𝑟¯(ℎ, 𝑎) = 𝑠 ′ 𝑃𝑡 (𝑠 ′ | 𝑠, 𝑎)𝑟𝑡 (𝑠, 𝑎, 𝑠 ′ ) for the immediate expected reward when ℎ ends at 𝑠 in stage 𝑡. A full history is declared if its initial state and transitions satisfy the declaration circuits, and supported if their masses have positive product. Its projection retains the actions and only the 𝐼 -coordinates. A full history is compatible with a projected history if it projects to it; a projected history is declared or supported if it has a full lift with that property. Support is dynamic feasibility under the recorded actions, not on-policy reachability. Define Optfull (ℎ) as the complete argmax of the stage-𝑡 Bellman continuation from 𝑠 with full future observation. This also applies to a null prefix: it does not condition on that prefix or include past reward. Opt𝐼 (𝜋𝐼 ℎ) instead uses the posterior and future 𝐼 -observations. Policies may use their entire available history and maximize total reward to 𝐻 . For 𝐵 ∈ {root, hist}, let H𝐵𝐷 and H𝐵+ be the declared and supported full decision histories at the chosen scope. The root scope contains only stage-zero histories; the historywise scope contains all decision histories at stages 𝑡 < 𝐻 . Let 𝐷 + G𝐼,𝐵 = {𝜋𝐼 ℎ : ℎ ∈ H𝐵𝐷 }, G𝐼,𝐵 = {𝜋𝐼 ℎ : ℎ ∈ H𝐵+ } be the corresponding declared and supported projected histories. Definition 7.4 (Multistep Certification Contracts). Fix 𝐵 ∈ {root, hist} and an interface 𝐼 . Preservation on supported states requires ∀ℎ ∈ H𝐵+, Optfull (ℎ) = Opt𝐼 (𝜋𝐼 ℎ). Decisiveness requires + ∀𝑔 ∈ G𝐼,𝐵 , | Opt𝐼 (𝑔)| = 1. Input sufficiency with observation coverage requires both 𝐷 + G𝐼,𝐵 ⊆ G𝐼,𝐵

and ∀ℎ ∈ H𝐵𝐷 : Optfull (ℎ) = Opt𝐼 (𝜋𝐼 ℎ).

Proving Unnecessary Complexity

•

Thus every declared projected history has a compatible full history of positive probability. Every compatible declared full history is audited, including one of probability zero when its projection can also arise from a supported full history. For preservation on every declared state, extend the projected optimizer by ( + , Opt𝐼 (𝑔), 𝑔 ∈ G𝐼,𝐵 joint Opt𝐼 (𝑔) = 𝐷 + , 𝐴, 𝑔 ∈ G𝐼,𝐵 \ G𝐼,𝐵 joint

and require Optfull (ℎ) = Opt𝐼 (𝜋𝐼 ℎ) for every ℎ ∈ H𝐵𝐷 . Proposed-input problems supply 𝐼 ; within-budget problems ask whether some |𝐼 | ≤ 𝑘 satisfies the target. When declarations equal positive initial and transition support, coverage is automatic. Otherwise declarations can include null histories. Malformed encodings are rejected. Validity is decidable in polynomial space by enumerating state names and transition triples and summing the dyadic masses with polynomial-bit accumulators.

Lemma 7.5 (Exact continuations fit in polynomial space) 56 . For Definitions 7.2–7.4, exact next-action values, complete optimizer sets, and tests for compatible declared or supported full histories are computable in polynomial space. Why this holds. Unnormalized values avoid posterior division; the unary horizon bounds recursion and exact accumulator sizes polynomially. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result. Lemma 7.6 (Two actions encode any QBF cleanly) 57 . From a prenex QBF Φ one can construct in polynomial time a succinct, fully observed, two-action, unary-horizon MDP with dyadic data and value 𝑉Φ such that, for a polynomial-bit 𝛿 > 0, Φ true =⇒ 𝑉Φ ≥ 𝛿, Φ false =⇒ 𝑉Φ ≤ −𝛿. Every declared history is supported, and every decision history has a unique optimal action. Why this holds. Actions choose existential bits and fair transitions choose universal bits; terminal rewards separate truth from falsity, while smaller bonuses break ties. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result. Theorem 7.7 (Multistep certification is PSPACE-complete) 58 . Under Definitions 7.2–7.4, at both the root and historywise audit scopes, each of the following is PSPACE-complete: (1) proposed-input and within-budget preservation; (2) proposed-input and within-budget input sufficiency with observation coverage; and (3) proposed-input and within-budget decisiveness. Hardness already holds with Boolean observation coordinates, two actions, unary horizon, polynomial-bit dyadic data, and every declared history supported. Consequently the same classification holds for preservation on every declared state under the null-history convention in Definition 7.4. Completeness is under polynomial-time many-one reductions whose outputs satisfy every validity and normalization condition in Definition 7.2; invalid encodings are never used as promise instances. Why this holds. Compare a baseline root with a formula root for preservation; calibration pairs force the retained public bits. A zero-value Quit action supplies the decisiveness obstruction. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result.

PM1-3

PM4-5

PM6-9, DC10

•

Simas

Even two stages retain the one-step support and counting obstructions. In the lift below, the first action is forced by its uniquely optimal reward; the other actions remain available. Proposition 7.8 (Two steps are already enough) 59 . Every succinct one-step stochastic decision problem on Boolean coordinates has a polynomial-size horizon-two POMDP lift with one forced first action and one last-stage decision such that, for every retained coordinate set 𝐼 : (1) the last-decision observation interface is sufficient with observation coverage if and only if 𝐼 is sufficient with observation coverage in the one-step instance; and (2) every supported last-decision observation has a unique optimal action if and only if | Opt𝐼stoch (𝑠)| = 1 for every 𝑠 whose one-step 𝐼 -fiber has positive mass. In particular, when the supplied distribution is strictly positive, this is equivalent to decisiveness of 𝐼 in the one-step instance. In the same individual-bit interface model, horizon-two proposed-input and within-budget historywise sufficiencyPP with-coverage certification are Π𝑃2 -hard. Horizon-two within-budget historywise decisiveness is NP (NP ) -hard with three actions and positive dyadic masses on every declared initial state and permitted transition. Why this holds. A forced first action samples the original distribution, leaving the original fiber scores at the last stage. The bit-budget transfer needs its separate block-forcing construction. The supplement’s section Supporting Proofs for the Main Results gives the complete proof of this result. Dynamic sensor selection lets a POMDP policy choose sensors from past observations, while sensor synthesis and optimal observability select or evaluate observation structures under reachability or reward objectives (Chatterjee et al 2018; Konsta et al 2024; Spaan and Lima 2009). If retained coordinates may depend on history, the certificate is such a sensor-selection policy rather than the fixed projection studied here; that adaptive-interface classification remains open. The closest complexity premise is PSPACE-completeness of history-dependent policy existence in compressed finite-horizon POMDPs (Mundhenk et al 2000, Theorem 4.27). Compact-POMDP results also show why the representation and horizon conventions matter (Littman, Goldsmith, et al 1998). That premise evaluates one supplied information structure. Theorem 7.7 additionally compares the full and projected optimal-action sets, chooses one fixed retained-coordinate set, and audits declared histories without a compatible full history of positive probability.

The Full Complexity Map

Explicit-state baseline. Explicit tables permit direct pair scans, fiber sums, and arena evaluation. An explicit Boolean product also permits testing all 2𝑛 = |𝑆 | input subsets in polynomial time. Missing combinations in an arbitrary log instead leave the classical NP-complete minimum-reduct problem (Theorem 6.43).60 Tables 5 and 6 separate the one-step classification from its sequential extension. Bold cells mark the principal boundaries. The unbolded cells include both adjacent new classifications and the static-product and explicit-reduct baselines (Bassan et al 2024; Wong and Ziarko 1985). For multistep models, the audit selects one fixed input set and compares the full and reduced optimal-action sets at the declared root or histories, after belief and policy updates. With two actions, subtract their weighted scores within a fiber. A zero total means a tie; a nonzero total means one winner, whichever action wins. Testing for a winner therefore differs from testing whether a particular action’s score exceeds a threshold. The last row records that distinction. The superscript in NP C allows a polynomial-time nondeterministic computation to call a solver for a problem in C; later calls may depend on earlier replies. The nested label below combines the choice of retained inputs

PM10-15, EX1

DC62-77, DC80-82, DC91-93, DQ12, DQ14, DQ45, DQ86-89, DQ92-93

Proving Unnecessary Complexity

•

with a test for an observation whose weighted scores tie. It records the work of these nested tests, not just the number of actions.

One-step requirement

Proposed inputs

Within budget

Some observation

Baselines Input sufficiency, product coordinates

coNP-complete

coNP-complete

Σ𝑃2 -complete

coNP-complete

coNP-complete

Σ𝑃2 -complete

coNP-complete

𝚺2𝑷 -complete

Σ𝑃2 -complete

Preservation on supported states, circuit-defined support

coNP-complete

𝚺2𝑷 -complete

Σ𝑃2 -complete

Input sufficiency with observation coverage

𝚷2𝑷 -complete

𝚷 2𝑷 -complete

Σ𝑃2 -complete

Preservation on supported states, full support Three central boundaries Input sufficiency, circuit-defined restricted states

Decisiveness under conditional scores, co(NPPP )-complete two actions

PP )

NP (NP

-complete

coC=P-complete

*Table 5. Static and one-step stochastic classifications for the displayed succinct encodings. Product closure supplies one least*

sufficient interface; missing support can restore incomparable blanket choices; observation coverage adds a support witness; decisiveness retains weighted score comparison. For a fixed retained input set, a some-observation query asks whether at least one realized observation satisfies the row predicate. Semantic validity promises use Definition 3.1.

Sequential model

Proposed inputs

Within budget

Some observation

Unbounded deterministic arena blocks

PSPACE-complete

PSPACE-complete

PSPACE-complete

At most 𝑑 arena blocks, promised

𝑷 -complete 𝚷 𝒅+1

𝑷 -complete 𝚷𝒅+1

𝑷 -complete 𝚺𝒅+2

Multistep stochastic, unary horizon

PSPACE-complete

PSPACE-complete

—

*Table 6. Sequential extension. A fixed bound on controller–environment move blocks determines the polynomial-hierarchy*

level. When that bound grows with the input, or a unary-horizon POMDP updates beliefs after observations, the corresponding certification problems are PSPACE-complete. Here 𝑑 is fixed, the block bound is promised, and Σ𝑃0 = Π𝑃0 = P. The multistep row covers root-only and historywise preservation, observation coverage, and decisiveness; no some-observation query is posed.

Budgets count fields in the supplied presentation. The static restricted-state and sparse-support lower bounds already use Boolean fields and ordinary bit budgets. The exact two-action minimum construction needs domains of size at most four. The three-action lower bound lets each selected field carry a polynomial-length token. Its two-stage POMDP version uses a separate construction in which each selectable input is one bit. The unit of selection stays fixed within each theorem. Oracle superscripts above denote literal adaptive access. With two actions, one fiber tests exact nonvanishing of a signed score gap. The construction assigns a separate reading to each count below the required threshold. Every reading must avoid a tie, ruling out all those smaller counts. Proposed-input and within-budget decisiveness therefore retain the displayed oracle classes. Only the some-observation query falls to coC=P.

•

Simas

The three principal proofs are Theorem 6.7 for restricted-state within-budget sufficiency, Theorem 6.29 for observation coverage, and Theorem 6.35 for within-budget decisiveness.61

8.1

The complexity tables above explain why two opposite pieces of engineering folklore collide. Keeping an input costs storage, bandwidth, or sensors; proving it doesn’t matter costs reasoning—a whole-domain proof that no two admitted states disagree behind the remaining inputs. That currency trade explains why “just add more” wins by default across modern systems. Forwarding another API field, wiring another sensor, or—in the same operational spirit—stacking more parameters and context onto a large language model is cheap in designer reasoning because adding capacity requires zero whole-domain proof. Paying that compute and storage bill never proves the extra capacity was necessary; a far smaller design may do the exact same job, and nobody checked. (Our theorems price input interfaces of a fixed decision rule, not neural parameter counts—Section 10—yet the asymmetry is the same.) The opposite reflex—“keep it simple,” “prune it,” “you aren’t going to need it”—pays the mirror-image bill. Claiming an input matters owes one conflicting state pair; claiming it doesn’t matter owes a certificate covering every admitted state. Without underlying structure to point to, “simplifying” an opaque system trades a linear storage cost for an exponential reasoning bill where even approximating the answer is as hard as P = NP. Neither blind addition nor blind pruning knows whether its complexity is justified; without structure, both sides are guessing. Structure is what turns guesswork into something you can actually check (Section 4), and the same principle governs intermediate reasoning artifacts more broadly. Intermediate work exposes calculations, assumptions, and proposed dependencies that a bare answer hides; individual steps can be audited or corrected even when the full trace is not a complete certificate. Empirical training studies point in the same direction. Hsieh et al. improve task scores for the same 220M T5 model by adding rationale generation alongside label prediction (Hsieh et al 2023). DeepSeek-R1 distills reasoning into Qwen and Llama students using roughly 800k mixed examples, including about 600k reasoning examples (DeepSeek-AI 2025); that comparison does not isolate traces from the remaining training data. Those results establish neither that a natural-language trace faithfully reports a model’s internal computation nor that a learned response is correct across every admitted state. They show why intermediate structure should not be discarded just because it is incomplete. Our question is sharper: do the retained inputs determine a fixed required response across the whole declared domain? A learned component can run inside a construction that enforces which inputs it sees, while training tunes its behavior inside that boundary—and evidence that the component meets the task specification remains separate.

Structure Is Checkable Reasoning: Storage, Proof, and “Just Add More”

Lean checks the cited finite identities, gadget correspondences, and certificate equivalences. Exact programs audit the Boolean restricted-state and sparse-support reductions; the observation-coverage parity reduction; the three-action selector and its product completion; the two-action selector; the multistep QBF reduction; the horizon-two individual-bit reduction; both tolerance reductions; the antichain approximation census; and the frozen learned-policy comparison. The complexity transfers, encoded-size arguments, and imported asymptotic results are manuscript proofs. The supplement maps every cited finite statement as Lean-complete or conditional on a named premise; those statuses do not mechanize the surrounding complexity theorem. The accompanying archive pins the environments. From its paper4_jair/ directory, replay with python3.12 experiments/verify_jair_artifact.py --bootstrap. Data and Code Availability gives its locator.

Verification Scope

DC126-136, DC138-149, DQ18-19, DQ91, OU1, OU9-11, OU38

Proving Unnecessary Complexity

•

Five questions remain about structured models and broader decision settings. First, does a simple probability model make the audit easier? The two-action decisiveness reductions already use independent uniform inputs for all three queries, so their distributions have moral treewidth zero. Whether the Π𝑃2 observation-coverage hardness survives a polytree or fixed-treewidth restriction on the supplied distribution remains open. Second, having few actions or few distinct optimal-action sets does not by itself make deletion easy: the coNP lower bound already uses two of each. These parameters alone therefore cannot give fixed-parameter tractability unless P = NP. Tractable parameterizations need additional restrictions on how the model is represented. Circuit depth together with distribution width, or compiled representation class together with the retained-coordinate budget, are natural candidates. Third, average-case or smoothed analysis needs a model for generating or perturbing the supplied tables or circuits. It could then ask when greedy usually finds near-smallest sufficient sets, or when constraint systems for conflicting state pairs usually have small width. Fourth, multistep input-removal audits are PSPACE-complete for the unary-horizon model (Theorem 7.7). Bounded-memory, bounded-width, binary-horizon, infinite-horizon, and adaptive sensor-selection variants remain separate questions because they change the policy class, the history encoding, or the object being selected. Fifth, how much model is needed for a specified task and checking guarantee? Fix the allowed cases, an accuracy or regret target, the representation and size measure, and the resources available for extracting and checking structure. Models meeting that task target may still produce different responses; audit each frozen response rather than treating them as interchangeable. The current results separate evaluation from preservation auditing. They give no parameter-count cutoff.

Open Problems

Conclusion

Calling complexity “unnecessary” means claiming an input doesn’t matter. That may start as an intuition, yet acting on it trades storage for reasoning. Keeping an input costs storage, bandwidth, or sensors; dropping it safely costs a whole-domain proof that no two admitted states collapse onto different optimal-action sets. Claiming an input matters owes one conflicting state pair; claiming it can be removed requires certifying every admitted pair. Without explicit structure, that reasoning bill climbs straight up the complexity hierarchy. Proving one deletion safe on a succinct Boolean product is coNP-complete, already with two actions and at most two optimalaction sets. Choosing inputs within budget when combinations are missing is Σ𝑃2 -complete, and requiring every PP declared reading to occur is Π𝑃2 -complete. Guaranteeing one conditional winner within budget reaches NP (NP ) complete even on independent uniform inputs, and unary-horizon multistep certification is PSPACE-complete. Approximation does not rescue succinct Boolean products either: no polynomial algorithm beats keeping every input unless P = NP. Explicit structure is how you prove what matters cheaply. A verified decomposition, a bounded-width violation CSP, or a coordinate-symmetry histogram settles whole-domain preservation in polynomial time without enumerating states. The frozen digit classifier shows what happens when a receipt covers only a sample: eleven blocks suffice on its 510 held-out rows, while fifteen matter across all 416 admitted combinations. Checking the tree’s own leaf boxes produces four conflicting pairs that refute the smaller interface. Fast evaluation alone buys no fast audit. Neither blind addition nor blind pruning is a substitute for knowing what your system depends on. Adding another sensor, API field, or layer of opaque capacity dodges the proof bill by paying the storage bill, without ever showing the extra complexity was needed. Deleting without structure dodges the storage bill by making an unbacked universal bet. If you claim an input matters, show the pair it separates; if you claim it doesn’t matter, show the structure that certifies deletion. Build the required behavior directly from the inputs you intend to

•

Simas

keep; for an existing system, run every applicable structural check first and keep an input whenever keeping it is cheaper than proving it redundant. Structure is checkable reasoning: never throw away the structure that lets you prove you know what you are talking about.

## Acknowledgments

The author thanks Tobias Fritz for pointing out the coimage formulation of the optimizer quotient in Set.

## Declaration of AI Use and Author Contribution

Research direction and responsibility. The author originated and determined the research questions, semantic contracts, classification plan, theorem acceptance criteria, novelty claims, and final exposition, and is responsible for every claim, citation, and interpretation. Candidate generation and drafting. Generative AI systems proposed candidate definitions, proof and reduction drafts, examples, code, and prose. These candidates were not treated as evidence: the author checked and edited every retained output and discarded any candidate that failed the predeclared criteria. Independent checks. Section 9 distinguishes the Lean-checked finite cores, executable audits, and manuscript proofs; the supplement records the boundary claim by claim.

## Data and Code Availability

The accompanying supplementary package contains the proofs, Lean sources, exact audit programs, raw audit records, licenses, and a file-hash manifest. Its publication_manifest.json identifies this package’s sources; the submission manifest identifies the PDFs and archives supplied for review. The review package supplies these materials as the companion archive.

## References

D. Abel, D. Hershkowitz, and M. Littman. 2016. “Near Optimal Behavior via Approximate State Abstraction.” In: Proceedings of the 33rd International Conference on Machine Learning (Proceedings of Machine Learning Research). Vol. 48. PMLR, 2915–2923. https://proceedings .mlr.press/v48/abel16.html. F. Adolfi, M. G. Vilas, and T. Wareham. 2025. “The Computational Complexity of Circuit Discovery for Inner Interpretability.” In: Proceedings of the Thirteenth International Conference on Learning Representations. https://openreview.net/forum?id=QogcGNXJVw. E. Alpaydin and C. Kaynak. 1998. Optical Recognition of Handwritten Digits. Dataset, CC BY 4.0. (1998). doi:10.24432/C50P49. M. Arenas, P. Barceló, A. Kozachinskiy, M. Romero, and B. Subercaseaux. 2025. “On Computing Probabilistic Explanations for Decision Trees.” Journal of Artificial Intelligence Research, 83. doi:10.1613/jair.1.17494. J. L. Balcázar, A. Lozano, and J. Torán. 1992. “The Complexity of Algorithmic Problems on Succinct Instances.” In: Computer Science. Ed. by R. Baeza-Yates and U. Manber. Plenum Press, New York, 351–377. S. Bassan, G. Amir, and G. Katz. 2024. “Local vs. Global Interpretability: A Computational Complexity Perspective.” In: Proceedings of the 41st International Conference on Machine Learning (Proceedings of Machine Learning Research). Vol. 235. PMLR, 3133–3167. https://proceeding s.mlr.press/v235/bassan24a.html. C. Bessière, C. Carbonnel, E. Hebrard, G. Katsirelos, and T. Walsh. 2013. “Detecting and Exploiting Subproblem Tractability.” In: Proceedings of the Twenty-Third International Joint Conference on Artificial Intelligence (IJCAI), 468–474. https://www.ijcai.org/Proceedings/13/Papers/077 .pdf. D. Blackwell. 1953. “Equivalent Comparisons of Experiments.” The Annals of Mathematical Statistics, 24, 2, 265–272. doi:10.1214/aoms/1177729 032. H. L. Bodlaender. 1996. “A Linear-Time Algorithm for Finding Tree-Decompositions of Small Treewidth.” SIAM Journal on Computing, 25, 6, 1305–1317. doi:10.1137/S0097539793251219. H. L. Bodlaender. 1993. “A Tourist Guide through Treewidth.” Acta Cybernetica, 11, 1–2, 1–21. https://cyber.bibl.u-szeged.hu/index.php/actcyb ern/article/view/3417. J. Čermák, V. Lisý, and B. Bošanský. 2020. “Automated Construction of Bounded-Loss Imperfect-Recall Abstractions in Extensive-Form Games.” Artificial Intelligence, 282, 103248. doi:10.1016/j.artint.2020.103248. K. Chatterjee, M. Chmelík, and U. Topcu. 2018. “Sensor Synthesis for POMDPs with Reachability Objectives.” In: Proceedings of the TwentyEighth International Conference on Automated Planning and Scheduling. AAAI Press, 47–55. doi:10.1609/icaps.v28i1.13875.

Proving Unnecessary Complexity

•
