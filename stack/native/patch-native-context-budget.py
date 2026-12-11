#!/usr/bin/env python3
"""Keep Pi's input-scaled safety margin when the window is nearly full.

Pi 1.9.1 already reserves 15% for observed tokenizer undercounts up to 12%.
Its near-full-window fallback discards that margin. Keep the upstream ratio
instead of copying the old native 10% estimator and clamp implementation.
"""

import hashlib
import sys
from pathlib import Path

BUDGET_SHA = "539ba2055079c062d36dd00df72304e7fe4d50728086d68fa971e702e5d6569e"


def main(options: Path) -> None:
    source = options.read_text()
    start = source.index("const CONTEXT_SAFETY_TOKENS")
    end = source.index("export function resolveSamplingParams", start)
    budget = source[start:end]
    if hashlib.sha256(budget.encode()).hexdigest() != BUDGET_SHA:
        raise SystemExit("Native context budget declaration differs from pinned Pi")
    comment_start = budget.index("// The 15% margin")
    comment_end = budget.index("const MIN_MAX_TOKENS", comment_start)
    budget = budget[:comment_start] + budget[comment_end:]
    fallback_start = budget.index("    if (room < MIN_OUTPUT_WITH_RATIO_MARGIN) {")
    fallback_end = budget.index("    return Math.min", fallback_start)
    budget = budget[:fallback_start] + budget[fallback_end:]
    budget = budget.replace("    let room =", "    const room =", 1)
    options.write_text(source[:start] + budget + source[end:])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
