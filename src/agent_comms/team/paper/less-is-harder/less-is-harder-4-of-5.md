# Less Is Harder Than More: Proving Unnecessary Complexity

Paper4 (JAIR submission), converted to text: part 4 of 5. Read the parts in order. Figures and tables are PNG files in `figures/`.

This is the classical rough-set discernibility construction (Skowron and Rauszer 1992). Proposition 5.41 (Explicit tables pay only a log factor) 51 . A coordinate set I is sufficient for an explicit listed table if and only if it hits every member of D̸= . An empty member certifies that no sufficient coordinate set exists because the coordinate maps fail to separate two different optimizer labels. Otherwise, finding the smallest sufficient set is exactly the minimum hitting-set problem for D̸= . If ∅ ∈ / D̸= and the table has N states and M = |D̸= | ≥ 1 distinct discernibility constraints, the greedy covering algorithm returns a sufficient set of size at most    N HM OPT ≤ (1 + ln M ) OPT ≤ 1 + ln OPT, PM where HM = j=1 1/j is the M -th harmonic number, in polynomial time (Chvátal 1979). When M = 0, the empty set is optimal. Proof. Two conflicting states look identical under I if and only if I omits every input on which they differ. If two conflicting states differ on no input at all, no input set can separate them. Otherwise,  apply greedy set cover to the M ≤ N2 conflicting pairs, with one covering set per input. ■ An exhaustive finite census covers all 7,773 antichains (families where no subset contains another) of nonempty subsets on at most five coordinates under the declared greedy tie-break. Greedy is exact through four coordinates. Its first and largest gap is 3/2 at five coordinates, where it returns three inputs against an optimum of two. Supplement S4 records the protocol and checks. Theorem 5.42 (Listed tables are Set Cover in disguise) 52 . The set-cover gadget uses the listed state set S = {false, true} × U with one coordinate map for each set Si in the instance: qi (b, u) = b ∧ 1[u ∈ Si ]. The optimizer is {accept} on every false-tagged state and {accept, reject} on every true-tagged state. On this family, a coordinate set is sufficient if and only if the corresponding set family is a cover. Valid solutions correspond one-to-one, and the minimum sizes match. Proof. An uncovered u leaves (false, u) and (true, u) indistinguishable despite their different labels. In the other direction, a cover separates every opposite-tag pair: a selected set containing its true-tagged element returns one there and zero on the false-tagged state. Equal-tag states have equal labels. This proves both directions without changing size. The representation need not be product-closed: duplicate singleton sets already omit mixed coordinate vectors, so Proposition 2.12 does not apply.53 ■

DSC1

DQ11, DQ34, DQ86

DQ86

5.7

Sequential and Multi-Step Regimes

An action can have the same immediate payoff in two sensor states yet lead to different later opportunities. To decide whether a sensor is unnecessary, the controller must compare those continuations too. Here the controller chooses moves and the environment may respond adversarially; the worked two-move example below shows how this makes an input necessary at the root. Formally, replace immediate utility by a state-indexed game and work backward: backward induction

s 7−→ (Gs,a )a∈A −−−−−−−−−−−→ (Q(s, a))a∈A 7−→ Optseq (s). The audit preserves the complete induced root optimizer. Imperfect-recall game abstraction (merging states an agent can no longer distinguish from memory) instead controls game-value loss (Čermák et al 2020). Example 5.43 (A coordinate revealed after two moves). Let the root state be one Boolean coordinate h recording whether a bridge ahead is intact (h = 0) or damaged (h = 1), and let the root actions be Carry (haul a heavy load forward) and Leave (drop it at the depot). The immediate utility vector is (2, 1) at both h = 0 and h = 1 because hauling earns more before reaching the bridge, so the immediate optimizer is always {Carry} and the empty coordinate set is sufficient. Replace the value of Carry by a two-move game (horizon-two arena). The controller chooses a row, the environment chooses a column, and the terminal payoff matrix is ! ! 2 2 0 2 G0 = when h = 0, G1 = when h = 1. 0 3 −1 3 The induced value is the maximum row minimum. It equals 2 for G0 and 0 for G1 . Let Leave terminate with payoff 1 at both states. Backward induction therefore gives Optseq (0) = {Carry},

Optseq (1) = {Leave}.

The coordinate has no effect on the immediate optimizer and becomes relevant at the root after the controller and environment moves are evaluated. Proposition 5.44 (Doesn’t matter today, matters tomorrow) 54 . There exist instances where I is sufficient for the immediate optimizer and fails to be sufficient for the optimizer induced by a sequential arena. Proof. Example 5.43 has a constant immediate optimizer and different induced root optimizers at its two states. Thus the empty coordinate set is immediately sufficient and fails sequential sufficiency. ■ Each switch between choosing a move and checking every environment response adds another layer to the game evaluation. Certification must then compare its root actions across states that look the same. The number of such move blocks controls the complexity ladder in Table 7.

DQ62

5.7.1

Sequential Decision Problems

The formal model records whose move comes next, which successors are available, and when the payoff is evaluated. Its horizon is written in unary: allowing h moves contributes h symbols to the input length. The complexity bound therefore counts the available number of moves, rather than treating an exponentially long game as a short binary number. Definition 5.45 (Sequential Decision Problem). A compact instance gives finite root actions A, a product state space, one unary horizon h, and circuits describing each arena Gs,a . Positions have polynomial-length ℓ-bit names. Total circuits on these names compute ownership (controller or environment), two labelled successors, a terminal predicate, a rational payoff r, and root code vs,a . The payoff applies at terminals or when the horizon expires; successors are valid ℓ-bit positions. For a position v with t steps remaining, define

Vt (v) =

   r(v),

v terminal or t = 0,

  

v controlled by the environment.

maxb∈{0,1} Vt−1 (succ(v, b)), v controlled by the decision maker, minb∈{0,1} Vt−1 (succ(v, b)),

The induced root value is Q(s, a) = Vh (vs,a ), and Optseq (s) = arg max Q(s, a). a∈A

A quantifier block is a maximal consecutive run of non-ending (nonterminal) positions with the same owner along a depth-h play from a root. The arena block bound is the maximum number of such runs along every unfolded history of length at most h, where a declared terminal or a depth-h cutoff ends the history. Thus cyclic arenas and paths that do not reach a declared terminal are still covered by the promise. A terminal root has zero blocks. The block bound counts handoffs of control: you act, the environment reacts, and you adjust again is three blocks. Definition 5.46 (Sequential Sufficiency). For a sequential instance Dseq , a coordinate set I is sequentially sufficient if ∀s, s′ ∈ S :

sI = s′I =⇒ Optseq (s) = Optseq (s′ ).

The equality defines certification at the declared root states. The proposed-input query supplies I and asks whether this equality holds. The within-budget query asks whether it holds for some I of size at most k. The some-observation query asks whether one bucket under I has a constant induced root optimizer. These are the three static queries with Opt replaced by Optseq . Proposition 5.47 (Sequential products still reduce to relevance) 55 . Assume the state space is product-closed, so single-coordinate replacements remain valid states. The sequentially sufficient sets have a unique least member, and it is exactly the set of coordinates relevant for the induced root

DC49-50

optimizer. Proof. Sequential sufficiency is ordinary sufficiency of the induced root optimizer map on a productclosed state space. The static minimal-set/relevance equivalence therefore applies. ■ 5.7.2

Bounded Control Alternation

Fix a constant d ≥ 0, with ΣP0 = ΠP0 = P. The per-path block bound is a promise on the compact arena descriptions. Recognizing that promise is not part of the decision problems. Completeness uses the promise-problem convention of Definition 3.1; every generated arena satisfies the declared block bound. Corollary 5.48 (Each turn climbs one hierarchy level) 56 . Under the promise that every compact arena on a Boolean product state space has at most d quantifier blocks: 1. Sequential-Sufficiency-Check is ΠPd+1 -complete; 2. the sequential within-budget query is ΠPd+1 -complete; and 3. the sequential some-observation query is ΣPd+2 -complete. The lower bounds use two root actions and arenas with a Boolean terminal payoff. Proof sketch. Threshold evaluation follows the promised arena blocks; conflicting pairs or relevance witnesses add the certification quantifiers. The wrapper adds no internal arena block. Full proof in the supplement’s Supporting Proofs for the Main Results. At d = 0 this is the static coNP/coNP/ΣP2 row. Each extra owner block raises the row by one level. Corollary 5.49 (Unbounded turns reach PSPACE) 57 . When the number of arena quantifier blocks may grow polynomially with the input, the proposed-input, product within-budget, and someobservation sequential queries are all PSPACE-complete. Proof sketch. Depth-first evaluation uses polynomial space. The same constant-size base/test wrapper gives the empty-interface, zero-budget and sole-observation lower bounds. See the supplement’s Supporting Proofs for the Main Results for the full reduction.

Hiding a Sensor Blinds Future Decisions

In Section 5.7, you still see the sensor at step zero, and future worst-case moves change which action is optimal today. Here the failure is subtler: even when today’s optimal action is identical in every sensor state (both states call for continuing), hiding the sensor blinds you at the next stage, drags down the value of continuing, and flips even today’s choice. The audit keeps one fixed input set at every stage and checks the resulting beliefs and choices; the horizon is encoded in unary.

DC155-157

DC46, DC114-125

6.1

Multistep Certification Under Belief Updates

The next example isolates how hiding a future-needed sensor flips today’s choice. Example 6.1 (One-step constancy does not compose through a belief update). Let a hidden bit h be uniform and fully observed in the original model. At the first of two decision stages, action Exit terminates with reward 3/4, while Continue moves to a second stage with no immediate reward. At that stage, actions a0 , a1 receive reward one exactly when their index equals h, and zero otherwise. Figure 8 compares the two information sets. With the bit, Continue wins at both states; without it, Exit wins. Agreement of the original root optimizers does not settle deletion when the deleted input also guides a later action.

Keep the bit at both decisions

Hide the bit at both decisions

First decision see h

First decision h hidden

Exit

Stop reward 3/4

Exit

Continue

Second decision see h; choose ah

Stop reward 3/4

Continue

Second decision guess h; choose a0 or a1 Correct for half the hidden states: expected reward 1/2

Correct for either bit value: expected reward 1

Exit now wins: 3/4 > 1/2.

Continue wins at h = 0 and h = 1.

Figure 8: A sensor can matter later even when today’s action is the same in both states. The bit h is equally likely to be zero or one. Guessing it correctly pays one; a wrong guess pays zero. Keeping it makes continuation worth one. Hiding it at both decisions reduces that value to 1/2, below the exit reward 3/4. Thick green branches mark the best initial actions. There are two choices about the audit. Do we compare the first decision only, or every later decision as well? And do we include only histories that can occur, or every history admitted by the model? Think of planning a multi-leg drive with some dashboard gauges removed. Root scope checks only today’s first turn (while still pricing the blindness you will face on later legs); historywise scope checks every turn along the trip, even after a wrong earlier turn. Supported histories are routes the physics can actually produce; declared histories are every route the API schema lets you write down. Table 4 keeps the timing and support requirements separate. Definition 6.2 (Succinct Unary-Horizon POMDP Encoding). A succinct interface instance has polynomial-length Boolean state names, a listed action set, a unary horizon H, and polynomial-size circuits for the dyadic initial distribution, stage-indexed dyadic transition probabilities, and stageindexed state–action–successor rewards. Rewards are accumulated without discount through horizon H. Stages t = 0, . . . , H − 1 are decision stages, and stage H is terminal. The input is a valid-POMDP

Audit choice

Requirement

Temporal scope: root

stage-zero decision histories

Temporal scope: historywise

decision histories at every stage before the horizon

Supported-state preservation

compare full and projected optimizers at supported full histories

Sufficiency with coverage

compare at all declared full histories; every declared projection needs a compatible supported full history (a supported lift)

All-declared-state preservation

compare at all declared full histories; assign optimizer A to a zero-probability (null) projection

Decisiveness

a singleton optimizer at each supported projected history

Table 4: Multistep scopes and contracts. Scope specifies when to test; the contract specifies which histories and support obligations to include. encoding: masses are nonnegative, the initial masses sum to one, and, for every declared state and every listed action at a decision stage, the outgoing masses over declared stage-(t + 1) successors sum to one. Separate Boolean circuits declare the initial-state domain and the permitted transitions; the probability circuit is zero outside those declarations. Probability zero is therefore distinct from absence from the model. This is a deterministic-observation POMDP: the full-information model observes the Boolean state name, and interface I applies the same fixed coordinate projection to that name at every stage. Arbitrary observation kernels and adaptive sensor-selection policies are outside the model. After deletion, the agent remembers its retained readings and past actions. Several full histories may fit that record; their probabilities determine the posterior used for the next decision. A decision history records the states and actions so far. Its dynamic-programming (Bellman) continuation compares the best expected reward available from each next action through the remaining stages, using the observations still available. Definition 6.3 (Decision Histories and Optimizers). A full decision history at stage t < H has the form h = (s0 , a0 , s1 , . . . , at−1 , st ). Actions are recorded choices, including non-optimal ones. Stage H is terminal and is not audited for a next action. A root history is the observed stage-zero state, not the pre-observation empty history. A full history is declared if its initial state and transitions satisfy the declaration circuits, and supported if their masses have positive product. Its projection retains the actions and only the Icoordinates. A full history is compatible with a projected history if it projects to it; a projected history is declared or supported if it has a compatible full history (a full lift) with that property. Support means the transitions can actually happen under the recorded actions, even if an optimal policy would never take them (dynamic feasibility under recorded actions, not on-policy reachability). Define Optfull (h) as the complete argmax of the stage-t Bellman continuation from st with full future observation. This also applies to a null prefix: it does not condition on that prefix or include past reward. OptI (πI h) instead uses the posterior and future I-observations. Policies may use their

entire available history and maximize total reward to H. + D For B ∈ {root, hist}, let HB and HB be the declared and supported full decision histories at the chosen scope. The root scope contains only stage-zero histories; the historywise scope contains all decision histories at stages t < H. Let + + GI,B = {πI h : h ∈ HB }

D D GI,B = {πI h : h ∈ HB },

be the corresponding declared and supported projected histories. Definition 6.4 (Multistep Certification Contracts). Fix B ∈ {root, hist} and an interface I. Preservation on supported states requires + ∀h ∈ HB ,

Optfull (h) = OptI (πI h).

Decisiveness requires + ∀g ∈ GI,B ,

| OptI (g)| = 1.

Input sufficiency with observation coverage requires both + D GI,B ⊆ GI,B

D and ∀h ∈ HB : Optfull (h) = OptI (πI h).

Thus every declared projected history has a compatible full history of positive probability. Every compatible declared full history is audited, including one of probability zero when its projection can also arise from a supported full history. For preservation on every declared state, extend the projected optimizer by  Opt (g), g ∈ G + , I I,B joint OptI (g) = A, g ∈ GD \ G+ , I,B

I,B

D . Proposed-input problems supply I; withinand require Optfull (h) = Optjoint (πI h) for every h ∈ HB I budget problems ask whether some |I| ≤ k satisfies the target.

When declarations equal positive initial and transition support, coverage is automatic. Otherwise declarations can include null histories. Malformed encodings are rejected. Validity is decidable in polynomial space by enumerating state names and transition triples and summing the dyadic masses with polynomial-bit accumulators. Lemma 6.5 (Exact continuations fit in polynomial space) 58 . For Definitions 6.2–6.4, exact next-action values, complete optimizer sets, and tests for compatible declared or supported full histories are computable in polynomial space. Proof sketch. Unnormalized values avoid posterior division; the unary horizon bounds recursion and exact accumulator sizes polynomially. Full details appear in the supplement’s Supporting Proofs for the Main Results.

PM1-3

Lemma 6.6 (Two actions encode any quantified Boolean formula cleanly) 59 . From a quantified Boolean formula (QBF) Φ in prenex form (all quantifiers out front) one can construct in polynomial time a succinct, fully observed, two-action, unary-horizon Markov decision process (MDP) with dyadic data and value VΦ such that, for a polynomial-bit δ > 0, Φ true =⇒ VΦ ≥ δ,

Φ false =⇒ VΦ ≤ −δ.

Every declared history is supported, and every decision history has a unique optimal action. Proof sketch. Actions choose existential bits and fair transitions choose universal bits; terminal rewards separate truth from falsity, while smaller bonuses break ties. See the supplement’s Supporting Proofs for the Main Results for the full construction. Theorem 6.7 (Multistep certification is PSPACE-complete) 60 . Under Definitions 6.2–6.4, at both the root and historywise audit scopes, each of the following is PSPACE-complete: 1. proposed-input and within-budget preservation; 2. proposed-input and within-budget input sufficiency with observation coverage; and 3. proposed-input and within-budget decisiveness. Hardness already holds with Boolean observation coordinates, two actions, unary horizon, polynomialbit dyadic data, and every declared history supported. Consequently the same classification holds for preservation on every declared state under the null-history convention in Definition 6.4. Completeness is under polynomial-time many-one reductions whose outputs satisfy every validity and normalization condition in Definition 6.2; invalid encodings are never used as promise instances. Proof sketch. Compare a baseline root with a formula root for preservation; calibration pairs force the retained public bits. A zero-value Quit action supplies the decisiveness lower bound. Complete reduction in the supplement’s Supporting Proofs for the Main Results. Even two stages retain the one-step support and counting lower bounds. In the lift below, the first action is forced by its uniquely optimal reward; the other actions remain available. Proposition 6.8 (Two steps are already enough) 61 . Every succinct one-step stochastic decision problem on Boolean coordinates has a polynomial-size horizon-two POMDP lift with one forced first action and one last-stage decision. For every retained coordinate set I, this lift satisfies two equivalences: 1. The last-decision observation interface is sufficient with observation coverage if and only if I is sufficient with observation coverage in the one-step instance. 2. Every supported last-decision observation has a unique optimal action if and only if | Optstoch (s)| = 1 for every s whose one-step I-fiber has positive mass. In particular, when I the supplied distribution is strictly positive, this is equivalent to decisiveness of I in the one-step instance.

PM4-5

PM6-9, DC10

PM10-15, EX1

In the same individual-bit interface model, horizon-two proposed-input and within-budget historywise sufficiency-with-coverage certification are ΠP2 -hard. Horizon-two within-budget historywise decisivePP ness is NP(NP ) -hard with three actions and positive dyadic masses on every declared initial state and permitted transition. Proof sketch. A forced first action samples the original distribution, leaving the original fiber scores at the last stage. The bit-budget transfer needs its separate block-forcing construction. Full proof in the supplement’s Supporting Proofs for the Main Results. Dynamic sensor selection lets a POMDP policy choose sensors from past observations, while sensor synthesis and optimal observability select or evaluate observation structures under reachability or reward objectives (Chatterjee et al 2018; Konsta et al 2024; Spaan and Lima 2009). If retained coordinates may depend on history, the certificate is such a sensor-selection policy rather than the fixed projection studied here; that adaptive-interface classification remains open. The closest complexity premise is PSPACE-completeness of history-dependent policy existence in compressed finite-horizon POMDPs (Mundhenk et al 2000, Theorem 4.27). Compact-POMDP results also show why the representation and horizon conventions matter (Littman, Goldsmith, et al 1998). That premise evaluates one supplied information structure. Theorem 6.7 additionally compares the full and projected optimal-action sets, chooses one fixed retained-coordinate set, and audits declared histories without a compatible full history of positive probability.

6.2

Auditing Classic Control Benchmarks

The toy examples in Figures 1 and 8 isolate decisiveness without preservation and horizon lift on two and four states. Whereas the frozen digit tree in Section 4.4.2 demonstrates symbolic whole-domain certification at four-billion-state scale, we next audit seven classic factored discrete control benchmarks small enough for exact rational (fractions.Fraction) ground truth across all 2n interfaces, testing whether those exact gaps appear inside standard textbook models. The suite covers four finite-horizon MDPs: five-by-five Taxi (Dietterich 2000), four-by-four slippery FrozenLake (Brockman et al 2016), four-by-twelve CliffWalking (Sutton and Barto 2018), and infinite-deck Blackjack (Sutton and Barto 2018). It also includes three multistep sequential models: a two-stage lead-time Inventory Control model (Clark and Scarf 1960; Puterman 1994), a factored coordinate-projection Tiger POMDP (Kaelbling et al 1998), and a two-stage Inspection and Calibration Maintenance POMDP (Smallwood and Sondik 1973). For each benchmark we run exact finite-horizon Bellman backward induction to compute the unique smallest preserving coordinate set R(H) across horizons (Proposition 2.12). We also test all 2n interfaces exhaustively for exact decisiveness (Definition 5.12). On the three compact sequential models, we further evaluate exact unnormalized posterior Bellman continuations OptI (πI h) across every supported history (Lemma 6.5, Definition 6.4). All seven audits run together in under two seconds on CPU with no floating-point rounding. Table 5 summarizes the exact results. Four concrete findings emerge directly from the exact audit records.

Benchmark

∗ | |S| |A| H |R(1)| → |R(H)| Full ties |Idec

Taxi (5 × 5, initial) 500 (150 init.) FrozenLake (4 × 4 slip) CliffWalking (4 × 12) Blackjack (initial deal) Lead-Time Inventory Tiger POMDP (factored) Inspection & Calibration

4→4 2→2 2→2 3→3 2→4 1→1 2→2

6 15 4 20 4 15 2 10 3 4 3 3 3 2

∗ ) Flip mass (Idec

121/150 (80.7%) 7/8 (87.5%) 19/24 (79.2%) 0 38.8% (45.0% unif.) 17/24 (70.8%) 1 (100.0%) 1/4 (25.0% unif.)

Table 5: Exact rational interface audit across seven classic discrete control benchmarks. Here |R(1)| → |R(H)| tracks the unique smallest preserving set from myopic (H = 1) to planning horizon H; Full ties counts supported states whose complete optimal-action set has size at least two; ∗ | is the smallest decisive interface size; and Flip mass is the exact probability mass of supported |Idec (H) states where the conditional winner disagrees with Optfull (s). Blackjack’s exact initial-deal flip mass is 24,353,672/62,748,517. Decisiveness fails silently even with zero retained sensors or one dropped sensor. Across all seven benchmarks, the empty interface I = ∅ is already decisive, yet it silently flips between 25.0% and 100.0% of optimal decisions: 121/150 (80.7%, with 69/150 = 46.0% strictly suboptimal and expected regret 2.733) across valid initial Taxi states, 7/8 (87.5%) in FrozenLake, 19/24 (79.2%) in CliffWalking, 24,353,672/62,748,517 (38.8%) of natural Blackjack hands, 17/24 (70.8%) in Lead-Time Inventory, 100% in Tiger, and 1/4 (25.0%) in Inspection and Calibration. Dropping a single relevant coordinate (|I| = |R| − 1) is just as deceptive: in Blackjack, all three single-coordinate deletions remain decisive while silently flipping 6.7% of hands when dropping whether the player holds a usable ace (usable_ace), 21.7% when dropping the dealer’s upcard (dealer_upcard), and 38.8% when dropping the player’s sum (player_sum); in Lead-Time Inventory at H = 4, all four single-coordinate deletions remain decisive while flipping between 1/24 (4.2%, dropping orders due next step, due_next) and 2/3 (66.7%, dropping the demand regime, demand_regime). Deleting sensors can manufacture decisiveness by erasing real ties. Preservation is upwardclosed on products (Corollary 2.13): keeping more sensors never breaks preservation. Decisiveness behaves in the opposite direction on three standard grid benchmarks. At planning horizon H, the full preserving interface is not decisive in Taxi (144 tied initial states and 284 tied product states), FrozenLake (6 tied states), or CliffWalking (23 tied states) because distinct shortest routes tie exactly. Deleting coordinates merges tied states with asymmetric neighbors, washes out those ties in the conditional average, and produces a unique winner precisely because information was discarded (exhibiting both directions of the preservation–decisiveness separation from Section 5.5 inside the same models). Horizon lift activates pipeline sensors that do not matter in the short term. In Lead-Time Inventory, the two in-transit pipeline coordinates (orders due next step, due_next, and orders due in two steps, due_in_two) have zero effect on the complete optimal-action set for H ∈ {1, 2, 3}, where |R(H)| = 2 (current stock, on_hand, and demand_regime). Once the horizon reaches H = 4, a regular

order placed at stage zero arrives in time to affect future stock, and both pipeline coordinates become mandatory (|R(4)| = 4), each backed by an explicit single-coordinate flip witness in the artifact. Belief updates flip stage-zero decisions and sparse support breaks uniqueness. In Inspection and Calibration Maintenance, the full sixteen-state product requires |R(2)| = 2 (the stage indicator, stage_flag, and the hidden fault state, fault_mode). On the four operational entry states where the safety interlock matches the fault state (interlock_ok = 1− fault_mode), the full-information (2) stage-zero optimizer Optfull (s0 ) is identically {CalibrateA}, so I = ∅ is statically root-preserving. Under exact fixed-interface POMDP continuation (Definition 6.4), however, all four interfaces hiding both fault_mode and interlock_ok lose the stage-one calibration signal, drop expected continuation below the salvage payoff 5/2, and flip the stage-zero root action to Salvage on all four entry states. Moreover, the operational interlock yields two incomparable minimal preserving interfaces of size one ({fault_mode} and {interlock_ok}), realizing Corollary 5.16 alongside Example 6.1. These seven textbook benchmarks confirm that the complexity and soundness traps of Sections 5–6 are not artifacts of adversarial circuits: without an explicit structural receipt, even dropping a single sensor in a standard control task silently changes optimal behavior.

The Full Complexity Map

7.1

Complete Classifications

Explicit-state baseline. Explicit tables permit direct pair scans, bucket sums, and arena evaluation. An explicit Boolean product also permits testing all 2n = |S| input subsets in polynomial time. Missing combinations in an arbitrary log instead leave the classical NP-complete minimum-reduct problem (Theorem 5.42).62 Five obstructions behind the complexity ladder. Each jump in Tables 6 and 7 marks the cost of one additional obstruction to checking buckets: 1. Full grid (coNP): every sensor combination occurs, so the smallest kept set is unique; verification reduces to checking that no bucket contains a disagreement. 2. Grid with holes (ΣP2 ): missing combinations break uniqueness, requiring a choice among competing sensor sets followed by a check over all buckets. 3. Dead buckets (ΠP2 ): the schema permits readings that never occur, so every declared bucket must be verified to contain a reachable state. PP

4. Bucket elections (NP(NP ) ): relaxing preservation to a single average winner requires choosing sensors, checking every bucket, and summing exponentially many weighted states to rule out ties. 5. Delayed blindness (PSPACE): even when the current optimal move agrees across states, hiding a sensor needed on later steps lowers continuation value and changes today’s optimal move.

DC62-77, DC80-82, DC91-93, DQ12, DQ14, DQ45, DQ86-89, DQ92-93

Tables 6 and 7 separate the one-step classification from its sequential extension. Bold cells mark the principal boundaries. The unbolded cells include both adjacent new classifications and the staticproduct and explicit-reduct baselines (Bassan et al 2024; Wong and Ziarko 1985). For multistep models, the audit selects one fixed input set and compares the full and reduced optimal-action sets at the declared root or histories, after belief and policy updates. With two actions, subtract their weighted scores within a bucket. A zero total means a tie; a nonzero total means one winner, whichever action wins. Testing for a winner therefore differs from testing whether a particular action’s score exceeds a threshold. The last row records that distinction. The superscript in NPC denotes literal adaptive oracle access: a polynomial-time nondeterministic computation calls a solver for C, and later calls may depend on earlier replies. The nested label below combines choosing retained inputs with checking for an observation whose weighted scores tie; only the some-observation two-action query falls to coC= P. One-step requirement

Proposed inputs

Within budget

Some observation

coNP-complete

coNP-complete

ΣP 2 -complete

coNP-complete

coNP-complete

ΣP 2 -complete

Three central boundaries Input sufficiency, circuit-defined coNP-complete restricted states

ΣP 2 -complete

ΣP 2 -complete

Preservation on reachable states, circuit-defined support

coNP-complete

ΣP 2 -complete

ΣP 2 -complete

Input sufficiency with observation coverage

ΠP 2 -complete

ΠP 2 -complete

ΣP 2 -complete

Decisiveness under conditional scores, two actions

co(NPPP )-complete

NP(NP

Baselines Input sufficiency, product coordinates Preservation on reachable states, full support

PP

)

-complete

coC= P-complete

Table 6: Static and one-step stochastic classifications for the displayed compact encodings. Product closure supplies one least sufficient interface; missing support can restore incomparable blanket choices; observation coverage adds a support witness; decisiveness retains weighted score comparison. For a fixed retained input set, a some-observation query asks whether at least one realized observation satisfies the row predicate. Semantic validity promises use Definition 3.1. Budgets count fields in the supplied representation. The static restricted-state and sparse-support lower bounds already use Boolean fields and ordinary bit budgets. The exact two-action minimum construction needs domains of size at most four. The three-action lower bound lets each selected field carry a polynomial-length token. Its two-stage POMDP version uses a separate construction in which each selectable input is one bit. The unit of selection stays fixed within each theorem. The three principal proofs are Theorem 5.7 for restricted-state within-budget sufficiency, Theorem 5.28 for observation coverage, and Theorem 5.34 for within-budget decisiveness.63

DC126-136, DC138-149, DQ18-19, DQ91, OU1, OU9-11, OU38

Sequential model

Proposed inputs

Within budget

Some observation

Unbounded deterministic arena blocks

PSPACE-complete

PSPACE-complete

PSPACE-complete

At most d arena blocks, promised

ΠP d+1 -complete

ΠP d+1 -complete

ΣP d+2 -complete

Multistep stochastic, unary horizon

PSPACE-complete

PSPACE-complete

—

Table 7: Sequential extension. A fixed bound on controller–environment move blocks determines the polynomial-hierarchy level. When that bound grows with the input, or a unary-horizon POMDP updates beliefs after observations, the corresponding certification problems are PSPACE-complete. Here d is fixed, the block bound is promised, and ΣP0 = ΠP0 = P. The multistep row covers rootonly and historywise preservation, observation coverage, and decisiveness; no some-observation query is posed.

7.2

Structure Is Checkable Reasoning: Storage, Proof, and “Just Add More”

The complexity tables above price what it costs to know what matters, and they separate self-inflicted cost from unavoidable cost. Keeping an input costs storage, bandwidth, or sensors; proving it doesn’t matter costs a whole-domain proof that no two admitted states disagree behind the remaining inputs. Throwing away structure at build time or weakening the check to conditional averaging turns knowing what matters prohibitively expensive when it did not have to be. When missing combinations, declared unreachable readings, or multistep belief coupling genuinely force that bill, “just add more” wins by default: forwarding another API field or wiring another sensor requires zero whole-domain proof, even though paying that storage bill never proves the extra capacity was necessary. The opposite reflex (“keep it simple,” “prune it,” “you aren’t going to need it”) pays the mirrorimage bill. Claiming an input matters owes one conflicting state pair; claiming it doesn’t matter owes a certificate covering every admitted state. In machine learning, the same asymmetry splits empirical validation from certification: held-out evaluation can refute a pruned feature set with one disagreeing pair, but without a structural guarantee a sample never certifies irrelevance off its support. Without explicit structure, pruning or distilling an opaque compact model trades extra inputs for a coNP-hard to PSPACE-hard audit where even approximating the smallest preserving interface is as hard as P = NP (Corollary 5.39). Explicit structure is what breaks that dichotomy: it exposes tractable subcases where simplification is checkable instead of a bet. In Section 4.4.2, the frozen digit tree’s own leaf boxes settle preservation across all 416 admitted combinations without enumerating them and expose four conflicting pairs that a 510-row held-out sample misses. In Section 6.2, exact rational Bellman audits across seven classic control benchmarks show the complementary trap: dropping sensors leaves conditional averaging decisive while silently flipping optimal actions, and horizon lift activates pipeline and calibration sensors that look redundant myopically. Running a learned or hand-crafted controller inside an explicit interface boundary separates two distinct jobs: the controller chooses actions, while the boundary fixes which inputs it sees and carries the structural decomposition needed to certify that dropped inputs cannot change an optimal decision.

Relation to Existing Complexity Results

We keep the decision rule fixed and ask which inputs recover all its best actions. How the states are supplied changes the difficulty: choosing preserving columns within a budget on listed rows is NPcomplete, while a full product has one least sufficient set (Bassan et al 2024; Wong and Ziarko 1985). Theorem 5.7 classifies the missing-combinations case with ordinary Boolean bit budgets. Bassan et al. study a local reason for one multilayer perceptron (MLP) prediction, and anchor and abductive explanations likewise certify one supplied instance (Darwiche and Hirth 2023; Ignatiev et al 2019; Marques-Silva and Ignatiev 2022; Ribeiro et al 2018). Selecting an internal neural subcircuit that remains faithful globally is the task of Adolfi et al., while Umans minimizes the size of an equivalent Boolean formula. These problems differ in what the auditor is allowed to select (Adolfi et al 2025; Bassan et al 2024; Umans 2001). Preserving columns correspond to minimal sufficient column sets (reducts) in an optimizer-labelled table, and a backdoor (a variable set whose values make the optimizer constant) asks for the same constancy. The supplement’s Input Preservation in Existing AI Models gives the exact identifications and separates this target from selecting one action or preserving numerical values. Wäldchen et al. choose variables that determine one supplied binary prediction with a prescribed probability; their within-budget query is NPPP -complete (Wäldchen et al 2021). Probabilistic decisiontree explanations also concern one supplied input (Arenas et al 2025). Here the retained inputs must give every observation a unique conditional winner. Choosing those inputs therefore leaves a universal PP observation audit, giving the nested NP(NP ) classification. Compact finite-horizon partially observable Markov decision process (POMDP) planning is already PSPACE-complete (Mundhenk et al 2000). Theorem 6.7 instead compares the full and projected complete optimizer sets at roots or histories and selects one fixed coordinate interface within a budget. Krause and Guestrin optimize scalar value of information and prove NPPP -hardness even for singly connected Bayesian networks (polytrees) (Krause and Guestrin 2009). Same-decision probability asks whether hidden information would change a threshold decision and supports stopping and feature selection (Chen et al 2014; A. Choi et al 2012; Y. Choi et al 2017). Decisiveness here requires a unique conditional winner at every observation, whereas preservation recovers the complete, possibly tied optimal-action set.

Verification Scope

Lean checks the cited finite identities, gadget correspondences, and certificate equivalences. Exact programs audit the Boolean restricted-state and sparse-support reductions; the observation-coverage parity reduction; the three-action selector and its product completion; the two-action selector; the multistep QBF reduction; the horizon-two individual-bit reduction; both tolerance reductions; the antichain approximation census; the frozen learned-policy comparison; and the seven-benchmark exact control interface audit. The complexity transfers, encoded-size arguments, and imported asymptotic results are manuscript proofs. The supplement maps every cited finite statement as Lean-complete or conditional on a named premise; those statuses do not mechanize the surrounding complexity theorem.

The accompanying archive pins the environments. From the archive root (or its paper directory), replay with python3.12 experiments/verify_jair_artifact.py --bootstrap, which also runs experiments/control_interface_audit.py to replay all seven control benchmarks and verify their standard SHA-256 digest. Data and Code Availability gives its locator.

Open Problems
