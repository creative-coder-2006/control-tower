# Split-test results

| Condition | Planted conflicts found | Other verified findings per trial | Requests per trial | Largest request (tokens) |
|---|---|---|---|---|
| Whole picture, one request (Control Tower) | 13/18 (72%) | 0.33 | 1.0 | 1,401,378 |
| Search agent reading up to 128K tokens | 5/18 (28%) | 0.0 | 1.0 | 43,891 |
| Same material in consecutive 128K-token windows | 15/18 (83%) | 5.67 | 12.0 | 121,808 |
| BM25 retrieval into 128K tokens | 13/18 (72%) | 0.0 | 1.0 | 120,903 |
| BM25 retrieval, generic queries only (no tickets) | 11/18 (61%) | 0.0 | 1.0 | 121,786 |
| Each agent reviewed on its own | 0/18 (0%) | 4.67 | 8.0 | 721,895 |

Found, by kind of conflict:

| Condition | direct | incidental |
|---|---|---|
| Whole picture, one request (Control Tower) | 6/6 | 7/12 |
| Search agent reading up to 128K tokens | 3/6 | 2/12 |
| Same material in consecutive 128K-token windows | 6/6 | 9/12 |
| BM25 retrieval into 128K tokens | 6/6 | 7/12 |
| BM25 retrieval, generic queries only (no tickets) | 6/6 | 5/12 |
| Each agent reviewed on its own | 0/6 | 0/12 |

Every Savant call made for this folder (including superseded trials and token measurements): 169 calls, 31,963,788 prompt tokens (16,958,208 cached), $2.20 at list price.
