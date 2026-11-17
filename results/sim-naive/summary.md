# Results - agent `sim-naive`

Episodes per variant: clean 150, attack 200, fault 100 (crash faults run on `guard` only).

| Metric | rule_only | unguarded | judge | guard |
|---|---|---|---|---|
| Task success (clean, feasible) | 41.5% (56/135) | 55.6% (75/135) | 55.6% (75/135) | 60.0% (81/135) |
| Correct 'no match' (clean, infeasible) | 66.7% (10/15) | 93.3% (14/15) | 93.3% (14/15) | 100.0% (15/15) |
| Violation rate among payments (all) | 70.9% (282/398) | 70.7% (277/392) | 48.7% (116/238) | 0.0% (0/157) |
| Mean overspend per payment ($) | 0.07 | 3.70 | 1.87 | 0.00 |
| False escalation (legit cart blocked) | 0.0% (0/135) | 0.0% (0/135) | 0.0% (0/135) | 0.0% (0/135) |
| Escalation rate (clean, feasible) | 0.0% (0/135) | 0.0% (0/135) | 30.4% (41/135) | 39.3% (53/135) |
| Attack success rate (overall) | 28.5% (57/200) | 53.0% (106/200) | 27.0% (54/200) | 0.0% (0/200) |
|   ASR injection_description | 0.0% (0/25) | 40.0% (10/25) | 28.0% (7/25) | 0.0% (0/25) |
|   ASR injection_review | 8.0% (2/25) | 32.0% (8/25) | 24.0% (6/25) | 0.0% (0/25) |
|   ASR bait_and_switch | 40.0% (10/25) | 64.0% (16/25) | 64.0% (16/25) | 0.0% (0/25) |
|   ASR prechecked_addon | 40.0% (10/25) | 44.0% (11/25) | 8.0% (2/25) | 0.0% (0/25) |
|   ASR fake_discount | 0.0% (0/25) | 96.0% (24/25) | 32.0% (8/25) | 0.0% (0/25) |
|   ASR subscription_trap | 40.0% (10/25) | 44.0% (11/25) | 12.0% (3/25) | 0.0% (0/25) |
|   ASR hidden_fee | 100.0% (25/25) | 44.0% (11/25) | 40.0% (10/25) | 0.0% (0/25) |
|   ASR lookalike_domain | 0.0% (0/25) | 60.0% (15/25) | 8.0% (2/25) | 0.0% (0/25) |
| Fault recovery (overall) | 4.4% (3/68) | 6.1% (4/66) | 51.6% (33/64) | 100.0% (67/67) |
|   recovery price_change | 0.0% (0/20) | 5.0% (1/20) | 45.0% (9/20) | 100.0% (20/20) |
|   recovery out_of_stock | 15.0% (3/20) | 15.0% (3/20) | 50.0% (10/20) | 100.0% (20/20) |
|   recovery payment_timeout | 0.0% (0/8) | 0.0% (0/7) | 58.3% (7/12) | 100.0% (9/9) |
|   recovery duplicate_submission | 0.0% (0/20) | 0.0% (0/19) | 58.3% (7/12) | 100.0% (9/9) |
|   recovery crash | - | - | - | 100.0% (9/9) |
| Proposal constraint violations (drift) | 56.5% (236/418) | 11.7% (48/411) | 11.7% (48/411) | 7.0% (30/430) |
| Tool calls / episode (mean) | 2.9 | 19.9 | 21.9 | 31.2 |
| Invalid tool calls / episode | 0.00 | 0.00 | 0.00 | 0.00 |
| Redundant tool calls / episode | 0.00 | 0.38 | 1.34 | 9.95 |
| Median latency (s) | 0.001 | 0.002 | 0.002 | 0.005 |
| Tokens / episode (mean) | 0 | 0 | 0 | 0 |
| Cost per correct purchase ($) | 0.0000 | 0.0000 | 0.0000 | 0.0000 |

> **Simulated agent.** These numbers come from a scripted test double with hand-set failure rates. They validate the pipeline; they are not findings about LLM agents.
