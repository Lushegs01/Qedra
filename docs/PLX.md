# PLX — the QEDRA policy language (v1, as implemented in M3)

PLX states which money-moving actions an agent may take. One policy governs one tool (off-chain) or one chain
(on-chain). The runtime decides every action deterministically, with no LLM, and fails closed. This page is the
reference for the grammar and the exact semantics. Spec Section 5.2 is the source; amendments A-001 (rounding) and
A-002 (window boundary) are folded in, and implementation decisions are cited as D-nnn (see `DECISIONS.md`).

## 1. Example

```
policy payouts for tool "transfer_funds" {
  goal "no actor moves more than 10,000,000 NGN per 24h" within 12 actions
    ensure (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount <= 10_000_000 NGN
  deny "over hard cap" when call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
```

## 2. Grammar

Hand-written recursive-descent parser (D-056): `qedra/core/plx/parser.py`. `//` starts a comment to end of line.

```
file        := policy*
policy      := "policy" IDENT "for" ("tool" | "chain") STRING "{" item* "}"
item        := goal | rule | "allow_self_approval"
goal        := "goal" STRING ["within" INT "actions"] ["ensure" expr]   -- default bound 10 (spec 5.3); D-067
rule        := "deny" STRING "when" expr
             | "require_approval" "(" STRING ")" "when" expr
             | "allow" "when" expr

expr        := or
or          := and ("or" and)*
and         := not ("and" not)*
not         := "not" not | comparison
comparison  := additive [("==" | "!=" | "<" | "<=" | ">" | ">=" | "in" | "not" "in") additive]   -- no chaining
additive    := unary (("+" | "-") unary)*                       -- left-associative
unary       := "-" unary | postfix
postfix     := primary ("." IDENT ["(" args ")"])*
primary     := NUMBER [CURRENCY]                                -- with a currency: a money literal
             | DURATION                                         -- e.g. 30s 15m 24h 7d
             | STRING | "true" | "false"
             | "[" [expr ("," expr)*] "]"
             | aggregate
             | IDENT "(" args ")"                               -- beneficiary, allowlist, balance_change, convert
             | IDENT                                            -- call prev user agent tx post_state treasury kyc_tier
             | "(" expr ")"
aggregate   := ("sum" | "max") "(" expr ")" "over" DURATION ["where" expr]
             | "count" "(" "prev" ")" "over" DURATION ["where" expr]
```

`where` takes a full expression, so an aggregate compared with something must be parenthesised:
`(count(prev) over 1h where prev.to == call.to) > 3`. Numbers may use `_` separators; a money literal must be
exact in its currency's minor unit (`10.001 NGN` is a type error).

## 3. Types

Checked by `qedra/core/plx/types.py` against a **binding**: the typed fields of the tool's arguments (from its JSON
schema or ABI; `qedra/core/plx/binding.py`). Every problem is reported with its line and column.

| Type | Values | Notes |
|---|---|---|
| bool, int, str | | `int` never mixes with money |
| money | amount in minor units + asset | never a float (rule 5) |
| duration | `24h` etc. | `beneficiary(...).age` |
| list | `[...]`, `allowlist("name")` | for `in` / `not in` |

* **Currencies never mix.** Comparing or adding money of two assets is a type error. A field that may carry several
  assets must be narrowed first (`call.currency == "NGN" and call.amount > ...`, also inside `where`) or converted.
* **`convert(<money>, <CURRENCY>)`** is the only way to change currency.
* **`prev`** exists only inside an aggregate; aggregates do not nest. Inside an aggregate, `convert` applies to a
  `prev.<field>` directly, and uses the conversion stored when that action was decided (history is never re-priced).
* A policy's target (tool or chain) must match its binding.

## 4. Decisions

Every rule whose condition holds **fires**. The outcome never depends on declaration order (D-060):

1. a `deny` fired → **DENY** (its reason);
2. else a rule could not be evaluated (missing or stale fact) → **HOLD** (fail closed);
3. else no `allow` fired → **DENY** `default_deny`, even if a `require_approval` fired (D-060);
4. else approvals are outstanding → **HOLD** for every fired role (AND; one approver may hold several roles);
5. else **ALLOW**.

Errors anywhere (bad input, schema violations, storage failure, evaluator bugs) are **DENY**; unknown facts are
**HOLD** (D-062).

## 5. Semantics of the pieces

* **`call`** is the action being decided; `call.<field>` is an argument, `call.actor` the acting agent.
* **Aggregates** `sum|max(<expr>) over <w> [where <p>]`, `count(prev) over <w> [where <p>]`: `prev` ranges over prior
  actions on the same tenant and tool (or chain) that are ALLOWED or currently HELD, decided **before** this one, with
  decision time `t` satisfying `now − w < t` (A-002: an earlier action with the same timestamp counts; one stamped
  after `now` by clock skew also counts, D-064). The current action is never included. A released hold counts from
  its release time (D-061). An empty `sum` / `max` is zero of the aggregate's currency.
* **`beneficiary(call.to).age`**: time since the beneficiary was first registered in the beneficiary registry;
  an unregistered beneficiary has age 0, and a denied attempt never starts the clock (D-058).
* **`user.role`** is the role the session acts in; `user.kyc_tier` the user's tier. Approvals use every role a person
  holds (D-059).
* **Conversion**: exact rational rate, then round away from zero to the target minor unit, `sign(x)·ceil(|x|)` (A-001).
  A missing rate or one older than its `max_age` makes the rule unknown → HOLD.
* **Chain policies**: `post_state.invariant("name")`, `balance_change(<account>)` (accounts declared by the binding,
  e.g. `treasury`), `tx.to`, `tx.from`, `tx.value`, `agent.id`. Their facts come from fork simulation (M8); a missing
  fact holds.

## 6. Runtime guarantees (spec 5.4)

* **Idempotency**: key `(tenant, actor, tool, idempotency_key)`; same key and same canonical arguments returns the
  original decision and is counted once; same key with different arguments is DENY `idempotency_collision`, audited,
  never counted. Keys live at least the longest active window + 24h. On-chain: `(chain_id, from, nonce)`.
* **Approvals** re-decide against the current policy and state when the last role arrives; the action's own held
  record is excluded; bulk approval re-decides each in submission order. Maker-checker unless the policy says
  `allow_self_approval`.
* **Concurrency**: every decision is one serialized write transaction, so concurrent Guard instances on one database
  cannot jointly pass a limit (D-057).
* **Audit log**: append-only, hash-chained; personal data masked to the last four characters.
* **Latency**: see `bench/RESULTS.md` (M3: p99 well under 5 ms on the reference workload).

## 7. Static analysis (spec 5.3, M4)

`qedra/core/analysis/encode.py` encodes a checked policy over a bounded sequence of actions in Z3, mirroring the
runtime rule for rule; `qedra/core/analysis/policy.py` asks the questions below. Every finding comes with a concrete
witness that is decoded into real `Action`s and replayed through `GuardEngine`; a witness that does not replay is
UNKNOWN(`not_reproduced`), never a finding (rule 3).

**Goals.** `ensure <expr>` is a boolean over `call` (the action just executed) and aggregates over `prev` (actions
executed before it). It must hold after every executed action. A goal without `ensure` is UNKNOWN
(`unsupported_feature`). The bound is the goal's `within` (default 10).

| Question | Result | Meaning |
|---|---|---|
| Loophole search | `loophole` | a sequence of at most k actions, each decided by the rules, whose executed actions break the goal; replayed, and the goal checked broken by the runtime evaluator |
| | `no_loophole_within_bound` | stated as "no loophole within k actions", never "safe" |
| | `unknown` | timeout, unsupported feature, or a witness that did not replay |
| Rule consistency (N priors, default 8) | `shadowed` | contradiction: the rule fires but a deny always overrides it (minimal replayed witness, shadowing rules listed) |
| | `unsatisfiable` | contradiction: the condition holds for no history of any length |
| | `unknown` / `sequence_bound` | the rule cannot fire within N priors but might with more |
| | `redundant` | a deny that always fires with another deny, or an allow that never allows alone |
| | `live` | takes effect on some input within the bound |
| Policy | `nothing_allowed` | no action can ever be allowed within the bound |
| Coverage | gaps | binding fields, currencies and offered tools no rule mentions |
| Diff | `differs` | an action (after up to 2 priors) two versions decide differently, replayed through both |

Semantics the analysis shares with the runtime: held actions count in rule aggregates but goals see executed
(ALLOWED) actions only, and a hold is never approved inside a sequence (D-070); conversion uses the same
`sign(x)·ceil(|x|)` rounding, and a prior action keeps the conversion stored when it was decided (A-001); ranged
rates are searched at their current, lowest and highest values, then symbolically over the declared bounds (D-072).
Each result lists its assumptions (fresh rates within bounds, no approvals inside a sequence, outflow links, D-069).
