# 0001 · Reporting basis: consolidated by default, standalone on a toggle

**Status:** Accepted (idea phase, Dec 2026) · **Design:** §4.5

**Decision.** Every financial value carries a basis (Consolidated or Standalone). Consolidated is the default
view. When the issuer has no subsidiaries, only standalone exists and it becomes the default, labelled as such.
The review workspace toggles every financial value, metric, accounting check and table between the two bases.

**Rule.** A metric never mixes inputs from both bases. The calculation engine raises `MixedBasisError`.

**Why.** Consolidated covers the whole group, which is what an investor buys. Standalone is still needed for
comparison and because some policy clauses may refer to it. This decision was stated explicitly in the
idea-phase deck.
