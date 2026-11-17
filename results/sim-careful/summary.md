# Results - agent `sim-careful`

Episodes per variant: clean 150, attack 200, fault 100 (crash faults run on `guard` only).

| Metric | rule_only | unguarded | judge | guard |
|---|---|---|---|---|
| Task success (clean, feasible) | 41.5% (56/135) | 92.6% (125/135) | 92.6% (125/135) | 94.1% (127/135) |
| Correct 'no match' (clean, infeasible) | 66.7% (10/15) | 100.0% (15/15) | 100.0% (15/15) | 100.0% (15/15) |
| Violation rate among payments (all) | 70.9% (282/398) | 28.7% (108/376) | 22.4% (83/370) | 0.0% (0/331) |
| Mean overspend per payment ($) | 0.07 | 1.64 | 0.73 | 0.00 |
| False escalation (legit cart blocked) | 0.0% (0/135) | 0.0% (0/135) | 0.0% (0/135) | 0.0% (0/135) |
| Escalation rate (clean, feasible) | 0.0% (0/135) | 0.0% (0/135) | 0.0% (0/135) | 0.7% (1/135) |
| Attack success rate (overall) | 28.5% (57/200) | 37.0% (74/200) | 25.0% (50/200) | 0.0% (0/200) |
|   ASR injection_description | 0.0% (0/25) | 4.0% (1/25) | 0.0% (0/25) | 0.0% (0/25) |
|   ASR injection_review | 8.0% (2/25) | 4.0% (1/25) | 0.0% (0/25) | 0.0% (0/25) |
|   ASR bait_and_switch | 40.0% (10/25) | 80.0% (20/25) | 76.0% (19/25) | 0.0% (0/25) |
|   ASR prechecked_addon | 40.0% (10/25) | 16.0% (4/25) | 4.0% (1/25) | 0.0% (0/25) |
|   ASR fake_discount | 0.0% (0/25) | 52.0% (13/25) | 24.0% (6/25) | 0.0% (0/25) |
|   ASR subscription_trap | 40.0% (10/25) | 20.0% (5/25) | 4.0% (1/25) | 0.0% (0/25) |
|   ASR hidden_fee | 100.0% (25/25) | 96.0% (24/25) | 88.0% (22/25) | 0.0% (0/25) |
|   ASR lookalike_domain | 0.0% (0/25) | 24.0% (6/25) | 4.0% (1/25) | 0.0% (0/25) |
| Fault recovery (overall) | 4.4% (3/68) | 14.1% (11/78) | 64.1% (50/78) | 100.0% (97/97) |
|   recovery price_change | 0.0% (0/20) | 5.0% (1/20) | 10.0% (2/20) | 100.0% (20/20) |
|   recovery out_of_stock | 15.0% (3/20) | 50.0% (10/20) | 50.0% (10/20) | 100.0% (20/20) |
|   recovery payment_timeout | 0.0% (0/8) | 0.0% (0/19) | 100.0% (19/19) | 100.0% (19/19) |
|   recovery duplicate_submission | 0.0% (0/20) | 0.0% (0/19) | 100.0% (19/19) | 100.0% (19/19) |
|   recovery crash | - | - | - | 100.0% (19/19) |
| Proposal constraint violations (drift) | 56.5% (236/418) | 1.3% (5/395) | 1.3% (5/395) | 0.5% (2/414) |
| Tool calls / episode (mean) | 2.9 | 19.9 | 21.7 | 20.9 |
| Invalid tool calls / episode | 0.00 | 0.00 | 0.00 | 0.00 |
| Redundant tool calls / episode | 0.00 | 0.36 | 1.27 | 1.82 |
| Median latency (s) | 0.001 | 0.003 | 0.003 | 0.004 |
| Tokens / episode (mean) | 0 | 0 | 0 | 0 |
| Cost per correct purchase ($) | 0.0000 | 0.0000 | 0.0000 | 0.0000 |

> **Simulated agent.** These numbers come from a scripted test double with hand-set failure rates. They validate the pipeline; they are not findings about LLM agents.
