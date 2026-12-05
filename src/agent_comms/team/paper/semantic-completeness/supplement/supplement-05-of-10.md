# Semantic Completeness for Correct Maintenance — Supplementary Material

Paper1 (TOSEM submission) supplement, converted to text: part 5 of 10. Read the parts in order. Figures and tables are PNG files in `figures/`.

an instance method’s receiver and setattr(receiver, ...); it excludes reads, class/static methods, nested function scopes, and annotation-only declarations. Empty slots and an initializer that only calls super() do not qualify by themselves; inherited state does. Ancestry follows the extraction’s locally resolved graph; unresolved external bases supply no inferred state. It classifies the archived optimal repair choices; it does not minimize or maximize state-bearing pairs over all optima. python_factorization_audit/provider_state_audit.py verifies each pinned wheel and source digest against the archived case, resolves every externalized provider, retains its state-source declarations, and derives both the report and manuscript counts from them. Proposition 9.1 (Restricting provider rows bounds the stateful gap) 114 . Let Fstate be the providers carrying instance state under the rule above. Restrict any sound laminar retention to those rows. It stays laminar, so its missing pairs bound d↓ (Rreq |Fstate ) from above. In the archived primary repairs this gives d↓ (Rreq |Fstate ) ≤ 356. Proof. Every pair of retained rows already nests or is disjoint. Removing other rows preserves that property; its missing cells are exactly the original missing cells whose provider is retained. The minimum cannot exceed this feasible cost. Reoptimizing the full state-bearing subrelation gives the independently certified aggregate minimum 236. The 356 state-bearing pairs in the original full optimum give a feasible upper bound; reoptimization includes all qualifying rows, including those with no original outside pair. State detection uses the same declaration scan and locally resolved ancestry as the annotation above; a positive instance write resolves statefulness even if a slots expression is not statically evaluated. At fixed provider/state carriers and sound ancestry, this is a lower bound for Table 27’s one-stateful-chain placement: optimistically granting every other provider free default-method supply cannot remove the stateful rows’ laminar obstruction. Defaults that cannot express an additional provider can only increase the cost [Oracle(2025e)]. Every translation preserving these provider/state carriers and sound one-chain supply must meet this bound. Provider grouping also retains methods that never access state. 9.8.3

Recovering unique concrete bodies among abstract declarations

The earlier frozen extraction rule dropped a lookup whenever its most-derived declaration set was incomparable. The strengthened rule first removes abstract declarations from that set. It attributes the lookup when exactly one concrete declaration remains and still declines to guess when two concrete declarations compete. Thus the rule changes candidate supply without inventing a winner. The artifact reruns both rules from the same locked wheels, loading the earlier frozen rule from its retained source bytes and comparing normalized implementation–class relations by SHA-256 digest. It recovers 37 method lookups and reduces recorded ambiguities from 1008 to 971. Nineteen of twenty relations are identical to that earlier frozen-rule baseline. In opentelemetry-api, six recovered lookups add three implementation–class pairs; an exact rerun leaves its gap at one. Consequently all reported optima and every LRAT-backed relation remain unchanged, while the primary aggregate relation grows by three pairs. The complete 20-project comparison is archived in generated/python_extraction_strengthening/results.json; Table 17 shows the seven named end-to-end checks. Figure 3 gives the boundary case in which recovery can change the relation. The concrete provider sets are {Value, Pointer} for owner and {Value, Interface} for attach, so their exact gap is one. Attributing AttachMixin.attach through Value does not require choosing it over Receiver.owner: the members differ. 9.8.4

Run the analyzer on another input

From the artifact root, python3 -m pip install ./experiments installs ancestry-gap. It accepts Python source without importing its code, or a user-declared finite implementation–class relation: ancestry-gap python /path/to/package --out gap.json ancestry-gap relation requirements.json --out declared-gap.json ancestry-gap verify gap.json

SRA1-2

Project

Stateful providers

Pairs

Projected upper

Exact gap

botocore

aiobotocore

anyio

httpx

pip

google-auth

opentelemetry-api

SQLAlchemy

openai

openpyxl

awscli

oauthlib

networkx

redis

Werkzeug

GitPython

azure-core

azure-identity

fonttools

gitdb

Table 16: State-bearing provider rows, with fixed identities, scopes, and sound ancestry. The upper column restricts the primary repair; the exact column reoptimizes this subrelation. Components of gap at most 10 use exhaustive replay; larger ones use Lean-checked LRAT. The report contains the relation and its size |R|, source hashes and declaration locations, omissions, a feasible outside repair, and crossing witnesses. Matching independently checked lower and upper bounds establish an exact gap; otherwise the report retains their interval. CP-SAT status is separate from independent verification. The verifier rechecks feasibility and disjoint crossing witnesses and, where needed, reruns the four-way search under a declared node limit. Reaching that limit reports incomplete verification. New inputs use feasibility, packing, and bounded exhaustive search; larger archived instances add Lean-checked LRAT certificates. The installed examples have |R| = 4 and d↓ = 1; the tool guide defines the input format and scope. 9.8.5

External-route syntax control

The control reuses the complete population lock and selects every parsed wheel with at least 50 locally parsed classes and zero locally resolved multiple-parent classes, before scanning routes. This gives 25 projects. The scanner records a pair (field.member, c) when a method or property named member, declared directly on class c, accesses or calls self.field.member in its body. It compares roles only when they share the same field name. An independent verifier reparses all eligible wheels, checks wheel and source digests, reconstructs every role set, and checks the selected crossing regions. Table 18 lists one lexicographically first route-spelling crossing per project with such a crossing; every listed consumer declaration has at most one syntactic base. This grammar groups matching route spellings. Resolving provider identity also requires inherited forwarding and receiver domains. The pinned follow-up checks all 23 selected route-pair candidates. Pydantic’s selected crossings disappear when inherited members are included; httpcore’s matching spellings cross distinct receiver domains and optional adapters; BigQuery’s selected spellings resolve to distinct job-specific getter

recovered lookups ambiguities current |R|

Project

current digest

anyio

26–2

209 bf416f56e946

pip

58–58

329 ae8b9f97449f

SQLAlchemy

564–564

5813 edaf3d43cb48

redis

170–170

755 c2a2f0fb54e3

Werkzeug

57–57

97 3851d5a0efb2

azure-core

37–30

130 7d8926ffab9e

fonttools

26–26

763 eb798fe60ea0

Table 17: Frozen-rule versus strengthened-rule extraction. “Ambiguities” is before–after. Equal relation digests are recorded in the complete JSON; the displayed digest is the strengthened relation’s SHA-256 prefix. class Receiver : def owner ( self ): ... class AttachMixin : def attach ( self ): ... class Value ( AttachMixin , Receiver ): pass class Pointer ( Receiver ): def attach ( self ): ... class Interface ( AttachMixin ): def owner ( self ): ...

Figure 3: A five-class abstract/concrete boundary witness. Coverage is forced when one incomparable candidate supplies the queried member; genuinely competing concrete declarations remain unattributed. providers. No selected candidate therefore establishes a shared-provider crossing. The control shows that matching route spellings can name distinct providers or hide inherited routes. Seeded forwarding recall. The same scanner finds 21 of 21 locked AnyIO provider–consumer pairs rewritten as direct self.field.member declarations, matching all 31 member declarations. Pair recall requires every listed member to match. The experiment retains the original ancestry, fixing a positive control for the scanner’s declared syntax. Optimal repairs and naturally occurring forwarding require their own resolved inputs. Joint witness execution binds 18 pairs; three abstract-class wrappers are shadowed by concrete wrappers. Both original and seeded witness suites pass, the full upstream suite is outside this syntax control. The artifact records per-declaration scanner matches, selected-provider binding traces, witnesses, source hashes, and the JSON from which manuscript counts are derived. Project

left member

right member

left only both right only syntax gap

pydantic

fragment

host

httpcore

aclose

get_extra_info

google-cloud-bigquery clustering_fields field_delimiter

Table 18: Route-spelling crossings among 3 of 25 size-qualified zero-local-MI wheels. Each row’s two member spellings share the field name recorded in the verified JSON. The final column applies the two-role formula min{N10 , N11 , N01 } = 1 to this syntactic relation. Provider resolution rejects every candidate: matching spellings either use distinct providers or omit inherited routes, which resolves the apparent crossings.

9.8.6

Java forwarding check

A fixed three-library check scans Apache Commons Collections 4.5.0, IO 2.20.0, and Lang 3.18.0 source releases. Its direct-declaration grammar records same-named calls through a resolved instance field with unchanged arguments, preserving the field’s declaring identity and written method signature. Collections has one crossing pair in that declared relation; the other two libraries have none. The candidate concerns entrySet and put in AbstractInputCheckedMapDecorator, FixedSizeMap, and PredicatedMap. However, PredicatedMap inherits the first route. An exploratory sensitivity including inherited routes through the nearest local method declaration removes the candidate and detects no crossing in the three libraries. The source hashes, complete route reports, exclusions, and replay commands retain both analyses. This check supplies no positive Java semantic witness: direct declarations omit inherited capabilities, and the expanded grammar still omits accessor-mediated and unresolved routes. Complete requirement shape remains unmeasured.

9.9

Python factorization results and certificates

The main MRO-invariant projection keeps only a unique most-derived concrete provider. A separate sensitivity applies standard C3 when every explicit transitive base resolves within the parsed source. It measures 196 external pairs among 4,345 incidences, compared with 164 among 4,288 under the invariant projection on the identical consumer carrier. For the largest SQLAlchemy component, the invariant projection retains zero multi-provider selector sites but omits 536 MRO-sensitive lookups among its consumers. Its fully local Closed-C3 subcomponent contains 92 providers, 183 consumers, and 1,173 pairs. C3 resolves 71 conflict sites there, and its exact one-parent gap is 139; hence the matched coordinates are (71, 139). Because 139 exceeds the FPT replay ceiling of 10, exactness here is proved by an independent LRAT refutation checked in Lean together with the feasible 139-pair retained-laminar witness. The remaining sites depend on bases outside the parsed wheel boundary. Across the project the invariant projection omits 564 such lookups. Thus (0, 520) and (71, 139) are separate matched measurements on the conservative and locally C3-closed relations, respectively. Their gap fractions are 520/4,831 = 10.8% and 139/1,173 = 11.8%; the corresponding conflict counts are zero and 71. Each counterfactual retains the measured provider–consumer relation and allows arbitrary reparenting, synthetic factor nodes, and optimal forwarding. An independent checker reparses the source and verifies each wheel digest and retained-laminar upper witness. For every component with ki ≤ 10, the four-way FPT replay proves the matching lower bound. For the other 7 components, a decision CNF asks whether one fewer deletion suffices, CaDiCaL emits an LRAT refutation, and Lean validates that proof against the CNF. Lean generates every checked gap CNF from the recovered finite relation and bound; completeness is proved (a laminar retention within budget implies satisfiability). Source extraction remains external. Exhaustive small-instance tests agree with brute-force gap on the families stated in the artifact. For the holder bound, Lean checks an intersection-closure certificate, derives all 109 maximal rectangles, generates the 58-holder decision CNF, and checks its LRAT refutation. CP-SAT’s OPTIMAL status cross-checks the search; the generated CNF, repair-to-satisfiability proof, and checked refutation establish the lower bound independently. For the Closed-C3 component, a separate 122-crossing packing makes the Lean-native refutation compact; Lean checks it against the same recovered family as the archived Python/PySAT cross-check. For the 520-pair component, a separately generated packing contains 496 incidence-disjoint crossings. Every laminar repair deletes at least one incidence from each crossing, leaving only 23 further deletions available under the strict 519 budget. Lean checks the packing, generates the packing-factored residual CNF, proves that every repair within the strict budget satisfies it, and checks its LRAT refutation. Python supplies only the recovered relation and packing candidate; neither is accepted without the corresponding Lean-side checks. The JSON also contains rectangle covers, fooling families, and component-level search statistics. The random comparison swaps provider–class pairs in each project’s recovered requirements. It preserves each provider’s class count and each class’s provider count, as well as |F |, |C|, and |R|. Consecutive samples are separated by 20 accepted switches per incidence and use the fixed seed recorded in the report. For each sample, disjoint local crossing witnesses give a verified lower bound; the null run does not invoke CP-SAT and therefore does not label those bounds as exact optima. Across 20 samples, the observed aggregate gap 739 is below every aggregate null lower bound (1,522–1,568). Samples follow the fixed swapping procedure on recovered requirements; uniform sampling over all such graphs is not established.

Project, component

Providers Classes Pairs Objective Bound Status

AnyIO, 0

21 OPTIMAL

google-auth, 0

11 OPTIMAL

SQLAlchemy, 3

728 4831

520 OPTIMAL

SQLAlchemy, C3 max

183 1173

139 OPTIMAL

SQLAlchemy, 51

11 OPTIMAL

redis, 2

87 OPTIMAL

azure-identity, 1

13 OPTIMAL

Table 19: Archived OR-Tools CP-SAT 9.15.6755 search results for the seven components with independent Lean-checked LRAT lower bounds. Primary component indices are zero-based; “C3 max” is the maximum-gap fully local Closed-C3 subcomponent. The independent checker reparses each retained-laminar witness. The archived solver status is not a premise of exactness. Declared tolerance: a third cell value. A pair can be required, forbidden, or tolerated. A tolerated pair may be inherited or omitted without charge; the gap is minimized over this declared three-valued relation. Table 20 measures overreach tolerance: the optimizer chooses up to k extra classes per implementation. Every specific declaration within that budget restricts this choice, so its solver lower bounds apply to every declaration at the stated budget. These bounds rely on the optimizer; the primary exact optima additionally have independently checked replay or refutation certificates.115 Omission tolerance has no measured row. Its loss is nevertheless bounded: let T ⊆ Rreq mark recovered pairs that may be omitted, while remaining legal to inherit. Write dT =

min

H⊆Rreq H tree-shaped

|(Rreq \ H) \ T |.

Deleting T from the legal supply relation is a different operation and can raise the gap (main-text Proposition 5.1). Lemma 9.2 (Omission tolerance saves at most one answer per tolerated pair) 116 . For finite Rreq and T ⊆ Rreq , dT ≤ d↓ (Rreq ) ≤ dT + |T |. Proof. An optimal sound hierarchy for the original relation remains admissible, and tolerance only removes charges, proving the first inequality. Conversely, take a minimizing hierarchy H for dT . Its original missing pairs are the charged misses and at most |T | tolerated misses, so d↓ (Rreq ) ≤ |Rreq \ H| ≤ dT + |T |. Lean also checks attainment of the finite minimum and the inclusion of every declared overreach choice in its budgeted search space. Thus reducing the certified original gap 739 by m through omission tolerance requires declaring at least m recovered pairs dispensable.117 Nineteen separate-method relations cross; only aiobotocore stays zero in both provider and method inputs. Solver-dependent method bounds 3,864–12,276 span 4.04–12.84% of 95,621 method–class pairs.

TOL5, TOL6

TOL1-4

TOL7

Sensitivity

all projects SQLAlchemy (dom. comp.)

No specification slack (t = 0)

739–739

520–520

At most one extra consumer per role

390–673

219–500

At most two extra consumers per role

308–632

172–483

At most five extra consumers per role

150–608

75–483

Unit-cost forwarding plus removal

646–718

439–511

Table 20: Specification and removal sensitivities. Each interval gives a solver lower bound and a checked supply-repair upper bound. The SQLAlchemy column tracks its dominant component (base 520 of the 547 full-project gap; full-project unit-cost removal is 465–537). For unit removal cost, the aggregate upper repair contains 686 forwarded pairs and 32 removed pairs. Table 22: Method-slot sensitivity by project. The method gap is the pinned solver optimum when the reported status is OPTIMAL; otherwise the entry is the checked lower–upper interval. Solver optimality remains inside the declared trust boundary. Project

provider gap method pairs method gap

status

botocore

1,289

OPTIMAL

aiobotocore

OPTIMAL

anyio

OPTIMAL

httpx

OPTIMAL

pip

1,740

OPTIMAL

google-auth

OPTIMAL

opentelemetry-api

OPTIMAL

SQLAlchemy

52,642 1,492–9,904 FEASIBLE

openai

9,671

OPTIMAL

openpyxl

4,735

OPTIMAL

awscli

4,232

OPTIMAL

oauthlib

OPTIMAL

networkx

1,932

OPTIMAL

redis

11,113

1,592

OPTIMAL

Werkzeug

OPTIMAL

GitPython

OPTIMAL

azure-core

OPTIMAL

azure-identity

OPTIMAL

fonttools

3,558

OPTIMAL

gitdb

OPTIMAL

Source extraction parses packages without importing or executing them. The parser resolves module-local declarations, aliases, imports, relative imports, and re-exports. Two selected projects have k = 0. Syntactic MI can therefore coexist with a tree-shaped provider relation. A positive independently checked crossing

Project

|C| impl.-MI |F |

|R| 1st parent gap gap/|R| max gap |C/≡b |

SQLAlchemy

176 390 5813

redis

30 111

anyio

fonttools

azure-identity

3,591 547

9.41%

89 11.79%

21 10.05%

22 114

1.83%

13 17.11%

google-auth

6.25%

GitPython

8 15.38%

azure-core

6.15%

Werkzeug

6.19%

gitdb

4 10.26%

botocore

1.13%

openpyxl

0.54%

awscli

8 122

0.39%

networkx

1.49%

httpx

3.51%

openai

35 2370

2,309

0.08%

opentelemetry-api

2.38%

oauthlib

0.78%

aiobotocore

0.00%

pip

0.00%

Table 21: All 20 within-project no-MI counterfactuals for the MRO-invariant provider relation. The fact granularity is one nominal provider bundle; the generated first-parent column sums to 8,792; the gap d↓ (A) is the exact number of provider–consumer pairs that must leave ancestry; the final column counts distinct answer columns on the full consumer carrier, including the all-zero column. lower bound certifies nonlaminarity of the measured MRO-invariant relation; FPT replay or Lean-checked LRAT refutations prove the provider-level optimum magnitudes. Undocumented maintainer intent, source lines, and runtime operations remain outside these results. Weighted and fixed-forest factorization objectives. Let A◦ contain the distinct applicability scopes and let m(S) count independently factorable roles with scope S. Equal-scope roles share an optimal retained scope, so the indexed objective is X min m(S)|S \ S nat |. nat ◦ S ⊆S (S∈A ) S∈A◦ {S nat :S∈A◦ } laminar

This is the weighting used by the provider-bundle and independently factorable method-slot audits. Facts P needed by nonoverlapping groups of classes form independent components, so d = k and the artifact’s ↓ i i P componentwise FPT running time is i O(4ki |Fi |2 |Ci |). If a candidate forest T is fixed, each fact instead chooses its largest fitting descendant set independently:  X dT↓ (A) = |Af | − max | descT (v)| . f

descT (v)⊆Af

Once descendant sets are known, this takes O(|F ||T |). Enumerating relation-level forwarding stubs is then mechanical. Their behavioral integration, review, and validation remain outside this objective. Choosing the tree, including reparenting and factor nodes, is the global search below.118 For a finite required table, checking pairs of sets decides whether one parent suffices. Chen et al.’s deletion-flip problem uses the same complete 0/1 character matrix and permits only removing present pairs. Their M-free graph condition says exactly that the required sets are tree-shaped; their Theorem 2.2 gives this equivalence and Corollary 3.1 proves deletion-flip NP-complete, already on complete inputs [Chen et al.(2006)]. This directly classifies our deletion-only decision problem, without transferring hardness from their separate two-direction minimum-flip problem. A local crossing has four present pairs and two absent pairs. Their Theorem 5.1 branches on the four deletions for deletion-flip, or on all six changes for minimum-flip. With Gusfield’s crossing finder, their deletion algorithm runs in O(4d↓ |F ||C|). The artifact instead checks each role pair directly and scans its classes, giving O(4d↓ |F |2 |C|). Lean proves that every deletion-only repair must take one of the four branches.119 Exhaustive search returns a minimum tree-shaped result. When every required set has size two and no two are identical, the full sets retained by a repair form a matching: two distinct full sets sharing a class cross. Each remaining set can retain one class without creating a crossing. Hence d↓ = |F | − ν, where ν is the maximum matching size of the graph whose edges are the required sets. Duplicate sets give edge weights equal to their multiplicities and replace ν by the maximum matching weight. These size-two inputs are polynomially solvable; the argument here is a manuscript proof.

Protocol Buffer Permanent-Key Audit

Protocol Buffers puts an integer field number on the wire. Old data can still contain that number after the field is deleted. Reserving it prevents a new field from reusing it and changing the interpretation [Protocol Buffers Project(2026)]. This audit follows deletions, reservations, and later reuse with a different field descriptor. The required distinction outlives the visible field. Worked decision: can field number 7 be reused? The audit unit is a fully qualified message name plus field number. A Protocol Buffer wire tag also includes wire type, but the no-reuse rule protects the number across those encodings. The persistent slot therefore uses message name and field number because the no-reuse rule persists across wire-type changes. The audit must distinguish fields with different names, types, cardinalities, or oneof groups. The Temporal history contains the three meanings in Table 23. Historical meaning

message

field

certificate color

visibility_archival_uri

NamespaceConfig

α

custom_search_attribute_aliases

NamespaceConfig

β

next_retry_delay

RespondActivityTaskFailedRequest

α

Table 23: An end-to-end reuse certificate from the pinned Protocol Buffer history. The schema-slot key is (message, field number). The first two meanings share (NamespaceConfig, 7), so the pair test inserts one conflict edge and requires different permanent keys. The third meaning uses integer 7 in another message, so its slot differs and it can reuse color α. The shared slot and two-coloring certify an exact price of two keys. Protocol Buffers makes the equivalent commitment by reserving the deleted number; the graph does not reserve every occurrence of integer 7 in every message. The artifact compiles 439 mainline snapshots from Temporal’s public API history [Temporal Technologies, Inc.(2026)]. Across 4,020 message–number slots, it finds 50 deletions. Only 14 reserve the number immediately; 36 remain unreserved, and 8 later return with different field descriptors. Those reuses form 8 disjoint conflict edges and require exactly 2 permanent keys. Reservation prevents those conflicts when the schema is edited.

NHF34-41, GRI5-6

NHF31

Boundary. The audit uses qualified descriptors on 439 mainline snapshots. It establishes deletion, reservation, and descriptor-distinct reuse. Runtime impact would additionally require traffic, retained bytes, reader versions, and semantic continuity across renames.

TypeScript Published-Brand History Audit

This audit asks how many stable keys keep published meanings distinct after their brand markers are erased from the visible declarations. A conflict needs two meanings that coexist and look alike in a sampled release; the number of brand declarations alone does not determine the key minimum. The population lock records the first 150 packages returned by npm’s public search endpoint for keywords: typescript, with popularity weight one and quality and maintenance weights zero [npm, Inc.(2026)]. For each package, the lock selects at most sixteen stable releases at equal rank intervals, including the first and last release, and records publication times, tarball URLs, and registry integrity hashes. The lock contains 2282 snapshots; 2281 were available and passed their recorded hash. The unavailable snapshot is @graphql-codegen/cli@1.21.0; the audit does not substitute another release. For each snapshot, extraction starts from the declared TypeScript entry points and follows relative declaration imports without importing or executing the package. The finite relation contains named public declarations with a computed property keyed by a locally resolvable unique symbol. The visible profile is exact normalized declaration syntax after deleting those marker properties. Two persistent meanings are adjacent when some sampled release contains both with the same visible profile. Thus the measured price is the history graph’s chromatic number: only conflicting declarations need different keys. Within each package, the persistent key is the normalized module path, declaration kind (type or interface), and declaration name. Path normalization removes the package prefix, a leading dist/esm/, dist/cjs/, build/esm/, build/cjs/, lib/esm/, or lib/cjs/, and the source or declaration suffix. Reusing this key retains the same history vertex; a rename or move that changes it creates a new vertex. Marker names are recorded separately. This convention fixes the sampled identity relation; the audit does not infer semantic continuity across renamed declarations. Marker resolution uses local declarations and unambiguous names in the traversed declaration files. Conflicting records with the same key in one snapshot are excluded. Sampling cannot inflate that price. Precomposing a declared history with a sampling map only deletes possible witnesses: its conflict graph is a subgraph of the full-history graph, and every key assignment adequate on the full history remains adequate on the sample. The reported values are therefore exact for the pinned sampled relation and lower bounds for the packages’ full published histories.120 Runtime evidence records whether the shipped program retains the marker beyond its declarations. A meaning has verified runtime backing only when shipped non-declaration TypeScript or JavaScript both allocates the named symbol and uses it as a computed runtime property. Of the 200 extracted meanings, 98 meet that test and 102 have no such evidence in the shipped artifact. The scan records shipped marker evidence; a runtime failure concerns what a reachable execution actually does and needs its own behavioral evidence. Table 24 lists every package with an extracted meaning. Each of its 19 history graphs has a proper coloring and a clique of the same size. Their raw package-local alphabet sizes sum to 26 and have maximum 3. BecauseP every package owns an independent alphabet and one constant value is free, the normalized additive price is p (χp − 1) = 7. Each package needs its own alphabet; a disjoint-union coloring instead reuses colors across packages. The subtraction counts one free constant per package, while the 200 meanings supply the graph’s vertices. Across the audit, 9 conflict edges in 5 packages occur only before the latest sampled release; 6 raw alphabet sizes exceed their latest-snapshot prices. Positive additional-name prices occur in 6 packages; conflicts remain in the latest release of 3, and historical states account for 4 of the 7 additional names.

EVO38-39

Table 24: Pinned TypeScript brand-history receipt. Prices are exact for the sampled package-local graphs. A latest price of zero means that the latest sampled release exposes no meaning in the extracted relation; it does not erase earlier conflicts from the history contract. Package

sampled/ pinned

meanings

runtime

no runtime evidence

edges

χ history/ latest

type-fest

16/16

2/1

zod

16/16

2/0

@typescript-eslint/ utils

16/16

1/0

expect-type

16/16

2/2

@sinclair/typebox

16/16

3/2

ts-node

16/16

1/1

emittery

16/16

1/1

react-hook-form

16/16

1/1

tinyspy

16/16

1/1

json-schema-to-ts

16/16

1/1

wrangler

16/16

1/1

drizzle-orm

16/16

1/1

valibot

16/16

2/2

@tanstack/ react-start-rsc

16/16

1/1

@tanstack/ start-client-core

16/16

1/1

@typescript-eslint/ experimental-utils

16/16

1/0

ts-toolbelt

16/16

1/1

ox

16/16

1/1

@envelop/core

16/16

2/1

The size-three certificate occurs in @sinclair/typebox. Release 0.24.22 places TOptional, TReadonly, and TReadonlyOptional in the same erased profile; the three pair witnesses form a clique, and the stored three-coloring matches it. In type-fest, MultiTagContainer and TagContainer conflict in release 4.3.3, although the latest sampled release has price one. These are history witnesses: their archived earlier releases contain the conflicting declarations. The extracted relation excludes string and enum brands, private-member nominal origins, unexpanded generic instantiations, nonlocal or ambiguous symbol aliases, and unsampled releases. Those exclusions can remove meanings and graph edges; they cannot make the displayed certificates invalid for the retained relation. The artifact stores every release/profile edge witness and checks the population lock and available tarball hashes, re-extracts every retained snapshot, rebuilds the relations, and verifies the colorings and cliques.

Go Direct-Method History and Deletion Counterfactual

Go keeps named types distinct while interface satisfaction follows method sets [The Go Authors(2026a)]. Frozen API ledgers expose Go 1.0–1.26 without rebuilding old toolchains [Go Project(2026)]. On the

cumulative nonempty direct-method population of 395 value forms and 759 pointer forms, the checked historical union graphs require 41 permanent key values (40 extra names) for values and 76 (75 extra names) for pointers. Each audit uses one pooled decoder namespace: package-qualified type names identify required answers, but observations contain only direct-method signatures. Interface values can cross package boundaries, so this decoder uses a global alphabet, unlike the TypeScript package-local decoders [The Go Authors(2026a)]. Thus each extra-name count subtracts one shared key because this decoder pools interface values across packages. Retaining package paths in the observation would define a different graph. These history-wide key counts equal the worst-release values. The ledgers do not reconstruct method promotion, so the history audit is limited to direct methods. Identity and implementation supply have separate required relations. Embedding natively derives the field and promoted-method incidences it carries; ambiguous or unembedded incidences still require forwarding or another external authority. Structural interface satisfaction separately supplies no nominal provider. The two prices accumulate on the relations for which each capacity is absent. The Go 1.26.4 snapshot audit treats complete method sets as profiles. The empty method set is a genuine profile; the nonempty columns isolate more informative collisions. Form

entities profiles

Aπ bits nonempty Aπ bits

named value

447 1751

named pointer

Table 25: Method-set fibers in the audited Go 1.26.4 standard library. “Bits” is ⌈log2 Aπ ⌉ when the method set remains visible. The deletion counterfactual uses terminal direct-method profiles, requiring 41 keys for values and 68 for pointers. The complete-method profiles above include additional inherited methods and therefore define a different observation. Hiding a method removes that observation from every fixed profile. Allowing at most k hidden methods therefore gives the future-conflict graph under the stated downward-closed policy and multiplicity cap. One hidden method preserves both minima; two raise them to 130 and 140. current

k≤1

k≤2

k≤5

k ≤ 10

any k

named value

named pointer

Form

The values are reproduced from the generated artifact macros. Each entry has a weighted clique and entity-level coloring of equal size. At k = 2, the value certificate contains 83 profile classes and the pointer certificate contains 56; every selected profile exposes one method. Distinct selected profiles therefore differ in exactly two coordinates, and the edge verifier checks the multiplicity condition for each canonical two-method deletion.

What the Proofs and Executable Checks Establish

Answer counts do not depend on a source-length convention. Take m disjoint copies of the threeconsumer crossing witness. Additivity gives d↓ = m, yet one indexed rule computes the residual predicate for every copy; only its parameter grows. A description language can also install that predicate as a primitive of constant or zero charged length. Program-length bounds must therefore fix a language and size measure. The answer-column quotient avoids that arbitrary choice: it is determined solely by the visible input and required answer.121 What single-omission checks must exercise. Let G be a finite set of displaced dependencies. Suppose each dependency can be present or absent independently. The grammar then contains exactly 2|G| omission

BWR8, GRI7

configurations, and only the complete set contains every required dependency. For each g ∈ G, the singleomission mutant is G \ {g}. Any exercised set that detects every such mutant equals G. Thus complete single-omission coverage exercises all |G| dependencies, while one test may exercise several dependencies.122 Agreement in one complete routing setup is weaker than preserving answers through every supported change. The latter quantifies over every reachable state and every configuration reachable on either side; it therefore implies pointwise agreement. For residual routes it holds iff every incomplete topology is unreachable.123 Let E index semantic maintenance operations, and let touches(e) ⊆ G contain the dependencies established or revised by operation e. If every operation touches at most b > 0 dependencies and their union covers G, then   |G| |E| ≥ . b Combining this finite-cover bound with the ancestry-gap optimum gives at least ⌈d↓ /b⌉ operations for every rewrite preserving required supply. If each operation changes one dependency, b = 1. An unrestricted edit may have b = |G| and satisfy the bound with one operation. This operation bound says nothing about source length.124

13.1

Rules can supply future pairs without new manual wiring

A class-creation rule can generate bases or attributes. A lookup rule can compute an attribute on demand [Python Software Foundation(2025c)]. An unchanged rule can handle later classes and updates from their declared inputs. Count edits to that rule, changes to the generated graph, and changed required answers separately. The staged-history theorem fixes classes and code providers: its n multi-parent additions remain n graph changes even when one generator update produces them all. Generation shares the human edit across those changes while the graph ledger records each edge. Rule evaluation, validation, and runtime costs enter their own comparison. The finite-relation ladder already ends with a mechanism that realizes every required relation. Rules add a second question: how often must the source change while those relations grow? Give generated ancestry and programmable lookup the same rule inputs. For a finite provider set, a terminating rule that decides an arriving class’s required providers can generate its direct provider edges. The construction preserves distinct provider identities even when their current requirements agree. Proposition 13.1 (One rule can generate exact ancestry at every input) 125 . Let g(s, x) give the required provider–class relation from source s and input x. One fixed compiler applies the provider-preserving direct construction to g(s, x), deriving exactly that relation at every input. If the compiled program retains s, compilation preserves source-change events along every finite history. Finite provider and class sets give finite generated graphs. Proof. Use disjoint provider and class nodes, with a provider above a class exactly when g(s, x) requires the pair. Retaining s makes the compilation injective in the source, so two consecutive compiled programs differ in source exactly when their sources differ. Their generated graphs can change as x changes while s stays fixed. The Lean result checks the relation construction and source-change equality. For a decidable finite table, evaluating its entries materializes the graph. Python MRO, initialization, evaluation time, and refresh costs require their own checks. Programmable lookup adds no sixth finite-relation rung: both mechanisms already derive every finite relation. For an unbounded family, compare a lookup rule with an ancestry generator that can create its future classes, rather than with a graph forbidden to grow.

13.2

When finite lookup code can generate the complete provider list

A program can look up one code provider without first finding every provider the class needs. Complete generation has a stronger stopping requirement: it must return the whole list, including an empty list when none is required. Fix the same class input on both sides. Number possible providers by natural numbers and

BWR19-21

BWR37-41

BWR22-23, BWR8

RBF1-2, RBF7
