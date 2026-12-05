# Semantic Completeness for Correct Maintenance — Supplementary Material

Paper1 (TOSEM submission) supplement, converted to text: part 6 of 10. Read the parts in order. Figures and tables are PNG files in `figures/`.

let L(x, p) be a total computable Boolean rule saying whether class input x requires provider p. Computability here means execution by a finite program that terminates on every admitted input; no running-time or source-size bound is imposed. A generator is exact when it returns a finite list G(x) such that p ∈ G(x) iff L(x, p) = 1. Proposition 13.2 (Exact condition for complete provider-list generation) 126 . A total computable exact generator exists iff a total computable bound b(x) exists with L(x, p) = 1 =⇒ p < b(x). A fixed finite universe of possible providers supplies such a bound, uniformly over all future class inputs. Conversely, membership in any computably generated complete list is a total computable lookup rule. Proof. Given b(x), test L(x, p) for each p < b(x) and return the successful indices. Every test terminates and the bound covers every required provider. Given an exact generator, take one plus its largest returned index, or zero for an empty list. This is a computable bound. A fixed finite provider universe has a constant bound. For the converse, generate the finite list and test membership. The same input x drives each construction. The bound concerns which provider indices may occur. Knowing only how many providers a class needs does not suffice, even when that number is at most one. Proposition 13.3 (One possible answer per class still need not be listable) 127 . There is a total computable lookup rule whose required provider set is empty or a singleton for every input, but no total computable exact generator for those sets. Proof. Let the class input be a program e. Bounded universal evaluation decides whether e(0) has succeeded within fuel bound p. Define L(e, p) = 1 when evaluation first succeeds between bounds p and p + 1. Each query runs two bounded evaluations and terminates. Success persists as fuel increases, so there is at most one such p. A provider exists exactly when e(0) halts. An exact terminating list generator would decide halting by testing whether its output is empty, contradicting the halting theorem [Turing(1937)]. The Lean proof imports that undecidability theorem and checks the bounded lookup, uniqueness, halting equivalence, and contradiction. Thus finite lookup code can describe an unbounded family of finite required sets that no terminating complete-list generator computes uniformly. Each individual set still has a finite ancestry representation. The obstruction is producing the complete representation from the class input before use. Allowing ongoing enumeration or delegating unanswered queries to executable lookup changes that obligation. The result compares total algorithms for the same relation; it supplies neither a source-length advantage nor a new rung in the finite-relation ladder. It also leaves the Python runtime checks below distinct from the computability proof. Python descriptors can themselves be inherited. Their lookup-time computation does not imply an independently written route in each class. __getattribute__ customizes ordinary instance attribute access; implicit special-method lookup can bypass it [Python Software Foundation(2025c)]. Here H records ancestry, so computed routes absent from H remain in Rreq \ H even when one rule supplies them all. A comparison that includes programmable lookup in its measured mechanism must recompute H and the outside count. In either comparison, a rule needs inputs that distinguish every required answer; it cannot anticipate an independently changed requirement from unchanged inputs. Python correspondence. The artifact’s nominal_factorization/rule_based_factoring.py uses a separate executable example with two workflow capabilities: selecting items and choosing their destination. One family rule supplies both. Each arriving class has two declared Boolean requirements. The rule chooses the corresponding providers; each provider owns one shared descriptor value. Table 26 compares four executed routes through that same rule. The metaclass is also an ancestry generator, so the routes overlap in their mechanisms. The tests cover all four requirement combinations, absent attributes, independent provider updates, and 256 new class identities per route without a rule change. In the first two routes Python inherits the descriptors;

FDC1-3

FDC4-8

Route

How it supplies the required attributes

What changes for a new class

Metaclass

FamilyMeta computes provider bases during class creation.

The generated base list; the family rule stays fixed.

Generated ancestry

A factory passes the same computed bases to type.

The same base list, without a metaclass hook.

Bound descriptors

A factory binds the selected shared descrip- Generated attribute bindings; the descriptors in otherwise unrelated classes. tor providers stay fixed.

Programmable lookup

__getattribute__ uses the class’s declared requirements to read the selected provider.

A new class and its request; no provider bases or per-attribute bindings.

Table 26: One family rule, four Python routes. All four preserve separate class identities and use the same descriptor providers. Class creation and its required input still occur; an unchanged rule removes repeated wiring edits. the third binds those same objects directly. Consumer writes are rejected, keeping each value at its provider. A separate test shows that a callable returned for an explicit obj.__len__() lookup need not make len(obj) work. These executions check ordinary read-only attributes with nonconflicting names and immutable class requirements. Changing an existing class’s requirements requires refreshing a creation-time result; on-demand lookup instead reevaluates whichever inputs its rule reads. The executions accompany the abstract Lean results; they do not mechanize the complete Python data model. Two further executed variants read changing instance requirements. One inherits conditional descriptors; the other uses __getattribute__. Both switch attribute availability without changing class identity or bases. The descriptor code is inherited throughout; its predicate decides whether the requested value is available. Code reach and value availability are different queries. A creation-time ancestry example needs regeneration to follow the changed requirement, and recreating its class changes identity. Proposition 13.1 preserves abstract provider names; it supplies no live-object migration procedure. For chosen Rreq and a grouping of independently changing implementations, refactoring cannot change d↓ : separate repairs and one indexed rule for m disjoint crossings both leave m answers outside ancestry.128

13.3

Exactly when the rule must change

Suppose one input appears twice but needs different answers. Keeping the same rule throughout that interval is impossible. The converse also holds on a finite declared history: put a rule replacement inside every such interval, and each remaining segment admits one lookup function. Proposition 13.4 (Exact rule-revision count on a finite history) 129 . Fix inputs x0 , . . . , xn and required answers a0 , . . . , an in a nonempty answer space. Allow arbitrary lookup functions rt with rt (xt ) = at . Count a revision at t when rt+1 ̸= rt . For each i < j with xi = xj and ai ̸= aj , form the interval of possible revision positions {i, . . . , j − 1}. The minimum revision count equals the fewest positions meeting every such interval. In particular, one unchanged rule suffices exactly when equal inputs always require equal answers. If every consecutive pair has equal inputs and different answers, the minimum is exactly n. Proof. Without a revision between i and j, their rules are equal, contradicting the two different answers to the same input. Conversely, cut at any set of positions meeting every conflicting interval. Within each segment, equal inputs have equal answers; map each observed input to its required answer and give unobserved inputs an arbitrary default. Use that function until the next cut. This proves both the allowed-position criterion and equality of the minimum counts. In the last case every update position is required; storing the current answer in a constant function attains n. The minimum permits a finite lookup table built with the whole declared history available. Distinct inputs can therefore give zero revisions even when that initial table is large. The result bounds changes to

BWR1-2, BWR8-9, BWR12, SCT24-25, SDN13-17

RBF3-6, RBF8

the function; it does not promise a short program or predict unseen requirements. A real fixed family rule, as in the Python examples, supplies the stronger evidence that later answers follow from already declared information. Adding the update number to the input alone does not supply that information for free. In the operation-cover model above, a fewest-edit repair cannot contain a dispensable edit. Every edit is therefore the sole source of one dependency. Remove that edit and the dependency is uncovered. The one-edit omission plans are pairwise distinct, so a fewest-edit repair with m edits has exactly m distinct one-edit omission failures.130 For a fixed residual predicate b, C/≡b is the least decoder state; different optimal repairs can induce different b. Applying the construction to the complete relation gives repair-independent profiles ac ⊆ F . Put [c] ⊑ [c′ ] when ac ⊆ ac′ ; every answer-preserving hidden-consumer encoding preserves enough decoded answers to recover this order. Moreover, {f } ⊆ ac exactly when (f, c) ∈ R, recovering the canonical incidence matrix.131 Several class hierarchies realize this order. Ancestry supplying exactly the required pairs can chain providers of equal or nested scopes and add harmless internal comparabilities. It natively factors R through reachability. The typed direct multi-parent construction realizes every matrix; a one-parent factorization exists iff the scopes are laminar. The factored relation and optimal residue d↓ are canonical. Concrete hierarchies can refine that information object. An infinite relation has a finite implementation only through a finite presentation or generator, which then owns the answers it produces. Open-ended systems instead form unbounded sequences of finite states.

13.4

Checked kernels

The modules divide the proof work into identity, implementation supply, and shared infrastructure. Their prefixes identify those responsibilities. Paper1IT contains identity-over-time kernels, Paper1PL contains the programming-language and factorization kernels, and AbstractClassSystem supplies shared finite observation and computability infrastructure. EvolvingObservation proves the future-conflict equivalence, including the arrival-aware sentinel totalization onto a persistent carrier, greedy backdegree allocation, refinement preservation, terminal-coarsening control, and the adaptive pair merge used by the coarsening lower bound. HistoryViewDominance proves retained-name dominance across every indexed history, strict collision bounds, helper non-recovery, and normalized identity recourse, using the existing boundary-intent answer-preservation contract. FieldMenus proves the coordinate-and-parity field count, initial injectivity, exact direction-pair branch fibers, and complete union conflict graph. The probabilistic O(k) argument remains manuscript-level. OneDeletionStability proves the exact tight-contract result using a constructive parity-interval coloring of weighted current profile classes. DelegationCompression separates fact-aware forwarding from factoblivious holders, translates the latter exactly to and from all-ones rectangle covers, and injects every fooling family into the active holder population. BehavioralRewrite proves the stronger quotient statement used by the main text’s replacement-state result: when a decoder receives a fact and one residual code while the nominal consumer stays hidden, equality of complete answer columns is the unique coarsest answer-preserving identification. It also proves that every single-parent rewrite preserving required supply has ancestry gap at least d↓ even when its residual answers are computed intensionally, and gives the formal counterexample to a language-independent source-length bound. It also checks the canonical behavioral answer order, singleton incidence test, and fixed-description-model minimality claim for the declared model.132 RepresentationCanonicity groups states that permit exactly the same valid actions; this is the optimizer quotient. It proves that an encoding preserving all valid-action answers must distinguish any two different groups. For arbitrary binary answer columns, every answer-preserving projected carrier likewise refines the canonical column quotient; minimal answer-preserving carriers induce the same partition, support the same fiber-saturated answers, and have equivalent represented-state quotients. CarrierNonDichotomy then separates the required possession relation from its carrier. In an exact native representation, required implementation applicability (“should have”) is equivalent to implementation ancestry (native “has”). In an exact routed representation, the same membership is equivalent to native ancestry or an explicit route. Exact native and routed carriers therefore agree pair by pair, and an ancestry witness and the corresponding possession hold simultaneously. More directly, ancestry derives supplied applicability by the native branch of the supply mechanism, without using exactness. On every inherited pair, declaring ancestry and possession

BWR24

BWR14-18

BWR1-18

mutually exclusive therefore contradicts that derivation. This is the category error in “is-a versus has-a”; nominal membership and behavioral substitution are different relations.133 SemanticCompletionTax realizes a complete implementation requirement set as one valid action and proves that its optimizer quotient is exactly equality of required-provider columns.134 SemanticCompletionTax also supplies the elementary positive-atomic consequence relation, proves exact native supply equivalent to soundness plus completeness, and injects every native deficit into any outside workaround preserving exact supply. Its finite specialization preserves duplicate provider scopes and equates the least auxiliary decision count, the indexed laminar deletion minimum, and the independently defined universal delegation minimum. It checks the strict contract-only-to-one-parent improvement on every nonempty relation, the provider-preserving multi-parent/zero endpoint, and translates the dynamic signed repair bounds into native deficit and excess.135 NominalFactorization instantiates the observation, identity, ancestry, precedence, and population axes. It checks structural collapse, the baseline-relative comparison, independence of nominal node identity from ancestry, injectivity of answer-preserving providers on distinct applicability sets, both directions of the ancestry-only/laminarity theorem, canonical multi-parent derivation, nonempty external repair for every nonlaminar family, and provider-sensitive coloring of repair records. It derives a strict total provider order from the stated choice axioms and, under the separate ancestry-compatibility premise, proves that the order extends reverse ancestry. Applicability is represented extensionally as a set of distinct consumer sets. Normalizing equal scopes and restoring their multiplicities as weights preserves the exact objective; the executable audit expands the weighted witness back to typed provider and method facts.136 ProductResolution checks the commutation criterion for provider-first and scope-first lookup, key-column noninterference, and invariance under a declaration-empty nominal wrapper. It retains the selected provider– scope site with provider and scope orders fixed. A wrapper that recomputes C3 uses a different contract. IdentityDiscipline checks the fiber-union criterion, and BarrierComplexity checks finite collision search, the total-observer clock construction, and the many-one reductions. The arithmetical-hierarchy names and Python’s complete C3 algorithm are outside the Lean boundary. PartitionStateThreshold checks that one-state tag classes are independent in the induced partition matroid, that two-state adequacy is common independence and hence the matching condition in the bipartite incidence multigraph, and that the three-state four-declaration witness has exact snapshot price two and union lower bound four. TwoStateLineColoring proves Kőnig’s equality χ′ (H) = ∆(H) in this two-state form: B tags suffice for both states exactly when no same-looking group in either state has more than B members. The proof inserts one declaration at a time and exchanges two colors along an alternating walk.137 Priced resource

Upper witness

Lower witness

Permanent tags

proper coloring

clique

Delegation decisions

laminar retained family disjoint local conflicts

Fact-oblivious holders rectangle cover

13.5

fooling family

Executable audits

The Go programs reconstruct snapshot and cumulative direct-method profiles, retain departed endpoints, build the union graphs, and export proper colorings. The adversarial companion evaluates seven deprecation budgets and exports profile classes, admissible edges, weighted cliques, and entity colorings; a standard-libraryonly verifier rebuilds every edge and checks the matching certificates. In the Python study, retained-laminar families are directly checked upper witnesses, bounded FPT replay supplies independent exact lower bounds through ki ≤ 10. Lean-checked LRAT refutations supply exact lower bounds for the 7 larger primary or Closed-C3 components and the 59-holder cover. The Protocol Buffer miner asks protoc for descriptors at every measured mainline commit and separates deletion, reservation, reuse, redefinition, and message removal. The Python audit resolves the 20 pinned public class graphs selected by the locked population screen, computes the minimized single-parent gap component by component, and emits independently checked laminar-repair upper witnesses together with local-conflict, rectangle-cover, and fooling-family certificates. The TypeScript audit parses declaration closures without executing packages, retains release/profile witnesses

CND1-7

RCN1-11, SCT18

SCT1-32

NHF35-40

PST1-7

for every history edge, and checks matching coloring and clique certificates while keeping runtime-backed and declaration-only evidence separate. All four studies pin their source artifacts by repository revision or registry hash and export machine-readable records, generated LATEX counts, and focused tests.

Representative Language Encodings of the Factorization Gap

Language mechanisms answer several different questions: whether an object exposes a member, which declaration it denotes, where an implementation came from, which declarations satisfy a contract, and which definition wins. The same-looking-group criterion applies separately to each question below. Capability

Example query

Identity-dependent?

Required information

Conformance

Does x expose method m?

No, if constant on profile fibers structural profile

Identity

Is x the declaration selected Yes for structural clones earlier?

nominal handle

Provenance

Which declaration supplied m? Yes

nominal provider plus ancestry

Enumeration

Which declarations implement Yes in an open population T?

nominally scoped registry

Resolution

Which definition wins?

Yes when clones have different qualification, rejection, merge, providers or precedence

For implementation supply, ask whether the native mechanism records which code provider supplies each class. Ancestry retains that provenance through its paths. Surface syntax does not add a rung. A trait, module, or effect system that retains several provider edges is constrained multi-parent ancestry; a checked impl table, registry, embedded-field remainder, generator, or forwarding layer that stores individual incidences outside that graph is an outside workaround. Checking can establish exact supply, but it does not erase the answers it owns: one-parent ancestry still leaves at least d↓ , and no implementation ancestry leaves |Rreq |. At a crossing, preserving required supply and behavioral correctness still leaves a positive outside count under sound one-parent ancestry, so it does not attain correct maintenance. Formally, soundness plus an empty native deficit forces the carrier’s native scope to equal Rreq . The main paper’s complete-supply characterization gives a providerpreserving multi-parent presentation of the same relation. Different graphs can realize that relation; no unique graph topology is claimed. A carrier that computes incidences outside native provenance is therefore a separate workaround authority: it still owns the required incidences absent from native provenance.138 The class and trait entries follow their language references [ISO C++ Working Group(2023b), Ecma International(2006), ANSI Common Lisp(1996), Python Software Foundation(2025c), Barrett et al.(1996), Scala Project(2026a), Scala Project(2026c), Scala Project(2026b), R Core Team(2026)]. The interface and protocol entries follow their own specifications [Oracle(2025e), Microsoft(2026a), JetBrains(2026), Rust Project Developers(2026e), Apple(2026b), Apple(2026a), The Go Authors(2026b), Microsoft(2026f), Microsoft(2026e), Marlow(2010)]. Table 27: Representative native carriers for implementation applicability. These carriers locate the coordinatewise correct-maintenance capacities in the main-text mechanism table; precedence and separate answers remain part of each placement. Mechanism

C++ classes

Native applicability Code and state carrier supplied

Multiple nominal bases

Virtual bases share one base subobject; nonvirtual bases retain distinct subobjects

SCT37, RCN2, SCT18, NHF50

Precedence or constraint

Separate relation

Final-overrider rules, ambiguity rejection, and explicit qualification

The graph is native; shared-state identity is chosen per base edge.

Mechanism

Native applicability Code and state carrier supplied

Precedence or constraint

Separate relation

Multiple nominal Eiffel classes parents

rename, Retained parent clauses Features and state redefine, and carry derivation; from several parents select adapt adaptation records only conflicts explicitly genuine clashes.

CLOS classes

Multiple direct superclasses

Class precedence Slots and generic plus method methods are selection and organized separately combination

The class graph retains membership; generic-function methods retain provider applicability.

Multiple nominal base edges

Methods and descriptors; cooperative initializers may establish state on the shared instance

C3 linearization and cooperative super()

Facts derived from declared bases need no second applicability carrier; population enumeration remains separate.

Multiple contains superclasses

The object contains inherited slots; generic methods apply indirectly through superclass information

S4 method selection and compatible-slot constraints

Class metadata carries multiple superclass and state relations; generic-function tables carry method bodies.

Scala 3 traits

Multiple nominal traits

Trait-owned facts remain in the parent graph; Concrete members, Trait linearization type-class given values, and instances instead store a parameterized traits separate incidence.

Java interfaces

Multiple nominal interfaces

Default method bodies; no per-instance interface state

State-bearing facts and Most-specific population indices override, rejection, require another provider or qualified super or record.

C# interfaces

Multiple nominal interfaces

Default member bodies; no instance fields

State and noninterface Most-specific applicability remain implementation or outside interface compile-time error ancestry.

Kotlin interfaces

Multiple nominal interfaces

Method bodies and computed properties; no backing state

Required override Stored state and omitted and qualified applicability decisions super remain external.

Rust traits

Default methods; Native impl Trait autoderef supplies for Type incidence; target fields and one Deref target methods along one chain

Python classes

R S4 classes

Multiple superclass Haskell 2010 constraints and type classes explicit class–type instances

Coherence, orphan rules, visibility, and receiver constraints

Trait admission and target supply differ: dereferencing does not transfer the target’s trait memberships.

Instance declarations Superclass own admission; Default methods instances must superclass entailment from several classes; exist; at most one derives contract no instance state matching instance consequences. Stored state remains separate.

Mechanism

Native applicability Code and state carrier supplied Protocol-extension defaults; class state stays in the class hierarchy

Precedence or constraint

Separate relation

Requirement dispatch and specialized constrained extensions

Conformance declarations and extensions store the incidence separately from single class ancestry.

Swift protocols

Multiple protocol conformances

Go

Native Promoted methods embedded-field from embedded edges; structural values interface satisfaction

Ambiguous selectors remain unpromoted

Embedding natively carries field and method composition; interface conformance supplies no nominal provider identity.

TypeScript

Interface One implementation declarations are superclass; multiple erased; mixins structural interfaces generate implementation

Explicit class or mixin order and user resolution

Brands, mixin inputs, registries, or adapters retain identity and applicability outside structural compatibility.

Source sections for every main-table cell. Stateful supply follows instance fields; static storage supplies shared state with a different ownership relation. Each placement below concerns the named mechanism; precedence, visibility, and admission constraints remain in force. Python. Identity and nominal membership follow class declarations and bases; code and state follow class and instance attribute lookup [Python Software Foundation(2025c), Custom classes; Class instances]. C++. Named class declarations establish identity; base classes establish membership and supply both functions and data members [ISO C++ Working Group(2023b), [class.mi], [class.virtual]]. Scala. Classes and traits establish nominal identity and membership; concrete trait methods, values, and parameters establish multiple code and state providers[Scala Project(2026a), Classes; Traits][Scala Project(2026c)]. Java. Class declarations and implemented interfaces establish nominal identity and membership. Default methods supply code from multiple interfaces; instance fields follow one superclass chain [Oracle(2026), §§8.1, 8.1.4–8.1.5, 8.3] [Oracle(2025e), §§9.1.3, 9.3–9.4]. C#. Class declarations establish identity and one state-bearing base; implemented interfaces establish multiple nominal memberships and default bodies [Microsoft(2026b), §§15.2, 15.2.4, 15.5] [Microsoft(2026a), §§19.2, 19.4]. Rust. Struct and enum declarations establish nominal types; explicit impls establish multiple trait memberships and default bodies [Rust Project Developers(2026f), Rust Project Developers(2026e), Rust Project Developers(2026b)]. The reference’s Deref rules, field autoderef, and method candidatereceiver search establish one target chain for field and method supply [Rust Project Developers(2026d), Rust Project Developers(2026a), Rust Project Developers(2026c)]. Mutable access needs DerefMut; visibility and receiver constraints still apply. One target declaration supplies the target’s member set, so individual fields need no forwarding declarations. Go. “Type identity” establishes named types; “Interface types” and “Uniqueness of identifiers” establish structural admission and package-scoped unexported method keys. “Struct types” and “Selectors” establish multiple embedded-field and promoted-method supply[The Go Authors(2026b)]. Embedding can propagate an unexported-method key: a seal is not an absolute prohibition on implementers outside the declaring package.

TypeScript. “Type Compatibility” and “Symbols” establish structural identity and retained brands; interfaces are structural and erased [Microsoft(2026f), Microsoft(2026e)]. “How Does A Mixin Work?” composes class-expression factories along one superclass chain. “Alternative Pattern” copies prototype descriptors and requires separate type declarations [Microsoft(2026d)]. Descriptor copying creates replicas; class-expression factories instead retain their superclass edges. Provider-preserving crossings and replica disagreement remain distinct questions. Haskell 2010. Sections 4.2.1 and 4.2.3 establish nominal data types; Sections 4.3.1–4.3.2 establish superclass constraints, explicit instances, and default methods, without data inheritance[Marlow(2010)]. Supplying versus using a native carrier. For Haskell, use type constructors as consumers and typeclass constraints as contracts. An instance declaration establishes a class–type membership answer; the superclass DAG then entails its superclass constraints. Each required superclass instance must already exist: entailment uses that declaration. Default class methods supply code when an instance omits the corresponding binding. Admission, superclass entailment, and implementation supply therefore have distinct authoritative declarations, just as membership and supply do in the main model [Marlow(2010), §§4.3.1–4.3.2]. Implementing a sound native carrier is itself engineering work. Retrofitting one into a runtime whose verifier, layout, dispatch, reflection, serialization, ABI, and interlanguage contracts assume a technical limitation can be harder than supplying it initially. The CLR design notes make this distinction concrete: runtime support is what makes inheritance type-safe and interoperable across languages, while field-bearing multiple inheritance was not standardized because languages give it different semantics [Microsoft .NET Runtime Team(2026)]. This engineering cost belongs to implementing the carrier; once supplied, the carrier derives the same required relation regardless of that setup price. The compensation ledger can aggregate this boundary. Let KL (T ) collect the platform-specific cost of implementing, standardizing, and maintaining the carrier through horizon T , and let project j otherwise pay cumulative workaround burden qj Bj (nj ). Ignoring terms shared by both choices, supplying the carrier is cheaper once X KL (T ) < qj Bj (nj ). j

The inequality does not assert that a platform has reached that threshold. It states where the costs belong: KL (T ) prices the mechanism’s implementation; Bj prices the downstream answers left to each program while it is absent. Neither term changes its derivation capacity after it is supplied. Documented industrial artifacts. The primary sources below record shipped mechanisms and API behavior. The last column classifies each documented fact under the paper’s definitions; it does not infer why the platform adopted it or estimate prevalence. The tooling law fixes the accounting: a registry, adapter, generator, or forwarding workaround preserving required supply with one-parent ancestry owns at least the d↓ pairs missing from ancestry. Native multi-parent ancestry can leave no such deficit, so that workaround layer need not exist. Retaining overreach instead needs unwanted-supply removal or admits invalid states. These mechanisms show that a diamond is a topology. Shared state and provider conflicts require separate policies. C++, Eiffel, CLOS, Python, and Scala carry broad implementation applicability in ancestry. Java, C#, Kotlin, Rust, and Swift carry useful behavior incidence through interfaces, traits, conformance, and default implementations while keeping other resources in separate carriers. Java and C# added these subsets later: Java 8 introduced default methods for interface evolution and binary compatibility, and C# 8 introduced default interface members [Oracle(2014), Microsoft(2026c)]. Kotlin interfaces supplied method bodies from 1.0 [JetBrains(2016), Isakova(2020)]. PHP 5.4 traits also supply properties, adding state to their method supply [PHP Development Team(2012), PHP Documentation Group(2026)]. Java and C# move method bodies into multiple nominal providers while leaving instance state elsewhere. They add behavior carriers without adding full state-bearing multiple class ancestry. Go and TypeScript make the separation especially visible. For any declared mapping from a concrete construct to provider–consumer judgments, the canonical-quotient proposition determines from Rreq which consumers need different providers and must remain distinguishable. The table does not assert that conformance, behavior, and state use identical role mappings across languages. Memory layout, compilation, dispatch latency, comprehensibility, and testing remain separate coordinates.

Artifact

Primary-source fact

Classification in this model

Java 8 and C# 8 interface defaults

Both platforms later added method bodies to nominal interfaces; their specifications resolve or reject competing defaults [Oracle(2014), Microsoft(2026c), Microsoft(2026a)].

Multiple nominal contracts became native implementation providers. The provider edges move method answers into a checked carrier; instance state remains elsewhere.

Java AbstractCollection

Oracle calls it a “skeletal implementation” that minimizes the effort to implement Collection; its default add throws UnsupportedOperationException [Oracle(2025b)].

A companion one-parent class supplies implementation that the interface does not. The optional-operation exception fulfills the documented contract, so its implementation keeps the superclass promise.

Java Collection

The interface documents constructor conventions it cannot enforce and marks operations optional; unsupported implementations throw an unchecked exception [Oracle(2025c)].

Contract membership alone does not derive the constructor or operation applicability relation. Each implementation or permitted exceptional result still needs a provider; disabling a promised operation would violate the contract.

Java Properties

Inherited Hashtable.put admits non-String keys or values even though property entries are specified as strings; later store, save, propertyNames, or list calls can fail [Oracle(2025d)].

The parent exposes behavior outside the narrower valid relation. The documented failing states arise because inherited operations admit invalid values.

Java Timestamp

Oracle states that the Date edge denotes implementation rather than type inheritance and documents asymmetric equality between the two classes [Oracle(2025a)].

Implementation reuse and substitutability are different relations. One parent edge carries the first while exposing an invalid instance of the second.

Eclipse adapter registry

IAdapterManager maintains a registry of factories; plug-ins can register adaptable-class– adapter pairs in code or through an XML extension point [Eclipse Foundation(2026a), Eclipse Foundation(2026b)].

The registry is an outside workaround authority. It owns the applicability pairs that class ancestry does not derive.

Table 28: Primary-source instances of the carrier, replacement, overreach, relation-splitting, and externalauthority cases. The classification is a consequence of the fixed-relation model: shipped behavior determines the case, and the platform’s reasons for choosing it are a separate historical question.

Pinned availability snapshot. The artifact records the July 2026 TIOBE top ten and the classification boundary in experiments/language_capacity_census. Python, C++, and R expose the state-bearing multi-parent coordinate; seven entries do not, including C and SQL, which have no class-inheritance mechanism on this coordinate [TIOBE Software BV(2026), R Core Team(2026), Ecma International(2026), Microsoft(2021)]. This census locates available native capacity: projects can keep a relation in ancestry only where that capacity exists. Usage and adoption ask which available designs projects actually choose.

Full Lean Handle Ledger

This supplement provides the complete Lean handle ledger cited by the manuscript. Unused numeric IDs are intentionally omitted. IDs are stable and sparse. It includes every handle identifier, declaration name, and source module path. Table 29: Lean handle index. ID

Lean Handle / Source

ACF1

Ssot.AccountingCharacterization.positive_sets_preserve_crossings Paper1PL/AccountingCharacterization.lean

ACF2

Ssot.AccountingCharacterization.finite_declaration_positive_floor Paper1PL/AccountingCharacterization.lean

ACF3

Ssot.AccountingCharacterization.every_nonempty_set_is_crossing_residual Paper1PL/AccountingCharacterization.lean

ACF4

Ssot.AccountingCharacterization.preserves_all_crossings_iff_positive Paper1PL/AccountingCharacterization.lean

AGP1

Ssot.AncestryGapProbability.zeroGap_iff_regionMinimum_zero Paper1PL/AncestryGapProbability.lean

AGP2

Ssot.AncestryGapProbability.mass_total Paper1PL/AncestryGapProbability.lean

AGP3

Ssot.AncestryGapProbability.exact_zero_gap_probability Paper1PL/AncestryGapProbability.lean

AGP4

Ssot.AncestryGapProbability.zero_gap_bounds Paper1PL/AncestryGapProbability.lean

AGP5

Ssot.AncestryGapProbability.zero_gap_isTheta Paper1PL/AncestryGapProbability.lean

AGP6

Ssot.AncestryGapProbability.zero_gap_tendsto_zero Paper1PL/AncestryGapProbability.lean

AGP7

Ssot.AncestryGapProbability.mass_complement Paper1PL/AncestryGapProbability.lean

AGP8

Ssot.AncestryGapProbability.exact_crossing_probability Paper1PL/AncestryGapProbability.lean

AGP9

Ssot.AncestryGapProbability.independent_crossing_probability Paper1PL/AncestryGapProbability.lean

APC1

Ssot.PublicApiContract.public_pair_has_client_witness Paper1PL/PublicApiContract.lean

APC2

Ssot.PublicApiContract.public_resolution_preservation_forces_supply Paper1PL/PublicApiContract.lean

ARI1

Ssot.NativeCapacityLadder.fourBindings_threeNativeSlots_leave_oneOutside Paper1PL/NativeCapacityLadder.lean

AVG1

Ssot.AverageCaseAncestryGap.twoOwner_crossing_iff_regions_nonempty Paper1PL/AverageCaseAncestryGap.lean

AVG2

Ssot.AverageCaseAncestryGap.twoOwnerRegionMinimum_le_gapCost Paper1PL/AverageCaseAncestryGap.lean

AVG3

Ssot.AverageCaseAncestryGap.twoOwnerGap_exact Paper1PL/AverageCaseAncestryGap.lean

AVG4

Ssot.AverageCaseAncestryGap.RowColumnRepair.no_big_double Paper1PL/AverageCaseAncestryGap.lean

AVG5

Ssot.AverageCaseAncestryGap.rowColumnGap_lowerBound Paper1PL/AverageCaseAncestryGap.lean

ID

Lean Handle / Source

AVG6

Ssot.AverageCaseAncestryGap.canonicalRowColumnRepair_gapCost Paper1PL/AverageCaseAncestryGap.lean

AVG7

Ssot.AverageCaseAncestryGap.rowColumnGap_exact Paper1PL/AverageCaseAncestryGap.lean

BAP1

Ssot.BehavioralApplicability.BehavioralBoundary.behavioralSubstitution_iff_reachableInvalid_eq_ empty Paper1PL/BehavioralApplicability.lean

BAP2

Ssot.BehavioralApplicability.BehavioralBoundary.behavioralSubstitution_iff_forall_reachable_ valid Paper1PL/BehavioralApplicability.lean

BAP3

Ssot.BehavioralApplicability.noProductViolation_iff_productCorrect Paper1PL/BehavioralApplicability.lean

BAP4

Ssot.BehavioralApplicability.behavioralCorrect_does_not_imply_exactApplicability Paper1PL/BehavioralApplicability.lean

BAP5

Ssot.BehavioralApplicability.exactApplicability_does_not_imply_behavioralCorrect Paper1PL/BehavioralApplicability.lean

BAP6

Ssot.BehavioralApplicability.minimumGap_le_behaviorallyValidExactSingleParentSystem_gap Paper1PL/BehavioralApplicability.lean

BAP7

Ssot.BehavioralApplicability.behaviorallyValid_crossing_still_has_positive_ancestryGap Paper1PL/BehavioralApplicability.lean

BAP8

Ssot.BehavioralApplicability.BehavioralBoundary.subset_iff_preserves_every_property Paper1PL/BehavioralApplicability.lean

BAP9

Ssot.BehavioralApplicability.BehavioralBoundary.behavioralSubstitution_iff_preserves_every_ valid_property Paper1PL/BehavioralApplicability.lean

BAP10

Ssot.BehavioralApplicability.noProductViolation_iff_exactApplicability_and_propertyPreservation Paper1PL/BehavioralApplicability.lean

BAP11

Ssot.BehavioralApplicability.noProductViolation_of_exactApplicability_and_certificates Paper1PL/BehavioralApplicability.lean

BAP12

Ssot.BehavioralApplicability.SoundBehavioralProofMethod.certifies_iff_behavioralSubstitution Paper1PL/BehavioralApplicability.lean

BAP13

Ssot.BehavioralApplicability.SoundBehavioralProofMethod.complete_methods_certify_iff Paper1PL/BehavioralApplicability.lean

BAP14

Ssot.BehavioralApplicability.fiberLocalCorrect_iff_of_equiv Paper1PL/BehavioralApplicability.lean

BAP15

Ssot.BehavioralApplicability.hidden_laminar_crossing_requiredIncidence_card_eq Paper1PL/BehavioralApplicability.lean

BAP16

Ssot.BehavioralApplicability.hiddenRequiredPairEquiv_preserves_required Paper1PL/BehavioralApplicability.lean

BAP17

Ssot.BehavioralApplicability.hiddenRequiredPairEquiv_preserves_behavioralSubstitution Paper1PL/BehavioralApplicability.lean

BAP18

Ssot.BehavioralApplicability.fiberLocal_behavior_cannot_determine_ancestryGap Paper1PL/BehavioralApplicability.lean

BAP19

Ssot.BehavioralApplicability.fiberLocal_behavior_same_result_different_ancestryGap Paper1PL/BehavioralApplicability.lean

BAP20

Ssot.BehavioralApplicability.MethodContract.substitution_iff_preserves_promised_calls Paper1PL/BehavioralApplicability.lean

BAP21

Ssot.BehavioralApplicability.MethodContract.contract_preserving_override Paper1PL/BehavioralApplicability.lean

BAP22

Ssot.BehavioralApplicability.MethodContract.disabling_promised_call_violates_substitution Paper1PL/BehavioralApplicability.lean

BAP23
