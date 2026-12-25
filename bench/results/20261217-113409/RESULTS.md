# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 42/45 (93%) | 1.11 | 1.0 | 997,985 |
| Search agent reading up to 128K tokens | 17/45 (38%) | 0.11 | 1.0 | 40,063 |
| Same input in 128K-token windows | 45/45 (100%) | 2.78 | 8.3 | 121,865 |
| BM25 retrieval into 128K tokens | 42/45 (93%) | 0.89 | 1.0 | 121,566 |
| BM25 retrieval, generic queries only (no tickets) | 39/45 (87%) | 0.33 | 1.0 | 120,390 |
| Each agent reviewed on its own | 0/45 (0%) | 4.67 | 4.0 | 685,889 |

Every Savant call made for this folder (including superseded trials and token measurements): 521 calls, 71,842,434 prompt tokens (39,222,144 cached), $5.10 at list price.
