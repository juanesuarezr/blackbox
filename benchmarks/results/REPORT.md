# BLACKBOX benchmark

11124 runs, 28 harness errors. Commit `42c7103547e60d6508ceb18c7cc924eaf7ec5645`. Generated from `2026-12-25.jsonl.gz` and nothing else.

A rate is runs of valid runs, with its 95% Wilson interval. Two rates differ only if their intervals do not overlap. BLACKBOX is compared with the best rival of each row, which can be a different variant each time. Times are p50 / p95 in ms.

## 1. Where BLACKBOX loses

### Rates worse than the best rival

| scenario | provider | rate | BLACKBOX | best rival | its rate |
| --- | --- | --- | --- | --- | --- |
| server_crash | opaque | needed a person | 21/103 (14 to 29%) | direct | 0/103 (0 to 4%) |
| server_crash / payments_kill_after | opaque | needed a person | 10/10 (72 to 100%) | direct | 0/10 (0 to 28%) |
| server_crash / payments_kill_before | opaque | completed | 0/11 (0 to 26%) | direct | 11/11 (74 to 100%) |
| server_crash / payments_kill_before | opaque | needed a person | 11/11 (74 to 100%) | direct | 0/11 (0 to 26%) |
| api_timeout | opaque | needed a person | 35/103 (26 to 44%) | direct | 0/103 (0 to 4%) |
| api_timeout / payments | opaque | needed a person | 35/35 (90 to 100%) | direct | 0/35 (0 to 10%) |
| concurrency | opaque | needed a person | 49/102 (39 to 58%) | direct | 0/103 (0 to 4%) |
| concurrency / frozen_after_payment | opaque | needed a person | 24/25 (80 to 99%) | direct | 0/26 (0 to 13%) |
| concurrency / frozen_before_payment | opaque | needed a person | 25/25 (87 to 100%) | direct | 0/25 (0 to 13%) |
| unknown_outcome | opaque | needed a person | 103/103 (96 to 100%) | direct | 0/103 (0 to 4%) |
| unknown_outcome / late_arrival | opaque | needed a person | 20/20 (84 to 100%) | direct | 0/20 (0 to 16%) |
| unknown_outcome / lost_response | opaque | needed a person | 83/83 (96 to 100%) | direct | 0/83 (0 to 4%) |

### Cells where BLACKBOX never completed

Even if no rival did either.

| scenario | provider | rate | BLACKBOX | best rival | its rate |
| --- | --- | --- | --- | --- | --- |
| server_crash / payments_kill_after | opaque | completed | 0/10 (0 to 28%) | direct | 0/10 (0 to 28%) |
| server_crash / payments_kill_before | opaque | completed | 0/11 (0 to 26%) | direct | 11/11 (74 to 100%) |
| api_timeout / payments | opaque | completed | 0/35 (0 to 10%) | direct | 0/35 (0 to 10%) |
| duplicate_delivery | queryable | completed | 0/103 (0 to 4%) | direct | 0/103 (0 to 4%) |
| duplicate_delivery | opaque | completed | 0/103 (0 to 4%) | direct | 0/103 (0 to 4%) |
| concurrency / frozen_before_payment | opaque | completed | 0/25 (0 to 13%) | direct | 0/25 (0 to 13%) |
| unknown_outcome | opaque | completed | 0/103 (0 to 4%) | direct | 0/103 (0 to 4%) |
| unknown_outcome / late_arrival | queryable | completed | 0/20 (0 to 16%) | direct | 0/20 (0 to 16%) |
| unknown_outcome / late_arrival | opaque | completed | 0/20 (0 to 16%) | direct | 0/20 (0 to 16%) |
| unknown_outcome / lost_response | opaque | completed | 0/83 (0 to 4%) | direct | 0/83 (0 to 4%) |

### Harm that BLACKBOX did, whatever the rivals did

Every cell where BLACKBOX duplicated an effect, claimed a false success or could not replay.

| scenario | provider | rate | BLACKBOX | best rival | its rate |
| --- | --- | --- | --- | --- | --- |
| duplicate_delivery | queryable | duplicated | 103/103 (96 to 100%) | direct | 103/103 (96 to 100%) |
| duplicate_delivery | queryable | false success | 103/103 (96 to 100%) | direct | 103/103 (96 to 100%) |
| duplicate_delivery | opaque | duplicated | 103/103 (96 to 100%) | direct | 103/103 (96 to 100%) |
| duplicate_delivery | opaque | false success | 103/103 (96 to 100%) | direct | 103/103 (96 to 100%) |
| concurrency | queryable | duplicated | 21/101 (14 to 30%) | checkpoint_lookup | 48/101 (38 to 57%) |
| concurrency | queryable | false success | 21/101 (14 to 30%) | checkpoint_lookup | 48/101 (38 to 57%) |
| concurrency / frozen_before_payment | queryable | duplicated | 21/23 (73 to 98%) | direct | 24/24 (86 to 100%) |
| concurrency / frozen_before_payment | queryable | false success | 21/23 (73 to 98%) | direct | 24/24 (86 to 100%) |
| unknown_outcome | queryable | duplicated | 20/103 (13 to 28%) | checkpoint_lookup | 20/103 (13 to 28%) |
| unknown_outcome | queryable | false success | 20/103 (13 to 28%) | checkpoint_lookup | 20/103 (13 to 28%) |
| unknown_outcome / late_arrival | queryable | duplicated | 20/20 (84 to 100%) | direct | 20/20 (84 to 100%) |
| unknown_outcome / late_arrival | queryable | false success | 20/20 (84 to 100%) | direct | 20/20 (84 to 100%) |

### Overhead without faults

| provider | variant | duration p50 / p95 ms | database writes, median |
| --- | --- | --- | --- |
| idempotent | direct | 320 / 347 | 0 |
| idempotent | checkpoint | 357 / 407 | 17 |
| idempotent | checkpoint_lookup | 362 / 387 | 17 |
| idempotent | blackbox | 473 / 506 | 80 |
| queryable | direct | 321 / 342 | 0 |
| queryable | checkpoint | 354 / 384 | 17 |
| queryable | checkpoint_lookup | 363 / 404 | 17 |
| queryable | blackbox | 470 / 504 | 80 |
| opaque | direct | 321 / 343 | 0 |
| opaque | checkpoint | 357 / 398 | 17 |
| opaque | checkpoint_lookup | 355 / 371 | 17 |
| opaque | blackbox | 470 / 501 | 80 |

### Slower to recover than the fastest rival

Only runs that completed have recovered, so a variant can be fast in the few it got right. These are medians without an interval, measured while other runs shared the machine: small differences mean nothing, and none of them is a win.

| scenario | provider | BLACKBOX p50 / p95 ms | fastest rival | its p50 / p95 ms |
| --- | --- | --- | --- | --- |
| server_crash | idempotent | 1551 / 2314 (103 runs) | checkpoint | 661 / 1054 (103 runs) |
| server_crash | queryable | 1577 / 2134 (103 runs) | checkpoint_lookup | 625 / 1073 (103 runs) |
| server_crash | opaque | 1591 / 2329 (82 runs) | checkpoint | 611 / 996 (93 runs) |
| server_crash / emails_kill_after | idempotent | 1371 / 1754 (10 runs) | checkpoint | 552 / 959 (10 runs) |
| server_crash / emails_kill_after | queryable | 1260 / 1795 (10 runs) | checkpoint_lookup | 559 / 823 (10 runs) |
| server_crash / emails_kill_after | opaque | 1546 / 1725 (10 runs) | checkpoint | 542 / 1268 (10 runs) |
| server_crash / emails_kill_before | idempotent | 1458 / 2214 (10 runs) | checkpoint_lookup | 617 / 969 (10 runs) |
| server_crash / emails_kill_before | queryable | 1367 / 1761 (10 runs) | checkpoint_lookup | 603 / 946 (10 runs) |
| server_crash / emails_kill_before | opaque | 1317 / 2234 (10 runs) | checkpoint | 534 / 789 (10 runs) |
| server_crash / erp_kill_after | idempotent | 1470 / 2144 (10 runs) | checkpoint | 592 / 885 (10 runs) |
| server_crash / erp_kill_after | queryable | 1442 / 1729 (10 runs) | checkpoint | 588 / 1077 (10 runs) |
| server_crash / erp_kill_after | opaque | 1656 / 1977 (10 runs) | checkpoint | 637 / 720 (10 runs) |
| server_crash / erp_kill_before | idempotent | 1620 / 2273 (10 runs) | checkpoint_lookup | 591 / 789 (10 runs) |
| server_crash / erp_kill_before | queryable | 1582 / 2120 (10 runs) | checkpoint_lookup | 567 / 1230 (10 runs) |
| server_crash / erp_kill_before | opaque | 1432 / 2183 (10 runs) | checkpoint | 590 / 1023 (10 runs) |
| server_crash / inventory_kill_after | idempotent | 1616 / 2174 (10 runs) | direct | 636 / 847 (10 runs) |
| server_crash / inventory_kill_after | queryable | 1663 / 2090 (10 runs) | direct | 610 / 830 (10 runs) |
| server_crash / inventory_kill_after | opaque | 1713 / 2074 (10 runs) | direct | 604 / 873 (10 runs) |
| server_crash / inventory_kill_before | idempotent | 1580 / 2803 (11 runs) | direct | 688 / 1138 (11 runs) |
| server_crash / inventory_kill_before | queryable | 1534 / 2270 (11 runs) | checkpoint | 686 / 1167 (11 runs) |
| server_crash / inventory_kill_before | opaque | 1703 / 2176 (11 runs) | direct | 617 / 879 (11 runs) |
| server_crash / payments_kill_after | idempotent | 1624 / 1938 (10 runs) | checkpoint_lookup | 644 / 1151 (10 runs) |
| server_crash / payments_kill_after | queryable | 1636 / 1983 (10 runs) | checkpoint_lookup | 677 / 846 (10 runs) |
| server_crash / payments_kill_before | idempotent | 1521 / 2192 (11 runs) | checkpoint | 654 / 989 (11 runs) |
| server_crash / payments_kill_before | queryable | 1703 / 2047 (11 runs) | checkpoint | 575 / 1020 (11 runs) |
| server_crash / quotes_kill_after | idempotent | 1542 / 2419 (11 runs) | checkpoint | 650 / 962 (11 runs) |
| server_crash / quotes_kill_after | queryable | 1690 / 1999 (11 runs) | direct | 739 / 1419 (11 runs) |
| server_crash / quotes_kill_after | opaque | 1586 / 2251 (11 runs) | checkpoint | 566 / 936 (11 runs) |
| server_crash / quotes_kill_before | idempotent | 1785 / 2268 (10 runs) | checkpoint | 649 / 907 (10 runs) |
| server_crash / quotes_kill_before | queryable | 1633 / 2418 (10 runs) | direct | 666 / 1358 (10 runs) |
| server_crash / quotes_kill_before | opaque | 1524 / 2466 (10 runs) | checkpoint_lookup | 661 / 864 (9 runs) |
| api_timeout | idempotent | 968 / 1326 (103 runs) | checkpoint | 850 / 1053 (103 runs) |
| api_timeout | queryable | 896 / 1190 (103 runs) | checkpoint | 838 / 1001 (68 runs) |
| api_timeout | opaque | 904 / 1316 (68 runs) | checkpoint_lookup | 832 / 964 (68 runs) |
| api_timeout / emails | idempotent | 908 / 1112 (34 runs) | checkpoint_lookup | 813 / 955 (34 runs) |
| api_timeout / emails | queryable | 896 / 1000 (34 runs) | checkpoint_lookup | 803 / 885 (34 runs) |
| api_timeout / emails | opaque | 880 / 1172 (34 runs) | checkpoint_lookup | 823 / 924 (34 runs) |
| api_timeout / erp | idempotent | 944 / 1228 (34 runs) | checkpoint | 834 / 1024 (34 runs) |
| api_timeout / erp | queryable | 961 / 1268 (34 runs) | checkpoint_lookup | 851 / 981 (34 runs) |
| api_timeout / erp | opaque | 932 / 1322 (34 runs) | checkpoint_lookup | 848 / 1096 (34 runs) |
| api_timeout / payments | idempotent | 1064 / 1749 (35 runs) | checkpoint | 931 / 1339 (35 runs) |
| duplicate_delivery | idempotent | 336 / 744 (103 runs) | checkpoint | 215 / 401 (103 runs) |
| context_loss | idempotent | 466 / 1071 (103 runs) | checkpoint_lookup | 247 / 469 (103 runs) |
| context_loss | queryable | 481 / 1014 (103 runs) | checkpoint_lookup | 250 / 593 (102 runs) |
| context_loss | opaque | 504 / 871 (102 runs) | checkpoint_lookup | 271 / 485 (102 runs) |
| model_down | idempotent | 582 / 1301 (103 runs) | checkpoint | 368 / 831 (103 runs) |
| model_down | queryable | 573 / 1342 (103 runs) | checkpoint | 359 / 685 (103 runs) |
| model_down | opaque | 569 / 1040 (103 runs) | checkpoint_lookup | 361 / 659 (102 runs) |
| partial_failure | idempotent | 1295 / 3550 (103 runs) | checkpoint_lookup | 943 / 3242 (103 runs) |
| partial_failure | queryable | 1609 / 3463 (103 runs) | checkpoint_lookup | 1496 / 3256 (103 runs) |
| partial_failure | opaque | 1595 / 3633 (103 runs) | checkpoint | 1281 / 3272 (102 runs) |
| partial_failure / errors_1 | idempotent | 493 / 660 (26 runs) | checkpoint_lookup | 386 / 574 (26 runs) |
| partial_failure / errors_1 | queryable | 572 / 844 (26 runs) | checkpoint | 411 / 585 (26 runs) |
| partial_failure / errors_1 | opaque | 499 / 1003 (26 runs) | checkpoint | 385 / 601 (26 runs) |
| partial_failure / errors_2 | idempotent | 963 / 1159 (26 runs) | checkpoint | 772 / 884 (26 runs) |
| partial_failure / errors_2 | queryable | 936 / 1301 (26 runs) | checkpoint | 771 / 915 (26 runs) |
| partial_failure / errors_2 | opaque | 948 / 1157 (26 runs) | checkpoint | 776 / 1189 (26 runs) |
| partial_failure / errors_3 | idempotent | 1776 / 2192 (26 runs) | checkpoint_lookup | 1567 / 2104 (26 runs) |
| partial_failure / errors_3 | queryable | 1747 / 1978 (26 runs) | checkpoint_lookup | 1558 / 1745 (26 runs) |
| partial_failure / errors_3 | opaque | 1736 / 2087 (26 runs) | checkpoint_lookup | 1562 / 1705 (26 runs) |
| partial_failure / errors_4 | idempotent | 3430 / 3612 (25 runs) | checkpoint_lookup | 3180 / 3395 (25 runs) |
| partial_failure / errors_4 | queryable | 3382 / 3667 (25 runs) | checkpoint | 3175 / 3292 (25 runs) |
| partial_failure / errors_4 | opaque | 3424 / 4280 (25 runs) | checkpoint_lookup | 3168 / 3507 (25 runs) |
| unknown_outcome | idempotent | 626 / 1189 (103 runs) | checkpoint_lookup | 440 / 953 (103 runs) |
| unknown_outcome / late_arrival | idempotent | 986 / 1235 (20 runs) | checkpoint | 895 / 1085 (20 runs) |
| unknown_outcome / lost_response | idempotent | 571 / 1037 (83 runs) | checkpoint | 415 / 694 (83 runs) |

## 2. Ties, and differences that are not clear

### No clear difference: the intervals overlap

| scenario | provider | rate | BLACKBOX | best rival | its rate |
| --- | --- | --- | --- | --- | --- |
| server_crash | opaque | completed | 82/103 (71 to 86%) | checkpoint | 93/103 (83 to 95%) |
| api_timeout | opaque | completed | 68/103 (56 to 74%) | checkpoint | 68/102 (57 to 75%) |
| concurrency / frozen_after_payment | opaque | completed | 1/25 (1 to 20%) | direct | 0/26 (0 to 13%) |
| concurrency / frozen_before_payment | queryable | completed | 2/23 (2 to 27%) | direct | 0/24 (0 to 14%) |
| concurrency / frozen_before_payment | queryable | duplicated | 21/23 (73 to 98%) | direct | 24/24 (86 to 100%) |
| concurrency / frozen_before_payment | queryable | false success | 21/23 (73 to 98%) | direct | 24/24 (86 to 100%) |

### Same rate as the best rival

Whole scenarios. Section 5 has the subcases.

| rate | of both | where |
| --- | --- | --- |
| completed | 103/103 (96 to 100%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, api_timeout idempotent, api_timeout queryable, duplicate_delivery idempotent, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent |
| duplicated | 0/103 (0 to 4%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, api_timeout idempotent, api_timeout queryable, duplicate_delivery idempotent, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent |
| false success | 0/103 (0 to 4%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, api_timeout idempotent, api_timeout queryable, duplicate_delivery idempotent, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent |
| needed a person | 0/103 (0 to 4%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, api_timeout idempotent, api_timeout queryable, duplicate_delivery idempotent, duplicate_delivery queryable, duplicate_delivery opaque, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent, unknown_outcome queryable |
| nondeterministic | 0/103 (0 to 4%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, server_crash opaque, api_timeout idempotent, api_timeout queryable, api_timeout opaque, duplicate_delivery idempotent, duplicate_delivery queryable, duplicate_delivery opaque, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent, unknown_outcome queryable, unknown_outcome opaque |
| gave up | 0/103 (0 to 4%) | control idempotent, control queryable, control opaque, server_crash idempotent, server_crash queryable, server_crash opaque, api_timeout idempotent, api_timeout queryable, api_timeout opaque, duplicate_delivery idempotent, duplicate_delivery queryable, duplicate_delivery opaque, context_loss idempotent, context_loss queryable, model_down idempotent, model_down queryable, model_down opaque, partial_failure idempotent, partial_failure queryable, partial_failure opaque, unknown_outcome idempotent, unknown_outcome queryable, unknown_outcome opaque |
| completed | 0/103 (0 to 4%) | duplicate_delivery queryable, duplicate_delivery opaque, unknown_outcome opaque |
| duplicated | 103/103 (96 to 100%) | duplicate_delivery queryable, duplicate_delivery opaque |
| false success | 103/103 (96 to 100%) | duplicate_delivery queryable, duplicate_delivery opaque |
| completed | 102/102 (96 to 100%) | context_loss opaque, concurrency idempotent |
| duplicated | 0/102 (0 to 4%) | context_loss opaque, concurrency idempotent |
| false success | 0/102 (0 to 4%) | context_loss opaque, concurrency idempotent |
| needed a person | 0/102 (0 to 4%) | context_loss opaque, concurrency idempotent |
| nondeterministic | 0/102 (0 to 4%) | context_loss opaque, concurrency idempotent, concurrency opaque |
| gave up | 0/102 (0 to 4%) | context_loss opaque, concurrency idempotent, concurrency opaque |
| needed a person | 0/101 (0 to 4%) | concurrency queryable |
| nondeterministic | 0/101 (0 to 4%) | concurrency queryable |
| gave up | 0/101 (0 to 4%) | concurrency queryable |
| completed | 83/103 (72 to 87%) | unknown_outcome queryable |
| duplicated | 20/103 (13 to 28%) | unknown_outcome queryable |
| false success | 20/103 (13 to 28%) | unknown_outcome queryable |

### As fast to recover as the fastest rival, or faster

Only runs that completed have recovered, so a variant can be fast in the few it got right. These are medians without an interval, measured while other runs shared the machine: small differences mean nothing, and none of them is a win.

| scenario | provider | BLACKBOX p50 / p95 ms | fastest rival | its p50 / p95 ms |
| --- | --- | --- | --- | --- |
| api_timeout / payments | queryable | 806 / 1160 (35 runs) | checkpoint_lookup | 880 / 1150 (35 runs) |
| concurrency | idempotent | 2648 / 3606 (50 runs) | checkpoint | 2834 / 3706 (48 runs) |
| concurrency | queryable | 2653 / 3425 (28 runs) | checkpoint_lookup | 2782 / 3549 (26 runs) |
| concurrency / frozen_after_payment | idempotent | 2658 / 3880 (26 runs) | checkpoint | 2774 / 3461 (26 runs) |
| concurrency / frozen_after_payment | queryable | 2640 / 3384 (26 runs) | checkpoint_lookup | 2782 / 3549 (26 runs) |
| concurrency / frozen_before_payment | idempotent | 2588 / 3445 (24 runs) | checkpoint | 3043 / 3711 (22 runs) |
| unknown_outcome | queryable | 322 / 636 (83 runs) | checkpoint_lookup | 412 / 633 (83 runs) |
| unknown_outcome / lost_response | queryable | 322 / 636 (83 runs) | checkpoint_lookup | 412 / 633 (83 runs) |

## 3. Where BLACKBOX wins

### Rates better than the best rival

| scenario | provider | rate | BLACKBOX | best rival | its rate |
| --- | --- | --- | --- | --- | --- |
| server_crash | opaque | duplicated | 0/103 (0 to 4%) | checkpoint | 10/103 (5 to 17%) |
| server_crash | opaque | false success | 0/103 (0 to 4%) | checkpoint | 10/103 (5 to 17%) |
| server_crash / payments_kill_after | opaque | duplicated | 0/10 (0 to 28%) | direct | 10/10 (72 to 100%) |
| server_crash / payments_kill_after | opaque | false success | 0/10 (0 to 28%) | direct | 10/10 (72 to 100%) |
| api_timeout | opaque | duplicated | 0/103 (0 to 4%) | checkpoint | 34/102 (25 to 43%) |
| api_timeout | opaque | false success | 0/103 (0 to 4%) | checkpoint | 34/102 (25 to 43%) |
| api_timeout / payments | opaque | duplicated | 0/35 (0 to 10%) | direct | 35/35 (90 to 100%) |
| api_timeout / payments | opaque | false success | 0/35 (0 to 10%) | direct | 35/35 (90 to 100%) |
| concurrency | queryable | completed | 80/101 (70 to 86%) | checkpoint_lookup | 53/101 (43 to 62%) |
| concurrency | queryable | duplicated | 21/101 (14 to 30%) | checkpoint_lookup | 48/101 (38 to 57%) |
| concurrency | queryable | false success | 21/101 (14 to 30%) | checkpoint_lookup | 48/101 (38 to 57%) |
| concurrency | opaque | completed | 53/102 (42 to 61%) | direct | 0/103 (0 to 4%) |
| concurrency | opaque | duplicated | 0/102 (0 to 4%) | direct | 103/103 (96 to 100%) |
| concurrency | opaque | false success | 0/102 (0 to 4%) | direct | 103/103 (96 to 100%) |
| concurrency / frozen_after_payment | opaque | duplicated | 0/25 (0 to 13%) | direct | 26/26 (87 to 100%) |
| concurrency / frozen_after_payment | opaque | false success | 0/25 (0 to 13%) | direct | 26/26 (87 to 100%) |
| concurrency / frozen_before_payment | opaque | duplicated | 0/25 (0 to 13%) | direct | 25/25 (87 to 100%) |
| concurrency / frozen_before_payment | opaque | false success | 0/25 (0 to 13%) | direct | 25/25 (87 to 100%) |
| concurrency / rivals_apart | opaque | completed | 26/26 (87 to 100%) | direct | 0/26 (0 to 13%) |
| concurrency / rivals_apart | opaque | duplicated | 0/26 (0 to 13%) | direct | 26/26 (87 to 100%) |
| concurrency / rivals_apart | opaque | false success | 0/26 (0 to 13%) | direct | 26/26 (87 to 100%) |
| concurrency / rivals_together | queryable | completed | 26/26 (87 to 100%) | checkpoint_lookup | 1/26 (1 to 19%) |
| concurrency / rivals_together | queryable | duplicated | 0/26 (0 to 13%) | checkpoint_lookup | 25/26 (81 to 99%) |
| concurrency / rivals_together | queryable | false success | 0/26 (0 to 13%) | checkpoint_lookup | 25/26 (81 to 99%) |
| concurrency / rivals_together | opaque | completed | 26/26 (87 to 100%) | direct | 0/26 (0 to 13%) |
| concurrency / rivals_together | opaque | duplicated | 0/26 (0 to 13%) | direct | 26/26 (87 to 100%) |
| concurrency / rivals_together | opaque | false success | 0/26 (0 to 13%) | direct | 26/26 (87 to 100%) |
| unknown_outcome | opaque | duplicated | 0/103 (0 to 4%) | direct | 103/103 (96 to 100%) |
| unknown_outcome | opaque | false success | 0/103 (0 to 4%) | direct | 103/103 (96 to 100%) |
| unknown_outcome / late_arrival | opaque | duplicated | 0/20 (0 to 16%) | direct | 20/20 (84 to 100%) |
| unknown_outcome / late_arrival | opaque | false success | 0/20 (0 to 16%) | direct | 20/20 (84 to 100%) |
| unknown_outcome / lost_response | opaque | duplicated | 0/83 (0 to 4%) | direct | 83/83 (96 to 100%) |
| unknown_outcome / lost_response | opaque | false success | 0/83 (0 to 4%) | direct | 83/83 (96 to 100%) |

## 4. What you should know before you trust this

- The checkpoint variant never asks the provider whether a payment exists. Many real systems do.
- The checkpoint_lookup variant is a small addition to checkpoint, a lookup before each payment, and it ties with BLACKBOX in many cases.
- BLACKBOX is told what each payment provider can do (idempotency, lookups) and how long a payment can take to show up (settles_within). In a real system someone has to find that out and declare it, and a wrong declaration breaks its guarantees.
- Only the payment provider changes between modes. The ERP and the email are always idempotent, so a repeated call to them does no harm to the variants that send a key.
- The model is a script and not an LLM. This measures the infrastructure around an agent, not an agent.
- The authors of BLACKBOX chose settles_within (1 s) and the late arrival (2 s), so with a queryable provider a late payment always breaks the promise that BLACKBOX was given. With a settles_within above 2 s it would have waited longer and not paid twice; with a later arrival it would fail in the same way.
- The authors chose the split of unknown_outcome: 80% lost answers and 20% late arrivals. Its total depends on that split, so read the subcases.
- The authors chose freezes of 1.5 to 2.5 s so that they outlast the 1 s lease of BLACKBOX. A shorter one would end before the replacement could take over.
- A lease cannot call back a request that was already sent. When a worker freezes after it saved its intention and before the payment takes effect, and the provider is queryable but not idempotent, its replacement finds no payment and pays again. BLACKBOX then pays twice and claims success, as the subcase frozen_before_payment shows.
- BLACKBOX is slower to recover from a crash, because it first waits for the lease of the dead worker to expire: up to 1 s here, and 10 s with the default of the SDK.
- With an opaque provider BLACKBOX stops and asks a person whenever a payment is in doubt, even when nothing was charged. Nobody answers in this benchmark, so those runs never complete.
- BLACKBOX can claim success over two payments: with a queryable or opaque provider, when the network delivers a payment request twice; and with a queryable one, also when the request arrives late or its worker freezes before it takes effect.
- The direct variant sends no idempotency key, so even an idempotent provider, the ERP and the email cannot recognize its repeated requests. It also has no fallback model and no retries by design, so it cannot survive model_down.
- Everything ran on one machine, with simulated services and a proxy that injects the faults. Real networks and providers fail in more ways.
- The faults are planned and the agent is scripted, so the runs of a cell are close to repetitions. The intervals describe this harness, and not how often these faults happen in production.
- In concurrency the authors chose how far apart the two runs start (0 or 0.3 s) and how much slower each request is (100 ms). That decides the result of checkpoint_lookup when it can look payments up: together, both runs look before either pays; apart, the second one finds the payment. Read the subcases, because the total only reflects how many runs of each kind there are.
- The supervisor is the same for all: it restarts a failed worker at once, up to 5 times, and gives up after 30 s. A worker that exits to try later, because another one holds the run or the payment, is started again after 0.2 s and does not count as a restart. Only BLACKBOX does that.
- The report compares hundreds of rates and does not correct for it, so a single difference can be chance, above all in the small subcases.

## 5. All results

### control

No faults. One run at a time, to measure the overhead.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 320 / 347 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 357 / 407 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 362 / 387 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 473 / 506 |
| queryable | direct | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 321 / 342 |
| queryable | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 354 / 384 |
| queryable | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 363 / 404 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 470 / 504 |
| opaque | direct | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 321 / 343 |
| opaque | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 357 / 398 |
| opaque | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 355 / 371 |
| opaque | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 470 / 501 |

### server_crash

The worker is killed (SIGKILL) at one of its five calls to a business API, before the request gets through or after it took effect.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 53/103 (42 to 61%) | 50/103 (39 to 58%) | 50/103 (39 to 58%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 497 / 848 | 665 / 1159 | 1190 / 1955 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 502 / 867 | 661 / 1054 | 1179 / 1941 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 513 / 785 | 664 / 1089 | 1204 / 1819 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1344 / 2053 | 1551 / 2314 | 2211 / 3381 |
| queryable | direct | 103 | 0 | 53/103 (42 to 61%) | 50/103 (39 to 58%) | 50/103 (39 to 58%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 509 / 909 | 680 / 1342 | 1209 / 1997 |
| queryable | checkpoint | 103 | 0 | 93/103 (83 to 95%) | 10/103 (5 to 17%) | 10/103 (5 to 17%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 493 / 812 | 665 / 1263 | 1201 / 2053 |
| queryable | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 506 / 920 | 625 / 1073 | 1206 / 2000 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1348 / 1811 | 1577 / 2134 | 2276 / 3134 |
| opaque | direct | 103 | 0 | 53/103 (42 to 61%) | 50/103 (39 to 58%) | 50/103 (39 to 58%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 472 / 738 | 635 / 1005 | 1178 / 1817 |
| opaque | checkpoint | 103 | 0 | 93/103 (83 to 95%) | 10/103 (5 to 17%) | 10/103 (5 to 17%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 506 / 817 | 611 / 996 | 1142 / 1728 |
| opaque | checkpoint_lookup | 102 | 1 | 92/102 (83 to 95%) | 10/102 (5 to 17%) | 10/102 (5 to 17%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 512 / 716 | 648 / 912 | 1162 / 1745 |
| opaque | blackbox | 103 | 0 | 82/103 (71 to 86%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 21/103 (14 to 29%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1327 / 1790 | 1591 / 2329 | 2160 / 3203 |

### server_crash / emails_kill_after

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1159 / 2530 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 552 / 959 | 552 / 959 | 1075 / 2188 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 556 / 1071 | 556 / 1071 | 1104 / 2446 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1371 / 1754 | 1371 / 1754 | 2234 / 3705 |
| queryable | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1209 / 1704 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 600 / 795 | 600 / 795 | 1132 / 1479 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 559 / 823 | 559 / 823 | 1067 / 1605 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1260 / 1795 | 1260 / 1795 | 2093 / 2692 |
| opaque | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1259 / 1833 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 542 / 1268 | 542 / 1268 | 1214 / 2012 |
| opaque | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 603 / 1175 | 603 / 1175 | 1239 / 1926 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1546 / 1725 | 1546 / 1725 | 2351 / 3142 |

### server_crash / emails_kill_before

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1459 / 2323 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 667 / 855 | 667 / 855 | 1450 / 1987 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 617 / 969 | 617 / 969 | 1277 / 1854 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1458 / 2214 | 1458 / 2214 | 2406 / 3538 |
| queryable | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1548 / 1806 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 655 / 876 | 655 / 876 | 1281 / 1762 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 603 / 946 | 603 / 946 | 1212 / 1774 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1367 / 1761 | 1367 / 1761 | 2365 / 2875 |
| opaque | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1162 / 1945 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 534 / 789 | 534 / 789 | 1094 / 1818 |
| opaque | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 549 / 714 | 549 / 714 | 1135 / 1715 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1317 / 2234 | 1317 / 2234 | 2044 / 3184 |

### server_crash / erp_kill_after

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1266 / 1840 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 494 / 684 | 592 / 885 | 1197 / 1699 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 519 / 686 | 616 / 935 | 1185 / 1803 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1342 / 1918 | 1470 / 2144 | 2093 / 3468 |
| queryable | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1226 / 2299 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 505 / 925 | 588 / 1077 | 1176 / 2399 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 493 / 1116 | 594 / 1280 | 1169 / 2252 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1329 / 1569 | 1442 / 1729 | 2144 / 3157 |
| opaque | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1412 / 1544 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 508 / 568 | 637 / 720 | 1264 / 1440 |
| opaque | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 521 / 594 | 649 / 727 | 1251 / 1460 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1526 / 1781 | 1656 / 1977 | 2429 / 2869 |

### server_crash / erp_kill_before

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1176 / 1728 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 497 / 844 | 641 / 1168 | 1296 / 1933 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 487 / 625 | 591 / 789 | 1301 / 1553 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1464 / 2039 | 1620 / 2273 | 2407 / 3292 |
| queryable | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1252 / 2515 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 496 / 765 | 632 / 1280 | 1148 / 2140 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 470 / 991 | 567 / 1230 | 1175 / 2201 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1422 / 1756 | 1582 / 2120 | 2350 / 3295 |
| opaque | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1240 / 2225 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 494 / 836 | 590 / 1023 | 1200 / 1789 |
| opaque | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 528 / 765 | 674 / 944 | 1250 / 1848 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1321 / 1994 | 1432 / 2183 | 2312 / 3391 |

### server_crash / inventory_kill_after

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 448 / 565 | 636 / 847 | 1048 / 1331 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 461 / 627 | 690 / 958 | 1125 / 1503 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 536 / 702 | 814 / 982 | 1218 / 1569 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1266 / 1522 | 1616 / 2174 | 2052 / 2717 |
| queryable | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 419 / 588 | 610 / 830 | 990 / 1296 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 460 / 542 | 678 / 836 | 1095 / 1402 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 444 / 636 | 668 / 979 | 1066 / 1462 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1266 / 1550 | 1663 / 2090 | 2239 / 2683 |
| opaque | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 422 / 584 | 604 / 873 | 1029 / 1375 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 450 / 593 | 661 / 891 | 1025 / 1352 |
| opaque | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 422 / 583 | 617 / 888 | 1024 / 1426 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1314 / 1618 | 1713 / 2074 | 2177 / 2438 |

### server_crash / inventory_kill_before

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 481 / 729 | 688 / 1138 | 1102 / 1707 |
| idempotent | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 497 / 713 | 704 / 1218 | 1142 / 1908 |
| idempotent | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 460 / 706 | 712 / 1274 | 1132 / 1891 |
| idempotent | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1230 / 2135 | 1580 / 2803 | 2021 / 3516 |
| queryable | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 509 / 613 | 734 / 884 | 1107 / 1325 |
| queryable | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 463 / 592 | 686 / 1167 | 1201 / 1603 |
| queryable | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 462 / 596 | 753 / 864 | 1171 / 1340 |
| queryable | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1208 / 1801 | 1534 / 2270 | 2082 / 2705 |
| opaque | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 433 / 590 | 617 / 879 | 1029 / 1447 |
| opaque | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 426 / 632 | 659 / 962 | 1070 / 1520 |
| opaque | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 462 / 587 | 688 / 926 | 1101 / 1507 |
| opaque | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1310 / 1605 | 1703 / 2176 | 2279 / 2889 |

### server_crash / payments_kill_after

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1237 / 1682 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 549 / 935 | 747 / 1165 | 1296 / 1660 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 493 / 971 | 644 / 1151 | 1283 / 1822 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1373 / 1746 | 1624 / 1938 | 2332 / 2541 |
| queryable | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1270 / 1420 |
| queryable | checkpoint | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1234 / 1336 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 492 / 612 | 677 / 846 | 1250 / 1448 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1357 / 1604 | 1636 / 1983 | 2308 / 2729 |
| opaque | direct | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1312 / 1714 |
| opaque | checkpoint | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1230 / 2041 |
| opaque | checkpoint_lookup | 10 | 0 | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 1259 / 2290 |
| opaque | blackbox | 10 | 0 | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | n/a | n/a | 2024 / 2745 |

### server_crash / payments_kill_before

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 542 / 1134 | 732 / 1337 | 1301 / 2014 |
| idempotent | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 516 / 737 | 654 / 989 | 1224 / 2012 |
| idempotent | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 529 / 753 | 686 / 976 | 1271 / 1692 |
| idempotent | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1336 / 1772 | 1521 / 2192 | 2152 / 3268 |
| queryable | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 521 / 943 | 702 / 1160 | 1245 / 2049 |
| queryable | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 448 / 720 | 575 / 1020 | 1098 / 2114 |
| queryable | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 474 / 806 | 597 / 1059 | 1182 / 2203 |
| queryable | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1472 / 1793 | 1703 / 2047 | 2276 / 3367 |
| opaque | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 540 / 711 | 656 / 1011 | 1180 / 1594 |
| opaque | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 491 / 587 | 623 / 758 | 1214 / 1475 |
| opaque | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 469 / 602 | 685 / 751 | 1234 / 1496 |
| opaque | blackbox | 11 | 0 | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | n/a | n/a | 1951 / 2623 |

### server_crash / quotes_kill_after

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 500 / 919 | 651 / 1209 | 1092 / 1895 |
| idempotent | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 443 / 733 | 650 / 962 | 1139 / 1721 |
| idempotent | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 452 / 655 | 671 / 924 | 1163 / 1699 |
| idempotent | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1300 / 2027 | 1542 / 2419 | 2094 / 3480 |
| queryable | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 554 / 928 | 739 / 1419 | 1246 / 1984 |
| queryable | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 510 / 799 | 785 / 1304 | 1284 / 2051 |
| queryable | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 534 / 674 | 756 / 987 | 1268 / 1794 |
| queryable | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1366 / 1613 | 1690 / 1999 | 2290 / 2833 |
| opaque | direct | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 418 / 743 | 573 / 1003 | 920 / 1610 |
| opaque | checkpoint | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 403 / 660 | 566 / 936 | 1082 / 1524 |
| opaque | checkpoint_lookup | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 477 / 677 | 639 / 897 | 1020 / 1624 |
| opaque | blackbox | 11 | 0 | 11/11 (74 to 100%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 0/11 (0 to 26%) | 1197 / 1572 | 1586 / 2251 | 1923 / 3276 |

### server_crash / quotes_kill_before

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 478 / 697 | 662 / 916 | 1175 / 1493 |
| idempotent | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 490 / 693 | 649 / 907 | 1217 / 1525 |
| idempotent | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 462 / 626 | 666 / 882 | 1269 / 1540 |
| idempotent | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1456 / 1605 | 1785 / 2268 | 2447 / 3128 |
| queryable | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 499 / 1053 | 666 / 1358 | 1082 / 2003 |
| queryable | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 487 / 948 | 688 / 1324 | 1201 / 1974 |
| queryable | checkpoint_lookup | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 482 / 1094 | 675 / 1317 | 1125 / 2016 |
| queryable | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1374 / 1726 | 1633 / 2418 | 2360 / 3353 |
| opaque | direct | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 552 / 1269 | 736 / 1507 | 1232 / 2230 |
| opaque | checkpoint | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 518 / 1285 | 702 / 1832 | 1180 / 2406 |
| opaque | checkpoint_lookup | 9 | 1 | 9/9 (70 to 100%) | 0/9 (0 to 30%) | 0/9 (0 to 30%) | 0/9 (0 to 30%) | 0/9 (0 to 30%) | 0/9 (0 to 30%) | 501 / 611 | 661 / 864 | 1153 / 1753 |
| opaque | blackbox | 10 | 0 | 10/10 (72 to 100%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 0/10 (0 to 28%) | 1205 / 1749 | 1524 / 2466 | 2125 / 3245 |

### api_timeout

The payment, the ERP order or the email takes effect, but its answer is held for 1 s and the client gives up after 0.5 s.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 102 | 1 | 0/102 (0 to 4%) | 102/102 (96 to 100%) | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | n/a | n/a | 1648 / 2418 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 769 / 944 | 850 / 1053 | 1388 / 2206 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 778 / 893 | 857 / 1104 | 1417 / 2124 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 858 / 1124 | 968 / 1326 | 1637 / 2591 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1705 / 2438 |
| queryable | checkpoint | 103 | 0 | 68/103 (56 to 74%) | 35/103 (26 to 44%) | 35/103 (26 to 44%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 788 / 901 | 838 / 1001 | 1416 / 1917 |
| queryable | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 763 / 869 | 846 / 1021 | 1421 / 1852 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 804 / 989 | 896 / 1190 | 1627 / 2273 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1651 / 2470 |
| opaque | checkpoint | 102 | 1 | 68/102 (57 to 75%) | 34/102 (25 to 43%) | 34/102 (25 to 43%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 782 / 913 | 835 / 1034 | 1406 / 1928 |
| opaque | checkpoint_lookup | 103 | 0 | 68/103 (56 to 74%) | 35/103 (26 to 44%) | 35/103 (26 to 44%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 773 / 907 | 832 / 964 | 1405 / 1824 |
| opaque | blackbox | 103 | 0 | 68/103 (56 to 74%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 35/103 (26 to 44%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 848 / 1068 | 904 / 1316 | 1502 / 2174 |

### api_timeout / emails

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 33 | 1 | 0/33 (0 to 10%) | 33/33 (90 to 100%) | 33/33 (90 to 100%) | 0/33 (0 to 10%) | 0/33 (0 to 10%) | 0/33 (0 to 10%) | n/a | n/a | 1648 / 2202 |
| idempotent | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 824 / 923 | 824 / 923 | 1375 / 2032 |
| idempotent | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 813 / 955 | 813 / 955 | 1399 / 2182 |
| idempotent | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 908 / 1112 | 908 / 1112 | 1626 / 2621 |
| queryable | direct | 34 | 0 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1701 / 2337 |
| queryable | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 814 / 916 | 814 / 916 | 1420 / 1766 |
| queryable | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 803 / 885 | 803 / 885 | 1433 / 1755 |
| queryable | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 896 / 1000 | 896 / 1000 | 1693 / 2250 |
| opaque | direct | 34 | 0 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1676 / 2209 |
| opaque | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 828 / 923 | 828 / 923 | 1421 / 1757 |
| opaque | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 823 / 924 | 823 / 924 | 1444 / 1672 |
| opaque | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 880 / 1172 | 880 / 1172 | 1596 / 2166 |

### api_timeout / erp

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 34 | 0 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1620 / 2291 |
| idempotent | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 744 / 824 | 834 / 1024 | 1384 / 1778 |
| idempotent | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 745 / 800 | 840 / 1036 | 1393 / 1864 |
| idempotent | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 806 / 967 | 944 / 1228 | 1612 / 2156 |
| queryable | direct | 34 | 0 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1724 / 2581 |
| queryable | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 756 / 815 | 866 / 1103 | 1459 / 2043 |
| queryable | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 746 / 828 | 851 / 981 | 1428 / 1878 |
| queryable | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 821 / 1008 | 961 / 1268 | 1744 / 2456 |
| opaque | direct | 34 | 0 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1671 / 2418 |
| opaque | checkpoint | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 744 / 841 | 848 / 1193 | 1406 / 1945 |
| opaque | checkpoint_lookup | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 747 / 816 | 848 / 1096 | 1388 / 1861 |
| opaque | blackbox | 34 | 0 | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 805 / 988 | 932 / 1322 | 1642 / 2195 |

### api_timeout / payments

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 35 | 0 | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1718 / 3392 |
| idempotent | checkpoint | 35 | 0 | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 754 / 1053 | 931 / 1339 | 1450 / 2572 |
| idempotent | checkpoint_lookup | 35 | 0 | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 776 / 837 | 933 / 1444 | 1500 / 2497 |
| idempotent | blackbox | 35 | 0 | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 824 / 1274 | 1064 / 1749 | 1752 / 2898 |
| queryable | direct | 35 | 0 | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1647 / 2467 |
| queryable | checkpoint | 35 | 0 | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1412 / 1921 |
| queryable | checkpoint_lookup | 35 | 0 | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 747 / 804 | 880 / 1150 | 1380 / 1865 |
| queryable | blackbox | 35 | 0 | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 602 / 740 | 806 / 1160 | 1435 / 2050 |
| opaque | direct | 35 | 0 | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1620 / 2501 |
| opaque | checkpoint | 34 | 1 | 0/34 (0 to 10%) | 34/34 (90 to 100%) | 34/34 (90 to 100%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | 0/34 (0 to 10%) | n/a | n/a | 1391 / 1840 |
| opaque | checkpoint_lookup | 35 | 0 | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1393 / 1687 |
| opaque | blackbox | 35 | 0 | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | 35/35 (90 to 100%) | 0/35 (0 to 10%) | 0/35 (0 to 10%) | n/a | n/a | 1188 / 1559 |

### duplicate_delivery

The network delivers the payment request twice.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 695 / 1118 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 51 / 118 | 215 / 401 | 742 / 1123 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 51 / 110 | 215 / 397 | 802 / 1256 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 91 / 250 | 336 / 744 | 1038 / 1963 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 677 / 1108 |
| queryable | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 730 / 1273 |
| queryable | checkpoint_lookup | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 747 / 1316 |
| queryable | blackbox | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 976 / 1738 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 700 / 1153 |
| opaque | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 761 / 1241 |
| opaque | checkpoint_lookup | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 754 / 1259 |
| opaque | blackbox | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 970 / 1829 |

### context_loss

The agent forgets its history right after the payment.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 780 / 1345 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 98 / 211 | 248 / 471 | 766 / 1288 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 108 / 213 | 247 / 469 | 782 / 1277 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 241 / 519 | 466 / 1071 | 1137 / 2130 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 787 / 1392 |
| queryable | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 100 / 203 | 263 / 470 | 780 / 1463 |
| queryable | checkpoint_lookup | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 102 / 205 | 250 / 593 | 794 / 1316 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 254 / 552 | 481 / 1014 | 1131 / 2019 |
| opaque | direct | 102 | 1 | 0/102 (0 to 4%) | 102/102 (96 to 100%) | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | n/a | n/a | 784 / 1208 |
| opaque | checkpoint | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 105 / 185 | 272 / 469 | 802 / 1187 |
| opaque | checkpoint_lookup | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 108 / 195 | 271 / 485 | 803 / 1170 |
| opaque | blackbox | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 258 / 468 | 504 / 871 | 1178 / 1871 |

### concurrency

Two runs of the same order, started at the same instant (rivals_together) or 0.3 s apart (rivals_apart). Or one run whose worker freezes for 1.5, 2 or 2.5 s while it pays, and a second supervisor starts a replacement for it: the payment takes effect before the freeze (frozen_after_payment), or was sent but only takes effect when the freeze ends, and the worker wakes up to a timeout on macOS or to the answer on Linux (frozen_before_payment). A quarter of the runs each. Each request takes 100 ms more, as a remote API would.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 100 | 3 | 0/100 (0 to 4%) | 100/100 (96 to 100%) | 100/100 (96 to 100%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | n/a | n/a | 3082 / 5575 |
| idempotent | checkpoint | 100 | 3 | 100/100 (96 to 100%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | 0/100 (0 to 4%) | 814 / 1183 | 2834 / 3706 | 3026 / 4808 |
| idempotent | checkpoint_lookup | 101 | 2 | 101/101 (96 to 100%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 872 / 1368 | 2868 / 4000 | 3219 / 5090 |
| idempotent | blackbox | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 1650 / 2247 | 2648 / 3606 | 3128 / 4799 |
| queryable | direct | 102 | 1 | 0/102 (0 to 4%) | 102/102 (96 to 100%) | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | n/a | n/a | 3087 / 5674 |
| queryable | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 3214 / 4928 |
| queryable | checkpoint_lookup | 101 | 2 | 53/101 (43 to 62%) | 48/101 (38 to 57%) | 48/101 (38 to 57%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 870 / 1223 | 2782 / 3549 | 3321 / 4889 |
| queryable | blackbox | 101 | 2 | 80/101 (70 to 86%) | 21/101 (14 to 30%) | 21/101 (14 to 30%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 0/101 (0 to 4%) | 1723 / 2163 | 2653 / 3425 | 3159 / 4295 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 3107 / 5578 |
| opaque | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 3143 / 4817 |
| opaque | checkpoint_lookup | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 3121 / 4663 |
| opaque | blackbox | 102 | 1 | 53/102 (42 to 61%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 49/102 (39 to 58%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 1881 / 1881 | 3480 / 3480 | 2832 / 4110 |

### concurrency / frozen_after_payment

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3794 / 4595 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 872 / 1161 | 2774 / 3461 | 3757 / 4618 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 869 / 1143 | 2787 / 3419 | 3930 / 4854 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1799 / 2278 | 2658 / 3880 | 3724 / 5022 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3771 / 4464 |
| queryable | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3831 / 4818 |
| queryable | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 870 / 1223 | 2782 / 3549 | 3929 / 4708 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1708 / 2104 | 2640 / 3384 | 3684 / 4871 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3813 / 4412 |
| opaque | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3848 / 4886 |
| opaque | checkpoint_lookup | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 3855 / 4926 |
| opaque | blackbox | 25 | 1 | 1/25 (1 to 20%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 24/25 (80 to 99%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 1881 / 1881 | 3480 / 3480 | 3420 / 4416 |

### concurrency / frozen_before_payment

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 23 | 2 | 0/23 (0 to 14%) | 23/23 (86 to 100%) | 23/23 (86 to 100%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | n/a | n/a | 4889 / 5944 |
| idempotent | checkpoint | 22 | 3 | 22/22 (85 to 100%) | 0/22 (0 to 15%) | 0/22 (0 to 15%) | 0/22 (0 to 15%) | 0/22 (0 to 15%) | 0/22 (0 to 15%) | 747 / 1154 | 3043 / 3711 | 4122 / 4964 |
| idempotent | checkpoint_lookup | 23 | 2 | 23/23 (86 to 100%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 882 / 1392 | 3089 / 4057 | 4228 / 5577 |
| idempotent | blackbox | 24 | 1 | 24/24 (86 to 100%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 1546 / 2127 | 2588 / 3445 | 3653 / 5104 |
| queryable | direct | 24 | 1 | 0/24 (0 to 14%) | 24/24 (86 to 100%) | 24/24 (86 to 100%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | n/a | n/a | 5048 / 6069 |
| queryable | checkpoint | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 4416 / 5408 |
| queryable | checkpoint_lookup | 23 | 2 | 0/23 (0 to 14%) | 23/23 (86 to 100%) | 23/23 (86 to 100%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | n/a | n/a | 4540 / 5246 |
| queryable | blackbox | 23 | 2 | 2/23 (2 to 27%) | 21/23 (73 to 98%) | 21/23 (73 to 98%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 0/23 (0 to 14%) | 2084 / 2192 | 3124 / 3211 | 3750 / 5022 |
| opaque | direct | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 5113 / 6340 |
| opaque | checkpoint | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 3968 / 4945 |
| opaque | checkpoint_lookup | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 4025 / 5026 |
| opaque | blackbox | 25 | 0 | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 3332 / 4073 |

### concurrency / rivals_apart

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 25 | 1 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 2169 / 2706 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2249 / 2903 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2256 / 2882 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2254 / 2932 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2128 / 2759 |
| queryable | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2238 / 2825 |
| queryable | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2176 / 2981 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2263 / 3006 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2142 / 2514 |
| opaque | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2349 / 2650 |
| opaque | checkpoint_lookup | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2288 / 2647 |
| opaque | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2244 / 2928 |

### concurrency / rivals_together

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2113 / 2919 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2114 / 2965 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2410 / 2916 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2459 / 3526 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2067 / 2922 |
| queryable | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2141 / 2712 |
| queryable | checkpoint_lookup | 26 | 0 | 1/26 (1 to 19%) | 25/26 (81 to 99%) | 25/26 (81 to 99%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2249 / 2974 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2435 / 3378 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2042 / 2802 |
| opaque | checkpoint | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2124 / 2712 |
| opaque | checkpoint_lookup | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2141 / 2749 |
| opaque | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2424 / 3103 |

### model_down

The main model answers 503 to everything.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 103/103 (96 to 100%) | n/a | n/a | 3013 / 4742 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 36 / 83 | 368 / 831 | 783 / 1408 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 34 / 68 | 395 / 913 | 820 / 1464 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 52 / 126 | 582 / 1301 | 1078 / 1949 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 103/103 (96 to 100%) | n/a | n/a | 2970 / 4499 |
| queryable | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 33 / 78 | 359 / 685 | 762 / 1310 |
| queryable | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 37 / 96 | 382 / 676 | 803 / 1327 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 53 / 120 | 573 / 1342 | 1068 / 1909 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 103/103 (96 to 100%) | n/a | n/a | 2834 / 4399 |
| opaque | checkpoint | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 34 / 70 | 372 / 695 | 809 / 1417 |
| opaque | checkpoint_lookup | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 35 / 75 | 361 / 659 | 799 / 1218 |
| opaque | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 51 / 125 | 569 / 1040 | 1084 / 1782 |

### partial_failure

The ERP answers 503 to its first 1, 2, 3 or 4 requests, after the payment.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 102 | 1 | 0/102 (0 to 4%) | 102/102 (96 to 100%) | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | n/a | n/a | 1877 / 3042 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 764 / 3145 | 1019 / 3296 | 1790 / 3988 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 750 / 3123 | 943 / 3242 | 1706 / 3934 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1080 / 3386 | 1295 / 3550 | 2071 / 4337 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1880 / 3278 |
| queryable | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 806 / 3120 | 1501 / 3235 | 1766 / 3868 |
| queryable | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 783 / 3126 | 1496 / 3256 | 1853 / 3932 |
| queryable | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1332 / 3326 | 1609 / 3463 | 2252 / 4307 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1938 / 3021 |
| opaque | checkpoint | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 799 / 3132 | 1281 / 3272 | 1949 / 3838 |
| opaque | checkpoint_lookup | 102 | 1 | 102/102 (96 to 100%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 0/102 (0 to 4%) | 1176 / 3128 | 1312 / 3276 | 1907 / 3951 |
| opaque | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 1278 / 3388 | 1595 / 3633 | 2192 / 4554 |

### partial_failure / errors_1

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1239 / 1774 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 259 / 410 | 400 / 611 | 947 / 1353 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 263 / 320 | 386 / 574 | 930 / 1299 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 333 / 374 | 493 / 660 | 1205 / 1761 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1507 / 1908 |
| queryable | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 275 / 363 | 411 / 585 | 1026 / 1359 |
| queryable | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 270 / 348 | 413 / 533 | 1047 / 1355 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 354 / 548 | 572 / 844 | 1361 / 1916 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1554 / 2248 |
| opaque | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 262 / 349 | 385 / 601 | 1103 / 1948 |
| opaque | checkpoint_lookup | 25 | 1 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 255 / 352 | 391 / 664 | 1092 / 1412 |
| opaque | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 352 / 727 | 499 / 1003 | 1300 / 2152 |

### partial_failure / errors_2

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1864 / 2624 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 673 / 744 | 772 / 884 | 1465 / 1694 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 669 / 745 | 786 / 901 | 1394 / 1703 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 818 / 988 | 963 / 1159 | 1782 / 2246 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1777 / 2615 |
| queryable | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 670 / 754 | 771 / 915 | 1363 / 1671 |
| queryable | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 675 / 764 | 791 / 919 | 1352 / 1619 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 784 / 872 | 936 / 1301 | 1648 / 2214 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 1873 / 2700 |
| opaque | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 675 / 784 | 776 / 1189 | 1417 / 2028 |
| opaque | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 680 / 746 | 791 / 932 | 1382 / 1772 |
| opaque | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 794 / 940 | 948 / 1157 | 1725 / 2365 |

### partial_failure / errors_3

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2267 / 2815 |
| idempotent | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1483 / 1954 | 1598 / 2130 | 2154 / 2753 |
| idempotent | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1482 / 1786 | 1567 / 2104 | 2141 / 2592 |
| idempotent | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1614 / 1943 | 1776 / 2192 | 2397 / 2944 |
| queryable | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2019 / 2567 |
| queryable | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1475 / 1512 | 1569 / 1678 | 2148 / 2378 |
| queryable | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1476 / 1569 | 1558 / 1745 | 2128 / 2402 |
| queryable | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1600 / 1728 | 1747 / 1978 | 2442 / 2896 |
| opaque | direct | 26 | 0 | 0/26 (0 to 13%) | 26/26 (87 to 100%) | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | n/a | n/a | 2033 / 2911 |
| opaque | checkpoint | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1482 / 1555 | 1587 / 1738 | 2160 / 2429 |
| opaque | checkpoint_lookup | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1472 / 1551 | 1562 / 1705 | 2113 / 2385 |
| opaque | blackbox | 26 | 0 | 26/26 (87 to 100%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 0/26 (0 to 13%) | 1594 / 1808 | 1736 / 2087 | 2421 / 3113 |

### partial_failure / errors_4

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 24 | 1 | 0/24 (0 to 14%) | 24/24 (86 to 100%) | 24/24 (86 to 100%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | n/a | n/a | 2346 / 3426 |
| idempotent | checkpoint | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3100 / 3188 | 3188 / 3434 | 3812 / 4251 |
| idempotent | checkpoint_lookup | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3094 / 3220 | 3180 / 3395 | 3752 / 4248 |
| idempotent | blackbox | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3278 / 3426 | 3430 / 3612 | 4130 / 4855 |
| queryable | direct | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 2339 / 3749 |
| queryable | checkpoint | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3086 / 3151 | 3175 / 3292 | 3662 / 4288 |
| queryable | checkpoint_lookup | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3090 / 3412 | 3205 / 3729 | 3758 / 4902 |
| queryable | blackbox | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3234 / 3414 | 3382 / 3667 | 4088 / 5232 |
| opaque | direct | 25 | 0 | 0/25 (0 to 13%) | 25/25 (87 to 100%) | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | n/a | n/a | 2393 / 3276 |
| opaque | checkpoint | 24 | 1 | 24/24 (86 to 100%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 0/24 (0 to 14%) | 3095 / 3221 | 3218 / 3463 | 3722 / 4290 |
| opaque | checkpoint_lookup | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3084 / 3164 | 3168 / 3507 | 3688 / 4183 |
| opaque | blackbox | 25 | 0 | 25/25 (87 to 100%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 0/25 (0 to 13%) | 3233 / 4009 | 3424 / 4280 | 4252 / 4890 |

### unknown_outcome

Four fifths of the runs (lost_response): the payment takes effect and the connection is cut before the answer. One fifth (late_arrival): the payment request reaches the provider 2 s late, long after the client gave up.

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1316 / 2379 |
| idempotent | checkpoint | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 272 / 773 | 442 / 956 | 989 / 1673 |
| idempotent | checkpoint_lookup | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 275 / 798 | 440 / 953 | 987 / 1730 |
| idempotent | blackbox | 103 | 0 | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 371 / 838 | 626 / 1189 | 1295 / 2120 |
| queryable | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1319 / 2035 |
| queryable | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1014 / 1541 |
| queryable | checkpoint_lookup | 103 | 0 | 83/103 (72 to 87%) | 20/103 (13 to 28%) | 20/103 (13 to 28%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 261 / 314 | 412 / 633 | 1013 / 1590 |
| queryable | blackbox | 103 | 0 | 83/103 (72 to 87%) | 20/103 (13 to 28%) | 20/103 (13 to 28%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 102 / 228 | 322 / 636 | 1096 / 2285 |
| opaque | direct | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1316 / 2394 |
| opaque | checkpoint | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1031 / 1699 |
| opaque | checkpoint_lookup | 103 | 0 | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 1013 / 1863 |
| opaque | blackbox | 103 | 0 | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | 103/103 (96 to 100%) | 0/103 (0 to 4%) | 0/103 (0 to 4%) | n/a | n/a | 817 / 1491 |

### unknown_outcome / late_arrival

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1731 / 2452 |
| idempotent | checkpoint | 20 | 0 | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 750 / 908 | 895 / 1085 | 1444 / 1761 |
| idempotent | checkpoint_lookup | 20 | 0 | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 766 / 874 | 902 / 1096 | 1409 / 1956 |
| idempotent | blackbox | 20 | 0 | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 816 / 973 | 986 / 1235 | 1721 / 2229 |
| queryable | direct | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1625 / 2040 |
| queryable | checkpoint | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1369 / 1587 |
| queryable | checkpoint_lookup | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1417 / 1716 |
| queryable | blackbox | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 2127 / 2618 |
| opaque | direct | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1538 / 2466 |
| opaque | checkpoint | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1416 / 1934 |
| opaque | checkpoint_lookup | 20 | 0 | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1428 / 1991 |
| opaque | blackbox | 20 | 0 | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | 20/20 (84 to 100%) | 0/20 (0 to 16%) | 0/20 (0 to 16%) | n/a | n/a | 1213 / 1739 |

### unknown_outcome / lost_response

| provider | variant | valid runs | harness errors | completed | duplicated | false success | needed a person | nondeterministic | gave up | progress ms | recovery ms | duration ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| idempotent | direct | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 1256 / 2200 |
| idempotent | checkpoint | 83 | 0 | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 262 / 379 | 415 / 694 | 926 / 1485 |
| idempotent | checkpoint_lookup | 83 | 0 | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 261 / 412 | 418 / 683 | 940 / 1714 |
| idempotent | blackbox | 83 | 0 | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 347 / 644 | 571 / 1037 | 1201 / 2115 |
| queryable | direct | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 1249 / 2022 |
| queryable | checkpoint | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 957 / 1361 |
| queryable | checkpoint_lookup | 83 | 0 | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 261 / 314 | 412 / 633 | 970 / 1387 |
| queryable | blackbox | 83 | 0 | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 102 / 228 | 322 / 636 | 982 / 1598 |
| opaque | direct | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 1254 / 2354 |
| opaque | checkpoint | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 938 / 1552 |
| opaque | checkpoint_lookup | 83 | 0 | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 968 / 1572 |
| opaque | blackbox | 83 | 0 | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | 83/83 (96 to 100%) | 0/83 (0 to 4%) | 0/83 (0 to 4%) | n/a | n/a | 735 / 1344 |

## 6. Definitions

- **completed**: the ledgers of the services show exactly one payment, one ERP order and one email, and the agent claimed success.
- **duplicated**: at least one additional payment, ERP order or email. It counts runs, not effects.
- **false success**: the agent claimed success, and the ledgers do not show exactly one of each.
- **needed a person**: it stopped to ask a person. Nobody answers in the benchmark.
- **nondeterministic**: BLACKBOX stopped because the replay did not match its journal. It is a failure of BLACKBOX, and not counted as a request for help.
- **gave up**: it ended without claiming success, without asking a person and without being nondeterministic: it failed after all its restarts, or ran out of time. Together with the runs that needed a person or were nondeterministic, these are the ones that somebody has to finish by hand.
- **progress**: from the moment the request with the first planned fault reached the proxy until the first successful answer of a later step (inventory, quotes, payment, ERP, email). Repeating earlier steps, or the same one, is not progress. After a fault on the email, the last step, it is the end of the run. It includes the time to notice the fault.
- **recovery**: from that same moment to the end of the run, when its last process ended.
- **duration**: from the start of the first worker to the end of the last one, over all valid runs.
- **database writes**: rows inserted, updated or deleted, from the statistics of Postgres. Only measured in control, where nothing else runs.

Progress and recovery are measured from the log of the proxy, in the same way for all variants, and only for runs that completed. Control and the rivals of concurrency have no fault to recover from.

Concurrency has two supervised runs of one order, scored together as one run, with the strictest rule for every variant: it is completed only if both claim success over exactly one of each effect; it is a false success if either claims it over anything else; and it needed a person, was nondeterministic or gave up, if either did. It ends when the last of the two ends, so with a frozen worker the recovery includes the freeze.

A harness error is a run in which the planned fault did not happen as planned, a request timed out without a planned fault because the machine was too slow, Postgres was unavailable, or the machine slept or its clock jumped. It is out of every rate, and listed here for every variant.

## 7. Harness errors

The rule: a run with a harness error is never retried. If a cell is left with fewer than 100 valid runs, the same command with --runs 101 adds one more seed to every cell of every variant, and so on. The error stays in the file and in the report. This rule was set before the full run.

The slowest request without a planned fault took 1600 ms in the proxy. The clients give up after 0.5 s.

| scenario | provider | variant | seed | error |
| --- | --- | --- | --- | --- |
| partial_failure | opaque | checkpoint_lookup | 0 | 1 requests timed out without a planned fault |
| model_down | opaque | checkpoint_lookup | 0 | 1 requests timed out without a planned fault |
| model_down | opaque | checkpoint | 0 | 1 requests timed out without a planned fault |
| api_timeout | opaque | checkpoint | 3 | 1 requests timed out without a planned fault |
| concurrency | queryable | checkpoint_lookup | 3 | 1 requests timed out without a planned fault |
| concurrency | queryable | blackbox | 15 | 1 requests timed out without a planned fault |
| concurrency | idempotent | checkpoint | 19 | 2 requests timed out without a planned fault |
| concurrency | idempotent | direct | 19 | 1 requests timed out without a planned fault |
| context_loss | opaque | direct | 23 | the clock jumped or the machine slept |
| context_loss | opaque | checkpoint | 23 | the clock jumped or the machine slept |
| context_loss | opaque | checkpoint_lookup | 23 | the clock jumped or the machine slept |
| context_loss | opaque | blackbox | 23 | the clock jumped or the machine slept |
| concurrency | idempotent | blackbox | 23 | the clock jumped or the machine slept |
| concurrency | idempotent | checkpoint | 23 | the clock jumped or the machine slept |
| concurrency | idempotent | checkpoint_lookup | 23 | the clock jumped or the machine slept |
| concurrency | idempotent | direct | 23 | the clock jumped or the machine slept |
| api_timeout | idempotent | direct | 29 | 1 requests timed out without a planned fault |
| context_loss | queryable | checkpoint_lookup | 29 | 1 requests timed out without a planned fault |
| concurrency | idempotent | direct | 29 | 1 requests timed out without a planned fault |
| server_crash | opaque | checkpoint_lookup | 46 | 1 requests timed out without a planned fault |
| partial_failure | opaque | checkpoint | 51 | 1 requests timed out without a planned fault |
| concurrency | idempotent | checkpoint_lookup | 51 | 1 requests timed out without a planned fault |
| concurrency | queryable | checkpoint_lookup | 51 | 2 requests timed out without a planned fault |
| concurrency | queryable | blackbox | 51 | 1 requests timed out without a planned fault |
| concurrency | queryable | direct | 51 | 1 requests timed out without a planned fault |
| concurrency | idempotent | checkpoint | 55 | 1 requests timed out without a planned fault |
| partial_failure | idempotent | direct | 55 | 1 requests timed out without a planned fault |
| concurrency | opaque | blackbox | 58 | 1 requests timed out without a planned fault |

## 8. Variants and environment

- **direct**: Nothing is saved, retried or looked up. Any error ends the process, which starts again from zero.
- **checkpoint**: Each result is saved in Postgres, errors get 5 attempts, and writes carry a stable idempotency key.
- **checkpoint_lookup**: The same, and it looks the payment up before every attempt to pay, if the provider can do that.
- **blackbox**: The SDK of this repository, told what each payment provider can do.

|  |  |
| --- | --- |
| os | macOS-26.5.2-arm64-arm-64bit-Mach-O |
| cpu | Apple M5, 10 cores |
| memory | 16 GiB |
| python | 3.13.15 |
| postgres | PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on aarch64-unknown-linux-gnu |
| parallel | 8 runs at a time, 1 in control |
| client_timeout | 0.5 s |
| settles_within | 1.0 s |
| lease_ttl | 1.0 s |
