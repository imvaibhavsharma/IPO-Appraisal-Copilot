"""
Fixed Decimal context and safe conversion. Numbers never pass through float.

Inputs:   strings / ints
Outputs:  Decimal
Tests:    float input raises TypeError
Design:   docs/design.md §4.5, §4.7
Status:   done (see docs/file-ownership.md)
"""

from decimal import Decimal, getcontext

getcontext().prec = 28


def D(value: str | int | Decimal) -> Decimal:
    if isinstance(value, float):
        raise TypeError("Use strings, never floats, for financial values")
    return value if isinstance(value, Decimal) else Decimal(str(value))
