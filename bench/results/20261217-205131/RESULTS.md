# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 13/18 (72%) | 0.33 | 1.0 | 1,401,378 |
| Search agent (search & read tools) | 5/18 (28%) | 0.0 | 1.0 | 43,891 |
| Each agent reviewed on its own | 0/18 (0%) | 4.67 | 8.0 | 721,895 |

Found, by kind of conflict:

| Condition | direct | incidental |
|---|---|---|
| Whole picture, one request (Control Tower) | 6/6 | 7/12 |
| Search agent (search & read tools) | 3/6 | 2/12 |
| Each agent reviewed on its own | 0/6 | 0/12 |

Every Savant call made for this folder (including token measurements): 87 calls, 22,333,031 prompt tokens (13,861,504 cached), $1.13 at list price.
