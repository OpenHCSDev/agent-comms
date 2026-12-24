# Counter-Dogma Brief: Machine-Checked Bounds on Architecture and Deletion

Standard software-engineering folklore ("favor composition over inheritance", "avoid multiple inheritance", "duck typing is pythonic", "tests pass so it's fine", "YAGNI / simplify by deleting") treats architectural choices as taste. The two papers below prove them as exact structural and complexity bounds, with every structural bound and primary minimum machine-checked in Lean 4.

Full papers live on disk under `src/agent_comms/team/paper/` (`semantic-completeness/` and `less-is-harder/`) and are opt-in via `rule_gate.include_papers = true`. Read a full section on demand if a specific proof hypothesis is disputed.

---

## Core Definitions (Paper 1: Semantic Completeness, ACM TOSEM)

- **Fact:** one requirement a program must get right to satisfy its specification (a type distinction, interface membership, or shared implementation link).
- **Required table ($R_{\text{req}}$):** the set of `(implementation, class)` pairs a specification requires.
- **Slop:** a required fact written and maintained by hand outside its original declaration when a semantically complete language (nominal types + multiple contracts + multiple implementation inheritance) derives it once.
- **Empirical baseline (20 pinned Python repositories, 12,880 required pairs):**
  - No inheritance: **12,880** pairs maintained outside inheritance.
  - First parent only: **8,792** pairs left outside.
  - Optimal one-parent hierarchy (certified exact): **739** pairs left outside.
  - State-bearing providers alone (even if stateless default methods were free): **236** pairs left outside.
  - Multiple inheritance: **0** pairs left outside.
  - Across 150 top pure-Python packages, at least 24 of 65 with 50+ classes have a positive one-parent gap (36.9%).

---

## Objection-to-Refutation Reference

### 1. "Favor composition / delegation / helpers / services / code generators"
- **Refuted by:** **Proposition 4.1** (*Splitting is free*), **Proposition 4.2** (*One parent works only for trees*), **Theorem 4.6** (*Helpers don't help*), **Theorem 4.7** (*Copy-paste is slop*), **Proposition 4.9** (*Somebody has to tell the generator*), **Corollary 4.13** (*Multiple parents win outright*), **Theorem 4.14** (*$2^b - 1$ ways to be wrong, one way to be right*), **Proposition 4.19** (*Subclass or wrapper: count the exceptions*).
- **What is proved:**
  - Whenever two classes share overlapping subsets of implementations that are not tree-shaped ($A \not\subseteq B$, $B \not\subseteq A$, $A \cap B \neq \emptyset$), **every** sound one-parent design leaves at least $d^\downarrow > 0$ required pairs outside inheritance.
  - Arbitrary reparenting, helper objects, `*Service` / `*Manager` delegates, copy-paste, and code generators **cannot** lower $d^\downarrow$ without inheriting unwanted code (Theorem 4.6, Theorem 4.7). A generator still requires $\lceil \log_2 M \rceil$ input bits to specify the outside pairs (Proposition 4.9).
  - Partitioning $d$ outside pairs into $b$ independent controls creates $2^b - 1$ incomplete configurations and only 1 complete configuration (Theorem 4.14).
  - Multiple inheritance lands at `(0 violations, 0 outside pairs)`, strictly dominating every one-parent design `(0, m)` with $m \ge d^\downarrow > 0$ (Corollary 4.13).
  - Wrappers also break open recursion: inheritance dispatches self-calls through the subclass by default, whereas a wrapper traps self-calls on the wrapped object unless re-routed by hand (Proposition 4.19).
- **Concrete counterexample (AnyIO `FileReadStream`):** the file writer needs `_BaseFileStream`, the buffered reader needs `ByteReceiveStream`, and `FileReadStream` needs both. One-parent inheritance forces forwarding `__init__`, `aclose`, and `extra_attributes`: 8 ways to keep or omit them; 7 fail the read/metadata/close client, and the 8th passes 3,934 upstream tests while still leaving 1 pair outside forever. `class FileReadStream(_BaseFileStream, ByteReceiveStream)` leaves 0 pairs outside and 0 forwarding bugs.

### 2. "Single inheritance fits this hierarchy today"
- **Refuted by:** **Theorem 4.15** (*Fits today, not tomorrow*), **Corollary 4.16** (*A frozen hierarchy falls behind*), **Theorem 4.21** (*You can't prove you'll never need it*), **Corollary 6.2** (*The workaround is a subscription*).
- **What is proved:**
  - Even when every snapshot of a specification is tree-shaped, inserting a new shared implementation between existing ancestors forces every one-parent policy either to reparent (breaking an existing parent edge) at every update, or to freeze the hierarchy and turn $n$ linear additions into at least $n(n+1)/2$ quadratic outside debt (Theorem 4.15, Corollary 4.16). Multiple parents add one edge.
  - Deciding whether a program's future versions will stay tree-shaped is **co-r.e.-complete** (as hard as proving a program never halts, Theorem 4.21).
  - Every one-parent workaround pays a recurring repair price $q$ per update; once a clean MI migration's one-time cost $K_a$ is amortized ($\lfloor K_a / (q - r_a) \rfloor + 1$ updates), the workaround is strictly more expensive forever (Corollary 6.2).

### 3. "Multiple inheritance causes diamond / name conflicts"
- **Refuted by:** **Theorem 4.18** (*You can't refactor away a name clash*).
- **What is proved:** For fixed required pairs, member names, and required winners, the conflict set $\mathrm{Conf}$ (consumer lookups with two distinct implementations of the same name) and its count $k = |\mathrm{Conf}|$ are **identical** across multiple inheritance, single inheritance, and no inheritance. Banning MI never removes a name conflict; it only pushes the conflict resolution out of the MRO into manual glue at every consumer.

### 4. "Duck typing / structural typing is Pythonic; strings are simpler than types"
- **Refuted by:** **Theorem 3.2** (namespace/string keys) and **Proposition 3.3** (*If it quacks, it's in*).
- **What is proved:**
  - Structural membership (`hasattr`, `getattr`, shape matching) admits all and only the required members across changes **if and only if** every reachable object with that shape is required (Proposition 3.3). Any unrelated object that happens to match silently enters; any rename silently drops out. Nominal inheritance or `__init_subclass__` registration admits the exact declared set.
  - Hand-maintained string keys standing in for identity require $\chi - 1$ maintained names across consumers instead of one nominal type (Theorem 3.2).

### 5. "The tests pass and Liskov substitution holds, so the architecture is fine"
- **Refuted by:** **Corollary 4.10** (*Green tests can't see the gap*) and **Theorem 6.1** (*Liskov substitution cannot see the gap*).
- **What is proved:** Behavioral equivalence and structural completeness are orthogonal. A program with empty inheritance and 100% duplicated forwarding passes every behavioral test and satisfies behavioral subtyping while carrying maximum slop debt. Green test runs cannot certify structural factoring; only static hierarchy verification (`nra`) can.

### 6. "This abstraction / field / parameter is overengineered — delete it (YAGNI)" (Paper 4: Less Is Harder Than More, JAIR)
- **Refuted by:** **Lemma 2.10**, **Corollary 2.13** (*Keeping everything needs no search*), **Theorem 5.5** (*Proving one input doesn't matter is coNP-complete*), **Theorem 5.6**, **Theorem 5.7** (*Missing combinations keep the choice alive*), **Theorem 5.28** (*If the schema allows it, prove it happens*), **Theorem 5.34** (*Two actions and fair coins still hit the wall*), **Theorem 6.7** (*Multistep certification is PSPACE-complete*).
- **What is proved:**
  - Saying an input or abstraction **matters** requires one witness: two admitted states that agree everywhere else yet need different optimal actions.
  - Saying it **does not matter** is a universal claim across every admitted state:
    - Single deletion on a compact Boolean product: **coNP-complete** (Theorem 5.5, even with 2 actions).
    - Within-budget selection with missing combinations (restricted domain): **$\Sigma_2^P$-complete** (Theorem 5.7).
    - Requiring positive probability for every declared reading (observation coverage): **$\Pi_2^P$-complete** (Theorem 5.28).
    - Two-action within-budget decisiveness under averaging: **$\mathrm{NP}^{\mathrm{NP}^{\mathrm{PP}}}$-complete** (Theorem 5.34).
    - Multistep (horizon) certification: **PSPACE-complete** (Theorem 6.7).
  - Tractable deletion requires explicit structure (a decomposition, symmetry, or declared hierarchy). Deleting an existing owner's abstraction destroys the certificate that made future audits tractable.
- **Empirical anchor:** On a frozen digit classifier, 11 input blocks suffice on held-out rows while 15 are necessary on the full product (4 conflicting pairs refute the smaller set). Across 7 control benchmarks (FrozenLake, CliffWalking, Blackjack, Tiger POMDP, etc.), dropping all sensors remains decisive while flipping **25%–100%** of optimal decisions.
- **Operational rule:** Never delete or flatten an existing abstraction on intuition ("cleaner", "simpler", "YAGNI"). Either supply the certificate covering the admitted domain or produce a concrete refuting pair; otherwise keep the declared structure.
