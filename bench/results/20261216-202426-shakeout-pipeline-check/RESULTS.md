# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 1/1 (100%) | 0.0 | 1.0 | 30,791 |
| Search agent reading up to 128K tokens | 1/1 (100%) | 1.0 | 1.0 | 128,000 |
| Same input in 128K-token windows | 1/1 (100%) | 1.0 | 1.0 | 30,833 |
| BM25 retrieval into 128K tokens | 1/1 (100%) | 1.0 | 1.0 | 30,898 |
| Each agent reviewed on its own | 0/1 (0%) | 1.0 | 2.0 | 19,549 |

Savant calls: 13, prompt tokens 233,820 (cached 95,872), list-price cost $0.03.
