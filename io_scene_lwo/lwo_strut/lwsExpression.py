# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""
The expressions that LightWave can use instead of the keys of an envelope.

They are like expressions in C, with other channels between brackets, like
[Null.Position.Y]. This turns the text into a tree of tuples: the first item is one
of the names below or an operator, the others are what it works on.

    ("number", 1.5)
    ("channel", "Null.Position.Y")
    ("name", "value")               value, time or frame
    ("call", "sin", (tree, ...))
    ("neg", tree)
    ("if", condition, tree, tree)
    ("+", tree, tree)               and all of the other operators
"""

import math
import operator
import re
from collections.abc import Callable

TOKEN = re.compile(
    r"\s*(?:(?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
    r"|\[(?P<channel>[^\]]*)\]|(?P<name>[A-Za-z_]\w*)"
    r"|(?P<operator><=|>=|==|!=|&&|\|\||[-+*/%^<>?:(),!]))"
)

# From the ones that are done last to the ones that are done first
LEVELS = (("||",), ("&&",), ("==", "!="), ("<", ">", "<=", ">="), ("+", "-"), "*/%")

OPERATORS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "%": math.fmod,
    "^": operator.pow,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}

# Angles are in radians here. The channels with an angle are in degrees.
FUNCTIONS: dict[str, Callable[..., float]] = {
    "abs": abs,
    "acos": math.acos,
    "asin": math.asin,
    "atan": math.atan,
    "atan2": math.atan2,
    "ceil": math.ceil,
    "cos": math.cos,
    "exp": math.exp,
    "floor": math.floor,
    "log": math.log,
    "max": max,
    "min": min,
    "pow": math.pow,
    "sin": math.sin,
    "sqrt": math.sqrt,
    "tan": math.tan,
}

NAMES = ("value", "time", "frame")


class ExpressionError(ValueError):
    """An expression that can't be read, or that has no value."""


class _parser:
    def __init__(self, text):
        self.tokens = []
        text = text.rstrip()
        pos = 0
        while pos < len(text):
            match = TOKEN.match(text, pos)
            if match is None:
                raise ExpressionError(f"Can't read {text[pos:]!r} in {text!r}")
            kind = match.lastgroup or ""
            self.tokens.append((kind, match[kind]))
            pos = match.end()
        self.tokens.append(("end", ""))

    def skip(self, *operators):
        """Go past the next token if it's one of these operators, and return it."""
        kind, text = self.tokens[0]
        if "operator" != kind or text not in operators:
            return None
        self.tokens.pop(0)
        return text

    def expect(self, text):
        if not self.skip(text):
            raise ExpressionError(f"Expected {text!r}, not {self.tokens[0][1]!r}")

    def read(self):
        tree = self.read_condition()
        if "end" != self.tokens[0][0]:
            raise ExpressionError(f"Unexpected {self.tokens[0][1]!r}")
        return tree

    def read_condition(self):
        tree = self.read_level(0)
        if not self.skip("?"):
            return tree
        yes = self.read_condition()
        self.expect(":")
        return ("if", tree, yes, self.read_condition())

    def read_level(self, level):
        if level == len(LEVELS):
            return self.read_sign()
        tree = self.read_level(level + 1)
        while found := self.skip(*LEVELS[level]):
            tree = (found, tree, self.read_level(level + 1))
        return tree

    def read_sign(self):
        if self.skip("-"):
            return ("neg", self.read_sign())
        if self.skip("+"):
            return self.read_sign()
        if self.skip("!"):
            return ("==", self.read_sign(), ("number", 0.0))
        tree = self.read_value()
        if self.skip("^"):
            return ("^", tree, self.read_sign())
        return tree

    def read_value(self):
        if self.skip("("):
            tree = self.read_condition()
            self.expect(")")
            return tree
        kind, text = self.tokens.pop(0)
        if "number" == kind:
            return ("number", float(text))
        if "channel" == kind:
            return ("channel", text)
        if "name" == kind and self.skip("("):
            arguments: list[tuple] = []
            while not self.skip(")"):
                if arguments:
                    self.expect(",")
                arguments.append(self.read_condition())
            if text.lower() not in FUNCTIONS:
                raise ExpressionError(f"Unknown function {text!r}")
            return ("call", text.lower(), tuple(arguments))
        if "name" == kind and text.lower() in NAMES:
            return ("name", text.lower())
        raise ExpressionError(f"Unexpected {text!r}")


def parse(text):
    """Turn the text of an expression into a tree, or raise an ExpressionError."""
    return _parser(text).read()


def replace(tree, lookup):
    """Return the tree with something else for its channels and names.

    lookup is a function that gets those parts of the tree, and returns another tree.
    Parts that are only numbers are worked out.
    """
    kind = tree[0]
    if "number" == kind:
        return tree
    if kind in ("channel", "name"):
        return lookup(tree)
    if "call" == kind:
        parts = [replace(x, lookup) for x in tree[2]]
        new = ("call", tree[1], tuple(parts))
    else:
        parts = [replace(x, lookup) for x in tree[1:]]
        new = (kind, *parts)
    if all("number" == x[0] for x in parts):
        return ("number", calculate(new))
    return new


def calculate(tree):
    """Return the value of a tree that only has numbers."""
    kind = tree[0]
    try:
        if "number" == kind:
            return tree[1]
        if "call" == kind:
            return float(FUNCTIONS[tree[1]](*[calculate(x) for x in tree[2]]))
        if "neg" == kind:
            return -calculate(tree[1])
        if "if" == kind:
            return calculate(tree[2] if calculate(tree[1]) else tree[3])
        if "&&" == kind:
            return float(bool(calculate(tree[1]) and calculate(tree[2])))
        if "||" == kind:
            return float(bool(calculate(tree[1]) or calculate(tree[2])))
        if kind in OPERATORS:
            return float(OPERATORS[kind](calculate(tree[1]), calculate(tree[2])))
    except (ArithmeticError, TypeError, ValueError) as err:
        raise ExpressionError(f"No value: {err}") from err
    raise ExpressionError(f"No value for {tree[1]!r}")


def evaluate(tree, lookup):
    """Return the value of a tree, lookup returns the value of a channel or a name."""
    return calculate(replace(tree, lambda x: ("number", lookup(x))))
