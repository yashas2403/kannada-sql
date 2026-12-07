# Benchmark Report — Multi-Model NL→SQL Evaluation

**Run:** `20261207_160026`  
**Models tested:** 5  
**Languages:** english, kanglish, kannada  
**Questions:** 10  

---
## 1. Overall Summary

| Metric | Value |
|--------|-------|
| Total evaluations    | 150 |
| Valid SQL Rate       | 95.3% |
| Execution Rate       | 80.7% |
| Execution Accuracy   | 28.0% |
| Strict Exec Accuracy | 12.0% |
| Exact Match Rate     | 1.3% |
| Partial Match (avg)  | 73.7% |
| Pairwise Agreement   | 36.0% |
| Avg Latency          | 1.43 s |

---
## 2. RQ1 — Which Model Performs Best?

*Metrics aggregated across all languages and questions.*

| Model | Valid SQL | Exec Rate | Exec Acc | Strict EX | Exact Match | Partial Match | Pairwise Agree | Avg Latency |
|-------|:---------:|:---------:|:--------:|:---------:|:-----------:|:-------------:|:--------------:|:-----------:|
| Qwen2.5-Coder 7B | 100.0% | 90.0% | 43.3% | 26.7% | 6.7% | 85.1% | 40.0% | 0.97 s |
| Gemma 3 12B | 100.0% | 93.3% | 33.3% | 16.7% | 0.0% | 92.2% | 43.3% | 2.213 s |
| Llama 3.1 8B (GPT-OSS) | 100.0% | 83.3% | 33.3% | 3.3% | 0.0% | 82.8% | 43.3% | 0.691 s |
| DeepSeek-Coder 6.7B | 100.0% | 96.7% | 26.7% | 13.3% | 0.0% | 66.1% | 40.0% | 0.961 s |
| SQLCoder 7B | 76.7% | 40.0% | 3.3% | 0.0% | 0.0% | 42.1% | 13.3% | 2.314 s |

---
## 3. RQ2 — Does Language (English / Kanglish / Kannada) Affect Accuracy?

*Metrics aggregated across all models per language.*

| Language | Valid SQL | Exec Acc | Exact Match | Avg Latency |
|----------|:---------:|:--------:|:-----------:|:-----------:|
| English | 90.0% | 50.0% | 2.0% | 2.4 s |
| Kanglish | 96.0% | 16.0% | 2.0% | 1.205 s |
| Kannada | 100.0% | 18.0% | 0.0% | 0.684 s |

---
## 4. RQ3 — Model × Language Execution Accuracy Heat Table

| Model | English | Kanglish | Kannada |
|-------|:---------:|:---------:|:---------:|
| Qwen2.5-Coder 7B | 80.0% | 40.0% | 10.0% |
| DeepSeek-Coder 6.7B | 60.0% | 20.0% | 0.0% |
| Gemma 3 12B | 50.0% | 10.0% | 40.0% |
| Llama 3.1 8B (GPT-OSS) | 50.0% | 10.0% | 40.0% |
| SQLCoder 7B | 10.0% | 0.0% | 0.0% |

---
## 5. SQL Validity Analysis

**Top rejection reasons:**

- `Query blocked` — 7 times

---
## 6. Latency Analysis

| Model | Min (s) | Max (s) | Avg (s) |
|-------|:-------:|:-------:|:-------:|
| Qwen2.5-Coder 7B | 0.20 | 8.31 | 0.97 |
| DeepSeek-Coder 6.7B | 0.20 | 5.21 | 0.96 |
| Gemma 3 12B | 0.46 | 14.51 | 2.21 |
| Llama 3.1 8B (GPT-OSS) | 0.17 | 6.49 | 0.69 |
| SQLCoder 7B | 0.25 | 10.82 | 2.31 |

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
  "inference_time_s": 215.9,
  "total_runs": 150
}
```