# Benchmark Report — Multi-Model NL→SQL Evaluation

**Run:** `20261201_162132`  
**Models tested:** 5  
**Languages:** english, kanglish, kannada  
**Questions:** 10  

---
## 1. Overall Summary

| Metric | Value |
|--------|-------|
| Total evaluations    | 150 |
| Valid SQL Rate       | 96.0% |
| Execution Accuracy   | 12.2% |
| Exact Match Rate     | 1.3% |
| Partial Match (avg)  | 83.0% |
| Pairwise Agreement   | 20.7% |
| Avg Latency          | 6.952 s |

---
## 2. RQ1 — Which Model Performs Best?

*Metrics aggregated across all languages and questions.*

| Model | Valid SQL | Exec Acc | Exact Match | Partial Match | Pairwise Agree | Avg Latency |
|-------|:---------:|:--------:|:-----------:|:-------------:|:--------------:|:-----------:|
| Qwen2.5-Coder 7B | 96.7% | 25.0% | 6.7% | 86.3% | 20.0% | 9.479 s |
| DeepSeek-Coder 6.7B | 86.7% | 12.0% | 0.0% | 73.3% | 23.3% | 6.376 s |
| Gemma 3 12B | 100.0% | 11.1% | 0.0% | 96.7% | 16.7% | 12.807 s |
| Llama 3.1 8B (GPT-OSS) | 100.0% | 7.7% | 0.0% | 98.3% | 26.7% | 2.889 s |
| SQLCoder 7B | 96.7% | 4.8% | 0.0% | 60.2% | 16.7% | 3.21 s |

---
## 3. RQ2 — Does Language (English / Kanglish / Kannada) Affect Accuracy?

*Metrics aggregated across all models per language.*

| Language | Valid SQL | Exec Acc | Exact Match | Avg Latency |
|----------|:---------:|:--------:|:-----------:|:-----------:|
| English | 96.0% | 20.0% | 2.0% | 7.186 s |
| Kanglish | 94.0% | 9.5% | 2.0% | 6.858 s |
| Kannada | 98.0% | 7.3% | 0.0% | 6.813 s |

---
## 4. RQ3 — Model × Language Execution Accuracy Heat Table

| Model | English | Kanglish | Kannada |
|-------|:---------:|:---------:|:---------:|
| Qwen2.5-Coder 7B | 25.0% | 37.5% | 12.5% |
| DeepSeek-Coder 6.7B | 25.0% | 11.1% | 0.0% |
| Gemma 3 12B | 11.1% | 0.0% | 22.2% |
| Llama 3.1 8B (GPT-OSS) | 25.0% | 0.0% | 0.0% |
| SQLCoder 7B | 14.3% | 0.0% | 0.0% |

---
## 5. SQL Validity Analysis

**Top rejection reasons:**

- `Query blocked` — 3 times
- `Model returned BLOCKED_QUERY or empty` — 2 times
- `Only SELECT queries are permitted.` — 1 times

---
## 6. Latency Analysis

| Model | Min (s) | Max (s) | Avg (s) |
|-------|:-------:|:-------:|:-------:|
| Qwen2.5-Coder 7B | 2.33 | 10.70 | 9.48 |
| DeepSeek-Coder 6.7B | 4.27 | 10.56 | 6.38 |
| Gemma 3 12B | 11.48 | 14.56 | 12.81 |
| Llama 3.1 8B (GPT-OSS) | 2.25 | 5.13 | 2.89 |
| SQLCoder 7B | 2.35 | 9.46 | 3.21 |

---
## 7. Findings & Open Questions

> *(Auto-generated placeholder — fill in your analysis after reviewing the tables above.)*

- **Best model overall:** *(to be filled)*
- **Language impact:** *(Does Kannada input hurt accuracy more than Kanglish?)*
- **Ensemble potential:** *(If top-2 models agree, does accuracy improve?)*
- **Failure modes:** *(What types of questions fail most?)*

---
## Appendix — Run Configuration

```json
{
  "models": [
    "qwen2.5-coder:7b",
    "deepseek-coder:6.7b",
    "gemma3:12b",
    "llama3.1:8b",
    "sqlcoder:7b"
  ],
  "languages": [
    "english",
    "kanglish",
    "kannada"
  ],
  "questions_total": 10,
  "difficulty": null,
  "domain": null,
  "ollama_url": "http://localhost:11434",
  "inference_time_s": 1044.6,
  "total_runs": 150
}
```