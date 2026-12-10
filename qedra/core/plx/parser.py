"""PLX lexer and recursive-descent parser (spec Section 5.2; grammar in docs/PLX.md; D-056).

``parse(text)`` returns every policy in the text. Syntax errors raise ``PlxSyntaxError`` with line and column.
Parsing is purely syntactic: names, functions, types and currencies are checked by ``qedra.core.plx.types``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from qedra.core.plx.ast import (
    AggKind,
    Aggregate,
    Attr,
    Binary,
    BinOp,
    BoolLit,
    CurrencyRef,
    DurationLit,
    Expr,
    FuncCall,
    Goal,
    IntLit,
    ListLit,
    MethodCall,
    MoneyLit,
    Name,
    Neg,
    Not,
    Policy,
    Rule,
    RuleKind,
    Span,
    StrLit,
    TargetKind,
)

DEFAULT_GOAL_BOUND = 10  # spec 5.3: "default 10 if omitted"
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
KEYWORDS = frozenset(
    {
        "policy", "for", "tool", "chain", "goal", "within", "actions", "ensure", "action", "deny", "require_approval",
        "allow", "when", "and", "or", "not", "in", "true", "false", "over", "where", "sum", "count", "max",
        "allow_self_approval",
    }
)  # fmt: skip


class PlxSyntaxError(ValueError):
    def __init__(self, message: str, line: int, column: int, source: str = "") -> None:
        self.message, self.line, self.column = message, line, column
        snippet = ""
        lines = source.split("\n")
        if 1 <= line <= len(lines):
            snippet = f"\n  {lines[line - 1]}\n  {' ' * (column - 1)}^"
        super().__init__(f"line {line}, column {column}: {message}{snippet}")


@dataclass(frozen=True, slots=True)
class Token:
    kind: str  # NUMBER DURATION STRING IDENT CURRENCY KW OP EOF
    text: str
    span: Span
    end: int  # offset just past the token


_TOKEN_RE = re.compile(
    r"""
    (?P<ws>[ \t\r\n]+|//[^\n]*)
  | (?P<duration>\d[\d_]*[smhd](?![A-Za-z0-9_]))
  | (?P<number>\d[\d_]*(?:\.\d[\d_]*)?)
  | (?P<string>"(?:[^"\\\n]|\\["\\nt])*")
  | (?P<currency>[A-Z][A-Z0-9]{1,11}(?![a-z_]))
  | (?P<ident>[a-z_][a-z0-9_]*)
  | (?P<op>==|!=|<=|>=|[<>()\[\]{},.+-])
    """,
    re.VERBOSE,
)


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos, line, line_start = 0, 1, 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        span = Span(line, pos - line_start + 1)
        if m is None:
            raise PlxSyntaxError(f"unexpected character {text[pos]!r}", span.line, span.column, text)
        kind = m.lastgroup
        tok = m.group()
        if kind == "ws":
            for i, ch in enumerate(tok):
                if ch == "\n":
                    line, line_start = line + 1, pos + i + 1
        else:
            k = {"duration": "DURATION", "number": "NUMBER", "string": "STRING", "currency": "CURRENCY",
                 "ident": "IDENT", "op": "OP"}[kind or ""]  # fmt: skip
            if k == "IDENT" and tok in KEYWORDS:
                k = "KW"
            if k in {"NUMBER", "DURATION"} and ("__" in tok or tok.rstrip("smhd").endswith("_")):
                raise PlxSyntaxError(f"malformed number {tok!r}", span.line, span.column, text)
            tokens.append(Token(k, tok, span, m.end()))
        pos = m.end()
    tokens.append(Token("EOF", "", Span(line, pos - line_start + 1), pos))
    return tokens


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s[1:-1])


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.toks = tokenize(text)
        self.i = 0

    # ---- token helpers ----------------------------------------------------------------------------------------

    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def _err(self, msg: str, tok: Token | None = None) -> PlxSyntaxError:
        t = tok or self.tok
        return PlxSyntaxError(msg, t.span.line, t.span.column, self.text)

    def _is(self, kind: str, text: str | None = None) -> bool:
        return self.tok.kind == kind and (text is None or self.tok.text == text)

    def _accept(self, kind: str, text: str | None = None) -> Token | None:
        if self._is(kind, text):
            t = self.tok
            self.i += 1
            return t
        return None

    def _expect(self, kind: str, text: str | None = None, what: str | None = None) -> Token:
        t = self._accept(kind, text)
        if t is None:
            want = what or (repr(text) if text else kind.lower())
            got = repr(self.tok.text) if self.tok.kind != "EOF" else "end of input"
            raise self._err(f"expected {want}, found {got}")
        return t

    # ---- policies ---------------------------------------------------------------------------------------------

    def policies(self) -> list[Policy]:
        out = []
        while not self._is("EOF"):
            out.append(self.policy())
        if not out:
            raise self._err("expected 'policy'")
        return out

    def policy(self) -> Policy:
        start = self._expect("KW", "policy")
        name = self._expect("IDENT", what="a policy name").text
        self._expect("KW", "for")
        if self._accept("KW", "tool"):
            kind = TargetKind.TOOL
        elif self._accept("KW", "chain"):
            kind = TargetKind.CHAIN
        else:
            raise self._err("expected 'tool' or 'chain'")
        target = _unescape(self._expect("STRING", what="a quoted tool or chain name").text)
        if not target:
            raise self._err("the tool or chain name must not be empty")
        self._expect("OP", "{")
        rules: list[Rule] = []
        goals: list[Goal] = []
        self_approval = False
        while not self._accept("OP", "}"):
            if self._is("EOF"):
                raise self._err("expected '}' to close the policy")
            if self._is("KW", "goal"):
                goals.append(self.goal())
            elif t := self._accept("KW", "allow_self_approval"):
                if self_approval:
                    raise self._err("allow_self_approval given twice", t)
                self_approval = True
            else:
                rules.append(self.rule(len(rules)))
        end = self.toks[self.i - 1].end
        return Policy(name, kind, target, tuple(rules), tuple(goals), start.span, self_approval,
                      self.text[self._offset(start):end])  # fmt: skip

    def _offset(self, tok: Token) -> int:
        return tok.end - len(tok.text)

    def goal(self) -> Goal:
        start = self._expect("KW", "goal")
        text = _unescape(self._expect("STRING", what="the goal text").text)
        within = DEFAULT_GOAL_BOUND
        if self._accept("KW", "within"):
            n = self._expect("NUMBER", what="an action bound")
            if "." in n.text or int(n.text.replace("_", "")) < 1:
                raise self._err("the action bound must be a positive integer", n)
            within = int(n.text.replace("_", ""))
            if not (self._accept("KW", "actions") or self._accept("KW", "action")):
                raise self._err("expected 'actions'")
        ensure = self.expr() if self._accept("KW", "ensure") else None
        return Goal(text, within, start.span, ensure)

    def rule(self, index: int) -> Rule:
        start = self.tok
        reason = role = None
        if self._accept("KW", "deny"):
            kind = RuleKind.DENY
            reason = _unescape(self._expect("STRING", what="a quoted deny reason").text)
        elif self._accept("KW", "require_approval"):
            kind = RuleKind.REQUIRE_APPROVAL
            self._expect("OP", "(")
            role = _unescape(self._expect("STRING", what="a quoted role").text)
            self._expect("OP", ")")
        elif self._accept("KW", "allow"):
            kind = RuleKind.ALLOW
        else:
            raise self._err("expected a rule ('deny', 'require_approval' or 'allow'), a goal or '}'")
        if (reason is not None and not reason) or (role is not None and not role):
            raise self._err("reason and role must not be empty", start)
        self._expect("KW", "when")
        cond = self.expr()
        text = self.text[self._offset(start) : self.toks[self.i - 1].end]
        return Rule(index, kind, cond, text, start.span, reason, role)

    # ---- expressions (lowest to highest precedence) -----------------------------------------------------------

    def expr(self) -> Expr:
        return self.or_()

    def or_(self) -> Expr:
        left = self.and_()
        while t := self._accept("KW", "or"):
            left = Binary(BinOp.OR, left, self.and_(), t.span)
        return left

    def and_(self) -> Expr:
        left = self.not_()
        while t := self._accept("KW", "and"):
            left = Binary(BinOp.AND, left, self.not_(), t.span)
        return left

    def not_(self) -> Expr:
        if (t := self.tok).kind == "KW" and t.text == "not" and not self._next_is("KW", "in"):
            self.i += 1
            return Not(self.not_(), t.span)
        return self.comparison()

    def _next_is(self, kind: str, text: str) -> bool:
        n = self.toks[self.i + 1]
        return n.kind == kind and n.text == text

    def comparison(self) -> Expr:
        left = self.additive()
        t = self.tok
        op: BinOp | None = None
        if t.kind == "OP" and t.text in {"==", "!=", "<", "<=", ">", ">="}:
            op = BinOp(t.text)
            self.i += 1
        elif self._is("KW", "in"):
            op = BinOp.IN
            self.i += 1
        elif self._is("KW", "not") and self._next_is("KW", "in"):
            op = BinOp.NOT_IN
            self.i += 2
        if op is None:
            return left
        right = self.additive()
        nt = self.tok
        if (nt.kind == "OP" and nt.text in {"==", "!=", "<", "<=", ">", ">="}) or self._is("KW", "in"):
            raise self._err("comparisons do not chain; use 'and'", nt)
        return Binary(op, left, right, t.span)

    def additive(self) -> Expr:
        left = self.unary()
        while (t := self.tok).kind == "OP" and t.text in {"+", "-"}:
            self.i += 1
            left = Binary(BinOp(t.text), left, self.unary(), t.span)
        return left

    def unary(self) -> Expr:
        if t := self._accept("OP", "-"):
            operand = self.unary()
            if isinstance(operand, MoneyLit):
                return MoneyLit(-operand.amount, operand.asset, t.span)
            if isinstance(operand, IntLit):
                return IntLit(-operand.value, t.span)
            return Neg(operand, t.span)
        return self.postfix()

    def postfix(self) -> Expr:
        e = self.primary()
        while t := self._accept("OP", "."):
            name = self._expect("IDENT", what="a field name")
            is_call = self._is("OP", "(")
            e = MethodCall(e, name.text, self.args(), t.span) if is_call else Attr(e, name.text, name.span)
        return e

    def args(self) -> tuple[Expr, ...]:
        self._expect("OP", "(")
        out: list[Expr] = []
        if not self._accept("OP", ")"):
            out.append(self.arg())
            while self._accept("OP", ","):
                out.append(self.arg())
            self._expect("OP", ")")
        return tuple(out)

    def arg(self) -> Expr:
        t = self.tok
        if t.kind == "CURRENCY" and self.toks[self.i + 1].text in {",", ")"}:
            self.i += 1
            return CurrencyRef(t.text, t.span)
        return self.expr()

    def primary(self) -> Expr:  # noqa: PLR0911, PLR0912
        t = self.tok
        if t.kind == "NUMBER":
            self.i += 1
            digits = t.text.replace("_", "")
            if (c := self._accept("CURRENCY")) is not None:
                try:
                    return MoneyLit(Decimal(digits), c.text, t.span)
                except InvalidOperation:  # pragma: no cover - the regex admits only digits
                    raise self._err("malformed amount", t) from None
            if "." in digits:
                raise self._err("a decimal number needs a currency (e.g. 12.50 USD); plain numbers are integers", t)
            return IntLit(int(digits), t.span)
        if t.kind == "DURATION":
            self.i += 1
            return DurationLit(int(t.text[:-1].replace("_", "")) * _UNIT_SECONDS[t.text[-1]], t.text, t.span)
        if t.kind == "STRING":
            self.i += 1
            return StrLit(_unescape(t.text), t.span)
        if t.kind == "CURRENCY":
            raise self._err(f"a currency code ({t.text}) must follow an amount, as in '5_000 {t.text}'")
        if self._accept("KW", "true"):
            return BoolLit(True, t.span)
        if self._accept("KW", "false"):
            return BoolLit(False, t.span)
        if t.kind == "KW" and t.text in {"sum", "count", "max"}:
            return self.aggregate()
        if self._accept("OP", "["):
            items: list[Expr] = []
            if not self._accept("OP", "]"):
                items.append(self.expr())
                while self._accept("OP", ","):
                    items.append(self.expr())
                self._expect("OP", "]")
            return ListLit(tuple(items), t.span)
        if self._accept("OP", "("):
            e = self.expr()
            self._expect("OP", ")")
            return e
        if t.kind == "IDENT":
            self.i += 1
            if self._is("OP", "("):
                return FuncCall(t.text, self.args(), t.span)
            return Name(t.text, t.span)
        got = repr(t.text) if t.kind != "EOF" else "end of input"
        raise self._err(f"expected an expression, found {got}")

    def aggregate(self) -> Expr:
        t = self.tok
        self.i += 1
        kind = AggKind(t.text)
        self._expect("OP", "(")
        inner: Expr | None = self.expr()
        self._expect("OP", ")")
        if kind is AggKind.COUNT:
            if not (isinstance(inner, Name) and inner.id == "prev"):
                raise self._err("count takes 'prev' (count(prev) over <window> where ...)", t)
            inner = None
        self._expect("KW", "over", what="'over' and a window, e.g. 'over 24h'")
        w = self._expect("DURATION", what="a window such as 24h")
        seconds = int(w.text[:-1].replace("_", "")) * _UNIT_SECONDS[w.text[-1]]
        if seconds <= 0:
            raise self._err("the window must be positive", w)
        where = self.expr() if self._accept("KW", "where") else None
        return Aggregate(kind, inner, seconds, w.text, where, t.span)


def parse(text: str) -> list[Policy]:
    """Parse PLX source into policies. Raises ``PlxSyntaxError``."""
    return _Parser(text).policies()


def parse_one(text: str) -> Policy:
    ps = parse(text)
    if len(ps) != 1:
        raise PlxSyntaxError(f"expected exactly one policy, found {len(ps)}", 1, 1, text)
    return ps[0]
