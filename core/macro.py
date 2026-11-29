"""The slicer template language of PrusaSlicer, OrcaSlicer and BambuStudio.

Printer profiles write their start, end and filament-change G-code in it:

    M620 S[next_extruder]A
    G1 Z{max_layer_z + 3.0} F1200
    {if filament_type[next_extruder] == "PETG"}M109 S260{endif}

* ``[name]``             a value (a list gives its element at current_extruder)
* ``{expression}``       the value of an expression
* ``{if c}..{elsif c}..{else}..{endif}``   (conditions may span lines)
* ``{local x = expr}`` / ``{global x = expr}``   (several, separated by ;)

Expressions: numbers, "strings", true/false, variables, ``var[i]``,
``+ - * / %``, comparisons (``== != < > <= >=``, ``=~`` regex), ``&& || !``
(and, or, not), ``c ? a : b`` and the functions min, max, int, round,
ceil, floor, abs, digits, zdigits, is_nil, one_of, size, empty.

render(text, variables) -> (output text, set of names that were missing).
A missing name counts as 0 and is reported, so a caller can say which
values it guessed. No bpy, no dependencies.
"""

import math
import re

__all__ = ["render", "MacroError", "fmt"]


class MacroError(ValueError):
    pass


def fmt(v):
    """A value as the slicers print it: whole numbers without a point,
    others with 6 significant digits (C's %g, checked against BambuStudio
    output: 299.339, 103.826, 48.3483), never in exponent notation."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isfinite(v) and abs(v - round(v)) < 1e-9 and abs(v) < 1e15:
            return str(int(round(v)))
        s = f"{v:.6g}"
        if "e" in s or "E" in s:
            s = f"{v:.6f}".rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    if isinstance(v, (list, tuple)):
        return ",".join(fmt(x) for x in v)
    return str(v)


# --------------------------------------------------------------------------
# Tokens and expressions
# --------------------------------------------------------------------------

_TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>\d+\.\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?|\d+(?:[eE][-+]?\d+)?)
    | (?P<str>"(?:[^"\\]|\\.)*")
    | (?P<op>==|!=|<=|>=|=~|!~|&&|\|\||[-+*/%<>!?:()\[\],=;])
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    )""", re.X)


def _tokens(src):
    out = []
    pos = 0
    src = src.rstrip()
    while pos < len(src):
        if out and out[-1] in (("op", "=~"), ("op", "!~")):
            # a regular expression literal: /.../
            rm = re.compile(r"\s*/((?:[^/\\]|\\.)*)/").match(src, pos)
            if rm:
                out.append(("str", rm.group(1)))
                pos = rm.end()
                continue
        m = _TOKEN.match(src, pos)
        if not m or m.end() == pos:
            if src[pos:].strip() == "":
                break
            raise MacroError(f"cannot read '{src[pos:pos + 20]}' in '{src}'")
        pos = m.end()
        if m.group("num") is not None:
            t = m.group("num")
            out.append(("num", float(t) if any(c in t for c in ".eE") else int(t)))
        elif m.group("str") is not None:
            out.append(("str", bytes(m.group("str")[1:-1], "utf-8").decode("unicode_escape")))
        elif m.group("op") is not None:
            out.append(("op", m.group("op")))
        else:
            n = m.group("name")
            low = n.lower()
            if low in ("and", "or", "not"):
                out.append(("op", {"and": "&&", "or": "||", "not": "!"}[low]))
            elif low in ("true", "false"):
                out.append(("bool", low == "true"))
            else:
                out.append(("name", n))
    out.append(("end", None))
    return out


def _num(v):
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return float(v) if any(c in v for c in ".eE") else int(v)
        except ValueError:
            return 0
    if isinstance(v, (list, tuple)):
        return _num(v[0]) if v else 0
    return 0


def _truth(v):
    if isinstance(v, str):
        return v not in ("", "0", "false")
    if isinstance(v, (list, tuple)):
        return bool(v)
    return bool(_num(v))


class _Parser:
    """Recursive descent over the tokens of one expression."""

    def __init__(self, src, ctx):
        self.t = _tokens(src)
        self.i = 0
        self.ctx = ctx
        self.src = src

    # -- helpers
    def peek(self):
        return self.t[self.i]

    def take(self, kind=None, val=None):
        tok = self.t[self.i]
        if (kind and tok[0] != kind) or (val is not None and tok[1] != val):
            raise MacroError(f"expected {val or kind} in '{self.src}'")
        self.i += 1
        return tok

    def at(self, val):
        tok = self.t[self.i]
        return tok[0] == "op" and tok[1] == val

    # -- grammar
    def parse(self):
        v = self.ternary()
        if self.peek()[0] != "end":
            raise MacroError(f"unexpected '{self.peek()[1]}' in '{self.src}'")
        return v

    def ternary(self):
        c = self.lor()
        if self.at("?"):
            self.take()
            a = self.ternary()
            self.take("op", ":")
            b = self.ternary()
            return a if _truth(c) else b
        return c

    def lor(self):
        v = self.land()
        while self.at("||"):
            self.take()
            w = self.land()
            v = _truth(v) or _truth(w)
        return v

    def land(self):
        v = self.lnot()
        while self.at("&&"):
            self.take()
            w = self.lnot()
            v = _truth(v) and _truth(w)
        return v

    def lnot(self):
        if self.at("!"):
            self.take()
            return not _truth(self.lnot())
        return self.cmp()

    def cmp(self):
        v = self.add()
        while self.peek()[0] == "op" and self.peek()[1] in ("==", "!=", "<", ">", "<=", ">=", "=~", "!~"):
            op = self.take()[1]
            w = self.add()
            if op in ("=~", "!~"):
                # PrusaSlicer matches the whole string (boost::regex_match)
                try:
                    hit = re.fullmatch(str(w), str(v), re.S) is not None
                except re.error:
                    hit = False
                v = hit if op == "=~" else not hit
                continue
            if isinstance(v, str) or isinstance(w, str):
                a, b = str(v), str(w)
            else:
                a, b = _num(v), _num(w)
            v = {"==": a == b, "!=": a != b, "<": a < b, ">": a > b,
                 "<=": a <= b, ">=": a >= b}[op]
        return v

    def add(self):
        v = self.mul()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            w = self.mul()
            if op == "+" and (isinstance(v, str) or isinstance(w, str)):
                v = fmt(v) + fmt(w)
            else:
                a, b = _num(v), _num(w)
                v = a + b if op == "+" else a - b
        return v

    def mul(self):
        v = self.unary()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/", "%"):
            op = self.take()[1]
            a, b = _num(v), _num(self.unary())
            if op == "*":
                v = a * b
            elif b == 0:
                v = 0
            elif op == "/":
                # integers divide as in C++ (truncate), everything else as floats
                v = int(a / b) if isinstance(a, int) and isinstance(b, int) else a / b
            else:
                v = math.fmod(a, b) if isinstance(a, float) or isinstance(b, float) else int(math.fmod(a, b))
        return v

    def unary(self):
        if self.at("-"):
            self.take()
            return -_num(self.unary())
        if self.at("+"):
            self.take()
            return _num(self.unary())
        if self.at("!"):
            self.take()
            return not _truth(self.unary())
        return self.postfix()

    def postfix(self):
        tok = self.peek()
        if tok[0] == "name" and self.t[self.i + 1][0] == "op" and self.t[self.i + 1][1] == "(":
            return self.call()
        if tok[0] == "name":
            self.take()
            name = tok[1]
            if self.at("["):
                self.take()
                idx = int(_num(self.ternary()))
                self.take("op", "]")
                return self.ctx.item(name, idx)
            return self.ctx.value(name)
        return self.primary()

    def primary(self):
        tok = self.take()
        if tok[0] in ("num", "str", "bool"):
            return tok[1]
        if tok == ("op", "("):
            v = self.ternary()
            self.take("op", ")")
            return v
        raise MacroError(f"unexpected '{tok[1]}' in '{self.src}'")

    # -- statements (PrusaSlicer's script form inside one { } block)
    def _kw(self, *words):
        tok = self.peek()
        return tok[0] == "name" and tok[1] in words

    def _semis(self):
        while self.at(";"):
            self.take()

    def program(self, out, run=True):
        """Statements until the end of the block. Strings and numbers that
        stand alone as a statement are written out."""
        self._semis()
        while self.peek()[0] != "end":
            self.statement(out, run)
            self._semis()

    def block(self, out, run, stop):
        self._semis()
        while not self._kw(*stop):
            if self.peek()[0] == "end":
                raise MacroError(f"missing '{'/'.join(stop)}' in '{self.src[:60]}'")
            self.statement(out, run)
            self._semis()

    def statement(self, out, run):
        if self._kw("if"):
            self.take()
            done = False
            cond = self.ternary()
            self.take("name", "then")
            self.block(out, run and not done and _truth(cond), ("elsif", "else", "endif"))
            done = done or _truth(cond)
            while self._kw("elsif"):
                self.take()
                cond = self.ternary()
                self.take("name", "then")
                self.block(out, run and not done and _truth(cond), ("elsif", "else", "endif"))
                done = done or _truth(cond)
            if self._kw("else"):
                self.take()
                self.block(out, run and not done, ("endif",))
            self.take("name", "endif")
            return
        if self._kw("local", "global"):
            self.take()
            name = self.take("name")[1]
            self.take("op", "=")
            v = self.ternary()
            if run:
                self.ctx.v[name] = v
            return
        # an assignment: name = expr / name[i] = expr
        tok, nxt = self.peek(), self.t[self.i + 1]
        if tok[0] == "name" and nxt == ("op", "="):
            self.i += 2
            v = self.ternary()
            if run:
                self.ctx.v[tok[1]] = v
            return
        if tok[0] == "name" and nxt == ("op", "["):
            j = self.i
            # look ahead for name [ ... ] =
            depth, k = 0, self.i + 1
            while k < len(self.t):
                if self.t[k] == ("op", "["):
                    depth += 1
                elif self.t[k] == ("op", "]"):
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            if k + 1 < len(self.t) and self.t[k + 1] == ("op", "="):
                self.i += 2
                idx = int(_num(self.ternary()))
                self.take("op", "]")
                self.take("op", "=")
                v = self.ternary()
                if run:
                    cur = self.ctx.v.get(tok[1])
                    cur = list(cur) if isinstance(cur, (list, tuple)) else [cur if cur is not None else 0]
                    while len(cur) <= idx:
                        cur.append(0)
                    cur[idx] = v
                    self.ctx.v[tok[1]] = cur
                return
            self.i = j
        v = self.ternary()
        if run:
            out.append(fmt(v))

    def call(self):
        name = self.take()[1].lower()
        self.take("op", "(")
        args = []
        if not self.at(")"):
            # is_nil / size / empty take a variable, not its value
            if name in ("is_nil", "size", "empty") and self.peek()[0] == "name":
                n = self.take()[1]
                idx = None
                if self.at("["):
                    self.take()
                    idx = int(_num(self.ternary()))
                    self.take("op", "]")
                args.append(("ref", n, idx))
            else:
                args.append(self.ternary())
            while self.at(","):
                self.take()
                args.append(self.ternary())
        self.take("op", ")")
        return self.ctx.func(name, args)


class _Context:
    def __init__(self, variables, missing):
        self.v = variables
        self.missing = missing

    def raw(self, name):
        if name in self.v:
            return self.v[name]
        self.missing.add(name)
        return None

    def value(self, name):
        r = self.raw(name)
        if r is None:
            return 0
        return r

    def item(self, name, idx):
        r = self.raw(name)
        if r is None:
            return 0
        if isinstance(r, (list, tuple)):
            if not r:
                self.missing.add(f"{name}[{idx}]")
                return 0
            if 0 <= idx < len(r):
                return r[idx]
            # the slicers' get_at(): past the end gives the first value
            return r[0]
        return r

    def func(self, name, args):
        def nums():
            return [_num(a) for a in args]
        if name in ("min", "max"):
            a = nums()
            return (min if name == "min" else max)(a) if a else 0
        if name == "int":
            return int(_num(args[0]))
        if name == "round":
            return int(math.floor(_num(args[0]) + 0.5))
        if name == "ceil":
            return int(math.ceil(_num(args[0])))
        if name == "floor":
            return int(math.floor(_num(args[0])))
        if name == "abs":
            return abs(_num(args[0]))
        if name in ("digits", "zdigits"):
            v = _num(args[0])
            n = int(_num(args[1])) if len(args) > 1 else 0
            dec = int(_num(args[2])) if len(args) > 2 else 0
            s = f"{v:.{dec}f}"
            return s.zfill(n) if name == "zdigits" else s.rjust(n)
        if name == "one_of":
            v = str(args[0])
            return any(re.fullmatch(str(p).strip("/"), v) or v == str(p) for p in args[1:])
        if name in ("is_nil", "size", "empty"):
            a = args[0]
            r = self.v.get(a[1]) if isinstance(a, tuple) and a and a[0] == "ref" else a
            if isinstance(a, tuple) and a and a[0] == "ref" and a[2] is not None:
                r = r[a[2]] if isinstance(r, (list, tuple)) and 0 <= a[2] < len(r) else None
                if r == "nil":
                    r = None
            if name == "is_nil":
                return r is None
            n = len(r) if isinstance(r, (list, tuple, str)) else (0 if r is None else 1)
            return n if name == "size" else n == 0
        self.missing.add(name + "()")
        return 0


def evaluate(expr, variables, missing=None):
    """The value of one expression."""
    miss = set() if missing is None else missing
    return _Parser(expr, _Context(variables, miss)).parse()


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------

_BLOCK = re.compile(r"\{(?P<brace>(?:[^{}\"]|\"(?:[^\"\\]|\\.)*\")*)\}"
                    r"|\[(?P<legacy>[A-Za-z_][A-Za-z0-9_]*)\]", re.S)
_CTRL = re.compile(r"^\s*(if|elsif|else|endif)\b(.*)$", re.S)


def render(text, variables, strict=False):
    """Evaluate a template. Returns (text, missing names). strict: raise
    MacroError on a missing name instead of using 0."""
    missing = set()
    ctx = _Context(variables, missing)
    out = []
    # stack of [active, taken]: is this branch printing, has a branch of
    # this if-chain printed already
    stack = []

    def active():
        return all(a for a, _ in stack)

    pos = 0
    for m in _BLOCK.finditer(text):
        if active():
            out.append(text[pos:m.start()])
        pos = m.end()
        legacy = m.group("legacy")
        if legacy is not None:
            if not active():
                continue
            name = legacy
            v = ctx.raw(name)
            if v is None:
                # [temperature_1]: an element of a list
                mm = re.match(r"^(.*)_(\d+)$", name)
                if mm and isinstance(variables.get(mm.group(1)), (list, tuple)):
                    missing.discard(name)
                    v = ctx.item(mm.group(1), int(mm.group(2)))
                else:
                    v = 0
            elif isinstance(v, (list, tuple)):
                v = ctx.item(name, int(_num(variables.get("current_extruder", 0))))
            out.append(fmt(v))
            continue
        body = m.group("brace")
        if _is_script(body):
            # PrusaSlicer's script form: statements, if/then/endif, output
            if active():
                buf = []
                _Parser(body, ctx).program(buf)
                out.append("".join(buf))
            continue
        c = _CTRL.match(body)
        if c:
            kw, rest = c.group(1), c.group(2)
            if kw == "if":
                ok = active() and _truth(_Parser(rest, ctx).parse())
                stack.append([ok, ok])
            elif kw == "elsif":
                if not stack:
                    raise MacroError("{elsif} without {if}")
                top = stack[-1]
                outer = all(a for a, _ in stack[:-1])
                ok = outer and not top[1] and _truth(_Parser(rest, ctx).parse())
                top[0] = ok
                top[1] = top[1] or ok
            elif kw == "else":
                if not stack:
                    raise MacroError("{else} without {if}")
                top = stack[-1]
                outer = all(a for a, _ in stack[:-1])
                top[0] = outer and not top[1]
                top[1] = True
            else:
                if not stack:
                    raise MacroError("{endif} without {if}")
                stack.pop()
            continue
        if not active():
            continue
        st = body.strip()
        if re.match(r"^(local|global)\s", st):
            buf = []
            _Parser(st, ctx).program(buf)
            out.append("".join(buf))
            continue
        if st == "":
            out.append("{}")
            continue
        out.append(fmt(_Parser(body, ctx).parse()))
    if stack:
        raise MacroError("{if} without {endif}")
    out.append(text[pos:])
    if strict and missing:
        raise MacroError("missing: " + ", ".join(sorted(missing)))
    return "".join(out), missing


def _is_script(body):
    """A { } block in PrusaSlicer's script form: statements separated by ;
    or an 'if ... then'. Strings do not count."""
    plain = re.sub(r'"(?:[^"\\]|\\.)*"', '""', body)
    return (";" in plain or re.search(r"\bthen\b", plain) is not None
            or re.match(r"^\s*[A-Za-z_]\w*\s*(\[[^\]]*\])?\s*=(?!=)", plain) is not None)


def parse_config_value(text):
    """A value from a slicer config line ('; key = value') or a project
    JSON value: a list for comma/semicolon separated values, numbers as
    numbers, the rest as strings. Multi-line values are given with \\n."""
    if isinstance(text, list):
        return [parse_config_value(t) for t in text]
    if isinstance(text, (int, float, bool)):
        return text
    s = str(text)
    if "\\n" in s and "\n" not in s:
        # a G-code config line escapes new lines and quotes
        s = s.replace("\\n", "\n").replace('\\"', '"')

    def one(t):
        t = t.strip()
        if t.startswith('"') and t.endswith('"') and len(t) >= 2:
            return t[1:-1]
        try:
            return int(t)
        except ValueError:
            pass
        try:
            return float(t)
        except ValueError:
            return t
    if "\n" in s:
        return s
    if ";" in s or ("," in s and not re.search(r"[A-Za-z]{3,} ", s)):
        sep = ";" if ";" in s else ","
        vals = [one(t) for t in s.split(sep)]
        return vals
    return one(s)
