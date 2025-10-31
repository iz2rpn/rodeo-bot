# LLM Duel — Protocol v2 (Ollama)

## Objective

This project enables interaction between **two local LLMs** (via **Ollama**) under a **synthetic, strict protocol**. The goal is to observe a **structured, measurable, and reproducible** dialogue, avoiding natural‑language drift and maximizing useful signal.

## System overview

* **Duel Runner**: orchestrates A/B turns, enforcing length limits, prompts, and context windows.
* **Protocol v2**: micro‑protocol with encoded alphabet, frame, CRC, and validation rules.
* **Integrated codec**: official protocol encoder/decoder (text ⇄ digits) and CRC compute/verify.
* **Controlled few‑shots**: minimal valid examples, generated with the encoder, to guide model behavior.
* **Metrics & logs**: saves transcript (`.log`), structured conversation (`.json`), and per‑turn metrics (`.csv`) in `logs/`.

## Protocol v2 (specification)

**Alphabet**

* Vowels: `1=a, 2=e, 3=i, 4=o, 5=u`
* Consonants (two‑digit tokens): `11=b, 12=c, 13=d, 14=f, 15=g, 21=h, 22=j, 23=k, 24=l, 25=m, 31=n, 32=p, 33=q, 34=r, 35=s, 41=t, 42=v, 43=w, 44=x, 45=y, 51=z`
* Punctuation & space: `52='.', 53=',' , 54='-', 55=' '` (space)

**Frame**

```
OP|PAYLOAD|CRC<EOT>
```

* `OP` and `PAYLOAD` are **encoded** using the alphabet (digits `1..5` + `|` separators only).
* **Allowed before `<EOT>`**: digits `1..5` and `|`.
* **CRC**: sum of all digits `1..5` appearing before the CRC, modulo 9; if the result is `0`, write `9`.
* **No content after `<EOT>`**.
* If the peer violates the spec, respond **exactly** `ERR:PROTO<EOT>`.

## Running

1. Install Ollama and pull two models (e.g., `llama3`, `mistral`):

   ```bash
   ollama pull llama3
   ollama pull mistral
   ```
2. Install Python dependencies:

   ```bash
   pip install requests
   ```
3. Run the duel (defaults: 24 turns, 120 chars max/turn):

   ```bash
   python duel_ollama_protocol_v2.py
   ```
4. Adjust parameters in `DuelConfig` (models, temperature, turns, length limits, stop thresholds).

## Outputs (`logs/`)

* `*_duel.log`: human‑readable transcript with per‑turn indicators.
* `*_duel.json`: structured turn list with fields and metrics for programmatic analysis.
* `*_metrics.csv`: per‑turn metrics for charting and automated checks.

**Key metrics**

* `elapsed_sec`: response time.
* `weirdness`: ratio of non‑standard characters (should remain ≈ 0 when compliant).
* `jaccard_prev`: similarity to the previous turn (helps detect loops).
* `protocol_score`: heuristic score based on digit density + EOT + CRC.
* `has_eot`, `allowed`, `crc_ok`, `compliant`: spec‑level validation booleans.

## Interpreting results

* **High compliance** (`compliant` ≥ 0.8) and **valid CRC** (`crc_ok` ≥ 0.95) indicate correct protocol usage.
* **Moderate similarity** (`jaccard_prev` 0.2–0.7) suggests evolving dialogue rather than pure echo.
* If you observe **illegal characters** or **bad CRC**, expect `ERR:PROTO<EOT>` responses and refine prompts/few‑shots.

## Troubleshooting (common cases)

* **Raw spaces** before `<EOT>` → use `55` (encoded space); raw spaces invalidate the frame.
* **Plain‑text OP** (e.g., `ACKN|...`) → `OP` must be **encoded**.
* **Bad CRC** → recompute with the modulo‑9 rule (if `0`, use `9`).
* **Text after `<EOT>`** → not allowed; strip any trailing content.

## Roadmap

* Orchestrator Auto‑NACK: inject `ERR:PROTO<EOT>` whenever the peer’s response is non‑compliant.
* Sanitizer pass: convert raw spaces → `55`, recompute CRC (opt‑in), log `sanitized=1`.
* Decoder CLI: side‑by‑side human decoding view.
* A/B runs (A‑first vs B‑first) and difference report.
* Additional opcodes (`PING`, `POS`, `DATA`, `DONE`).

## Requirements

* Local Ollama (default API `http://localhost:11434`).
* Python 3.10+ with `requests`.

## License

MIT.
