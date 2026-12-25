# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 14/18 (78%) | 0.67 | 1.0 | 680,197 |
| Search agent reading up to 128K tokens | 9/18 (50%) | 0.0 | 1.0 | 32,856 |
| Same material in consecutive 128K-token windows | 12/18 (67%) | 0.0 | 6.0 | 121,888 |
| BM25 retrieval into 128K tokens | 17/18 (94%) | 0.33 | 1.0 | 120,993 |
| BM25 retrieval, generic queries only (no tickets) | 16/18 (89%) | 0.33 | 1.0 | 120,132 |
| Each agent reviewed on its own | 1/18 (6%) | 2.67 | 4.0 | 519,096 |

Every Savant call made for this folder (including superseded trials and token measurements): 93 calls, 12,106,838 prompt tokens (9,042,176 cached), $0.77 at list price.
