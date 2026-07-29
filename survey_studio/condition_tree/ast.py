"""AST used by the user's SQL ⇄ condition-tree mechanism."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class Node:
    pass


@dataclass(slots=True)
class And(Node):
    children: list[Node]


@dataclass(slots=True)
class Or(Node):
    children: list[Node]


@dataclass(slots=True)
class Not(Node):
    child: Node


@dataclass(slots=True)
class Predicate(Node):
    field: str


@dataclass(slots=True)
class Between(Predicate):
    low: Any
    high: Any


@dataclass(slots=True)
class InList(Predicate):
    values: list[Any]


@dataclass(slots=True)
class Like(Predicate):
    pattern: str


@dataclass(slots=True)
class Compare(Predicate):
    operator: str
    value: Any


@dataclass(slots=True)
class IsNull(Predicate):
    pass


@dataclass(slots=True)
class IsNotNull(Predicate):
    pass


__all__ = [
    "And",
    "Between",
    "Compare",
    "InList",
    "IsNotNull",
    "IsNull",
    "Like",
    "Node",
    "Not",
    "Or",
    "Predicate",
]
