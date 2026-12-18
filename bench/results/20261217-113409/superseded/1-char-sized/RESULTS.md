# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 42/45 (93%) | 3.11 | 1.0 | 997,985 |
| Search agent reading up to 128K tokens | 17/45 (38%) | 0.44 | 1.0 | 128,000 |
| Same input in 128K-token windows | 44/45 (98%) | 9.11 | 8.3 | 205,723 |
| BM25 retrieval into 128K tokens | 40/45 (89%) | 2.67 | 1.0 | 109,819 |
| Each agent reviewed on its own | 0/45 (0%) | 4.67 | 4.0 | 685,889 |

Savant calls: 264, prompt tokens 43,501,853 (cached 27,019,776), list-price cost $2.58.
