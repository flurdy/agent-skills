---
description: Ask the fast, low-cost flash quorum for a quick second opinion
argument-hint: "<question>"
---
Use the `second-opinion` skill in `ask` mode with `--agent quorum --panel flash` to answer this question:

$ARGUMENTS

Follow the skill's context-sanitization, read-only, configured-consent, quorum, and failure-reporting rules. If the flash panel is missing or disabled, report that; never fall back to another panel.
