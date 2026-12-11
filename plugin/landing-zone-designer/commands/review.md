---
description: Review a landing zone in this repository for WAF / NIS2 / DORA compliance and cost.
---

Use the landing-zone-design skill. Review the landing zone environment: $ARGUMENTS (if empty, `list_environments`
and ask which one).

`open_design` it, then `check_design` and `compliance_report`. Report:

- input issues and the required controls not met, with what would fix each;
- the advisory controls worth doing, briefly;
- the monthly cost by category.

Don't change the design unless the user asks. If they do, use `update_design` and show what the guardrails
refused or enforced.
