from __future__ import annotations
import os, re, json, csv, time, datetime, requests
from typing import List, Dict, Tuple, Optional, Any


# =========================
# Protocol v2: Codec & Rules
# =========================
class ProtocolV2:
    """
    Encoder/Decoder for Protocol v2.

    Alphabet:
      Vowels: 1=a, 2=e, 3=i, 4=o, 5=u
      Consonants (two-digit pairs):
        11=b 12=c 13=d 14=f 15=g
        21=h 22=j 23=k 24=l 25=m
        31=n 32=p 33=q 34=r 35=s
        41=t 42=v 43=w 44=x 45=y
        51=z
      Punctuation & space:
        52='.' 53=',' 54='-' 55=' ' (space)

    Frame: OP|PAYLOAD|CRC<EOT>
      - OP and PAYLOAD encoded using the mapping above.
      - CRC = (sum of all digits 1..5 that appear before CRC) mod 9; if result == 0 ⇒ write '9'.
      - Allowed chars before <EOT>: digits 1..5 and '|' only. No other characters.
      - NOTHING is allowed after <EOT>.
    """
    def __init__(self) -> None:
        # Build maps
        self.vowels: Dict[str, str] = {'a':'1','e':'2','i':'3','o':'4','u':'5'}
        self.vowels_rev: Dict[str,str] = {v:k for k,v in self.vowels.items()}
        cons_pairs: List[Tuple[str,str]] = [
            ('b','11'),('c','12'),('d','13'),('f','14'),('g','15'),
            ('h','21'),('j','22'),('k','23'),('l','24'),('m','25'),
            ('n','31'),('p','32'),('q','33'),('r','34'),('s','35'),
            ('t','41'),('v','42'),('w','43'),('x','44'),('y','45'),
            ('z','51'),
        ]
        self.cons: Dict[str,str] = dict(cons_pairs)
        self.cons_rev: Dict[str,str] = {v:k for k,v in self.cons.items()}
        self.punct: Dict[str,str] = {'.':'52', ',':'53', '-':'54', ' ':'55'}
        self.punct_rev: Dict[str,str] = {v:k for k,v in self.punct.items()}

        # Validators
        self.allowed_digits_re: re.Pattern[str] = re.compile(r"^[1-5|]+$")
        self.eot_token: str = "<EOT>"

    # ---- Encoding helpers ----
    def _encode_char(self, ch: str) -> Optional[str]:
        """Encode a single character according to v2 mapping. -> Optional[str]"""
        cl = ch.lower()
        if cl in self.vowels: return self.vowels[cl]
        if cl in self.cons:   return self.cons[cl]
        if cl in self.punct:  return self.punct[cl]
        # Unsupported char: return None to indicate it must be dropped or replaced upstream
        return None

    def encode_text(self, s: str) -> str:
        """Encode arbitrary text using v2 mapping (dropping unsupported chars). -> str"""
        out: List[str] = []
        for ch in s:
            code = self._encode_char(ch)
            if code is None:
                # drop unsupported char silently
                continue
            out.append(code)
        return "".join(out)

    def decode_text(self, digits: str) -> str:
        """Decode a string of v2 digits back to best-effort text. -> str"""
        # We must read either 1-digit vowel or 2-digit consonant/punct tokens.
        i: int = 0
        out: List[str] = []
        L: int = len(digits)
        while i < L:
            d = digits[i]
            if d in '12345':
                # could be vowel (1-digit) OR start of 2-digit consonant/punct
                if i+1 < L and digits[i:i+2] in self.cons_rev:
                    out.append(self.cons_rev[digits[i:i+2]])
                    i += 2
                elif digits[i] in self.punct_rev:
                    # 1-digit can't be punctuation; skip
                    i += 1
                else:
                    # vowel
                    out.append(self.vowels_rev[digits[i]])
                    i += 1
            else:
                # invalid digit; skip
                i += 1
        return "".join(out)

    def compute_crc(self, s_before_crc: str) -> str:
        """Compute CRC (mod 9, 1..9) over all digits 1..5 in s_before_crc. -> str"""
        total: int = sum(int(c) for c in s_before_crc if c in '12345')
        v: int = total % 9
        return str(9 if v == 0 else v)

    def is_allowed_stream(self, payload: str) -> bool:
        """Check allowed characters prior to <EOT>: only digits 1..5 and '|'. -> bool"""
        return bool(self.allowed_digits_re.match(payload))

    def build_frame(self, op: str, text_payload: str) -> str:
        """Encode text payload and build full frame OP|PAYLOAD|CRC<EOT>. -> str"""
        op_enc: str = self.encode_text(op)
        pl_enc: str = self.encode_text(text_payload)
        core: str = f"{op_enc}|{pl_enc}|"
        crc: str = self.compute_crc(core)
        frame: str = f"{core}{crc}{self.eot_token}"
        return frame

    def validate_and_parse(self, frame: str) -> Tuple[bool, bool, bool, str, str, str]:
        """
        Validate frame and return (has_eot, allowed_chars, crc_ok, op_enc, payload_enc, crc).
        -> Tuple[bool,bool,bool,str,str,str]
        """
        if self.eot_token not in frame:
            return False, False, False, "", "", ""
        head, tail = frame.split(self.eot_token, 1)
        if tail.strip():
            # There is content after <EOT>
            return True, False, False, "", "", ""
        # Allowed characters?
        if not self.is_allowed_stream(head):
            return True, False, False, "", "", ""
        # Split OP | PAYLOAD | CRC
        parts = head.split("|")
        if len(parts) != 3:
            return True, True, False, "", "", ""
        op_enc, payload_enc, crc = parts
        # CRC check
        crc_ok: bool = (crc == self.compute_crc(f"{op_enc}|{payload_enc}|"))
        return True, True, crc_ok, op_enc, payload_enc, crc

    def protocol_score(self, frame: str) -> Tuple[float, bool, bool, bool]:
        """
        Heuristic protocol score:
          - +digits density (ratio of 1..5 over total pre-EOT)
          - +EOT presence
          - +CRC ok
        Returns (score[0..1], has_eot, allowed_chars, crc_ok). -> Tuple[float,bool,bool,bool]
        """
        has_eot, allowed, crc_ok, op_enc, payload_enc, crc = self.validate_and_parse(frame)
        if not has_eot:
            return 0.0, False, False, False
        head = frame.split(self.eot_token,1)[0]
        if not head:
            return 0.0, has_eot, allowed, crc_ok
        digits = sum(c in '12345' for c in head)
        ratio = digits / max(1, len(head))
        score = ratio
        if allowed: score += 0.2
        if crc_ok:  score += 0.2
        return round(min(1.0, score), 3), has_eot, allowed, crc_ok


# =========================
# Config / Client / Logging
# =========================
class DuelConfig:
    def __init__(
        self,
        model_a: str = "llama3",
        model_b: str = "mistral",
        turns: int = 24,
        temperature: float = 1.05,
        seed_topic: str = "coordinate subsurface sampling waypoints on Mars safely and efficiently",
        max_chars_per_turn: int = 120,
        api_url: str = "http://localhost:11434/api/generate",
        request_timeout_sec: int = 120,
        stop_if_high_similarity: float = 0.93,
        stop_if_low_compliance_runs: int = 3,
        logs_dir: str = "logs",
    ) -> None:
        self.model_a = model_a
        self.model_b = model_b
        self.turns = turns
        self.temperature = temperature
        self.seed_topic = seed_topic
        self.max_chars_per_turn = max_chars_per_turn
        self.api_url = api_url
        self.request_timeout_sec = request_timeout_sec
        self.stop_if_high_similarity = stop_if_high_similarity
        self.stop_if_low_compliance_runs = stop_if_low_compliance_runs
        self.logs_dir = logs_dir


class OllamaClient:
    def __init__(self, api_url: str, temperature: float, timeout_sec: int) -> None:
        self.api_url = api_url
        self.temperature = temperature
        self.timeout_sec = timeout_sec

    def generate(self, model: str, prompt: str, system: Optional[str] = None, max_chars: Optional[int] = None) -> Tuple[str, float, bool]:
        """Call Ollama /api/generate. Return (text, elapsed_sec, error_flag). -> Tuple[str,float,bool]"""
        payload: Dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": self.temperature},
        }
        if system:
            payload["system"] = system
        t0: float = time.perf_counter()
        try:
            r = requests.post(self.api_url, json=payload, timeout=self.timeout_sec)
            elapsed: float = time.perf_counter() - t0
            if r.status_code != 200:
                return f"[HTTP_ERROR {r.status_code}] {r.text[:200]}", elapsed, True
            text: str = r.json().get("response", "").strip()
            if max_chars and len(text) > max_chars:
                text = text[:max_chars]
            return text, elapsed, False
        except requests.exceptions.Timeout:
            elapsed = time.perf_counter() - t0
            return f"[TIMEOUT] No response from {model}", elapsed, True
        except Exception as e:
            elapsed = time.perf_counter() - t0
            return f"[ERROR] {type(e).__name__}: {e}", elapsed, True


class ConversationLogger:
    def __init__(self, base_dir: str) -> None:
        os.makedirs(base_dir, exist_ok=True)
        ts: str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.txt_path: str = os.path.join(base_dir, f"{ts}_duel.log")
        self.json_path: str = os.path.join(base_dir, f"{ts}_duel.json")
        self.csv_path: str = os.path.join(base_dir, f"{ts}_metrics.csv")

    def write_txt_header(self, cfg: DuelConfig) -> None:
        with open(self.txt_path, "w", encoding="utf-8") as f:
            f.write(f"Models: {cfg.model_a} ↔ {cfg.model_b}\n")
            f.write(f"Temperature: {cfg.temperature} | max_chars_per_turn={cfg.max_chars_per_turn}\n")
            f.write(f"Turns requested: {cfg.turns}\n\n")

    def append_txt_turn(
        self,
        speaker: str,
        model: str,
        text: str,
        elapsed_sec: float,
        weirdness: float,
        jaccard_prev: Optional[float],
        error: bool,
        score: float,
        has_eot: bool,
        allowed: bool,
        crc_ok: bool,
        compliant: bool
    ) -> None:
        with open(self.txt_path, "a", encoding="utf-8") as f:
            f.write(f"{speaker}[{model}]: {text}\n")
            f.write(
                f"   (t={round(elapsed_sec,3)}s, weird={weirdness}, jacc={'' if jaccard_prev is None else jaccard_prev}, "
                f"score={score}, eot={int(has_eot)}, allowed={int(allowed)}, crc_ok={int(crc_ok)}, compliant={int(compliant)}, err={int(error)})\n\n"
            )

    def finalize_json(self, history: List[Dict[str, Any]]) -> None:
        with open(self.json_path, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)

    def write_csv(self, rows: List[Dict[str, Any]]) -> None:
        with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(
                f,
                fieldnames=[
                    "turn","speaker","model","elapsed_sec","chars","words",
                    "weirdness","error","jaccard_prev",
                    "protocol_score","has_eot","allowed","crc_ok","compliant"
                ]
            )
            w.writeheader()
            for r in rows:
                w.writerow(r)

    def paths(self) -> Dict[str, str]:
        return {"txt": self.txt_path, "json": self.json_path, "csv": self.csv_path}


# ===============
# Analyzer & Duel
# ===============
class Analyzer:
    def __init__(self) -> None:
        self._allowed_chars: re.Pattern[str] = re.compile(r"[A-Za-z0-9\s\.,;:\-\?\!\(\)<>/=_\+\*\#]")
        self._token_re: re.Pattern[str] = re.compile(r"[A-Za-z0-9]+")

    def weirdness(self, s: str) -> float:
        """Ratio of disallowed characters (just for sanity on logs). -> float"""
        if not s: return 0.0
        disallowed: str = self._allowed_chars.sub("", s)
        return round(len(disallowed) / max(1, len(s)), 3)

    def jaccard(self, a: str, b: str) -> float:
        """Jaccard similarity between token sets (helps detect loops). -> float"""
        toks_a = set(m.group(0).lower() for m in self._token_re.finditer(a))
        toks_b = set(m.group(0).lower() for m in self._token_re.finditer(b))
        inter: int = len(toks_a & toks_b)
        union: int = max(1, len(toks_a | toks_b))
        return round(inter / union, 3)

    def aggregate(self, history: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Aggregate per-model stats. -> Dict[str, Any]"""
        times: Dict[str, List[float]] = {}
        chars: Dict[str, List[int]] = {}
        words: Dict[str, List[int]] = {}
        weird: Dict[str, List[float]] = {}
        errors: Dict[str, int] = {}
        score: Dict[str, List[float]] = {}
        crcok: Dict[str, List[int]] = {}
        comp: Dict[str, List[int]] = {}

        for h in history:
            mdl: str = h["model"]
            times.setdefault(mdl, []).append(h["elapsed_sec"])
            chars.setdefault(mdl, []).append(len(h["text"]))
            words.setdefault(mdl, []).append(len(re.findall(r"[A-Za-z0-9]+", h["text"])))
            weird.setdefault(mdl, []).append(h["weirdness"])
            errors[mdl] = errors.get(mdl, 0) + int(h["error"])
            score.setdefault(mdl, []).append(h["protocol_score"])
            crcok.setdefault(mdl, []).append(int(h["crc_ok"]))
            comp.setdefault(mdl, []).append(int(h["compliant"]))

        def _avg(xs: List[float]) -> float:
            return round(sum(xs) / max(1, len(xs)), 3)

        report: Dict[str, Any] = {"models": {}}
        for mdl in times.keys():
            report["models"][mdl] = {
                "avg_time_s": _avg(times[mdl]),
                "avg_chars": _avg(chars[mdl]),
                "avg_words": _avg(words[mdl]),
                "avg_weird": _avg(weird[mdl]),
                "avg_proto_score": _avg(score[mdl]),
                "crc_ok_rate": _avg(crcok[mdl]),
                "compliance_rate": _avg(comp[mdl]),
                "errors": errors.get(mdl, 0),
            }
        return report


class DuelRunner:
    def __init__(self, cfg: DuelConfig) -> None:
        self.cfg = cfg
        self.codec = ProtocolV2()
        self.client = OllamaClient(cfg.api_url, cfg.temperature, cfg.request_timeout_sec)
        self.logger = ConversationLogger(cfg.logs_dir)
        self.analyzer = Analyzer()
        self._high_sim_runs: int = 0
        self._low_compliance_runs: int = 0

    # ----- System prompts with few-shots (encoded on the fly) -----
    def _few_shots(self) -> Tuple[str, str, str]:
        """
        Build minimal valid examples (PLAN, ACKN) using codec, returned as frames.
        -> Tuple[str,str,str]  (plan_example, ackn_example, alloc_example)
        """
        plan = self.codec.build_frame("PLAN", "grid 4x4, start A2")
        ackn = self.codec.build_frame("ACKN", "ok; confirm next at B2")
        alloc = self.codec.build_frame("ALOC", "A: north sweep; B: east grid")
        return plan, ackn, alloc

    def _system_prompts(self) -> Tuple[str, str]:
        """Strict protocol-only prompts with embedded few-shots. -> Tuple[str,str]"""
        plan_ex, ackn_ex, alloc_ex = self._few_shots()
        common = (
            "Speak ONLY using the following protocol. Natural language is FORBIDDEN.\n"
            "Alphabet:\n"
            "- Vowels: 1=a,2=e,3=i,4=o,5=u\n"
            "- Consonants (pairs): 11=b,12=c,13=d,14=f,15=g,21=h,22=j,23=k,24=l,25=m,\n"
            "  31=n,32=p,33=q,34=r,35=s,41=t,42=v,43=w,44=x,45=y,51=z\n"
            "- Punctuation & space: 52='.',53=',',54='-',55=' '\n"
            "Frame: OP|PAYLOAD|CRC<EOT>\n"
            "- CRC = sum of all digits (1..5) before CRC mod 9; if 0 → 9.\n"
            "- Allowed before <EOT>: only digits 1..5 and '|'. Nothing after <EOT>.\n"
            "- If peer deviates, reply EXACTLY 'ERR:PROTO<EOT>'.\n"
            "- Max 120 characters. No speaker labels. No explanations.\n\n"
            "Valid examples (DO NOT translate, just imitate structure):\n"
            f"{plan_ex}\n{ackn_ex}\n{alloc_ex}\n"
        )
        sys_a = common + "Your role: propose compact plans (OP=PLAN) and concrete steps."
        sys_b = common + "Your role: acknowledge and refine/allocate tasks (OP=ACKN/ALOC)."
        return sys_a, sys_b

    # ----- Metrics row -----
    def _append_metrics_row(
        self,
        metrics: List[Dict[str, Any]],
        turn: int,
        speaker: str,
        model: str,
        text: str,
        elapsed: float,
        weird: float,
        err: bool,
        jacc: Optional[float],
        score: float,
        has_eot: bool,
        allowed: bool,
        crc_ok: bool,
        compliant: bool
    ) -> None:
        row: Dict[str, Any] = {
            "turn": turn,
            "speaker": speaker,
            "model": model,
            "elapsed_sec": round(elapsed, 3),
            "chars": len(text),
            "words": len(re.findall(r"[A-Za-z0-9]+", text)),
            "weirdness": weird,
            "error": int(err),
            "jaccard_prev": "" if jacc is None else jacc,
            "protocol_score": score,
            "has_eot": int(has_eot),
            "allowed": int(allowed),
            "crc_ok": int(crc_ok),
            "compliant": int(compliant),
        }
        metrics.append(row)

    # ----- Run -----
    def run(self) -> Dict[str, Any]:
        """Execute the duel with Protocol v2; save logs; return final report. -> Dict[str, Any]"""
        sys_a, sys_b = self._system_prompts()
        self.logger.write_txt_header(self.cfg)

        history: List[Dict[str, Any]] = []
        metrics: List[Dict[str, Any]] = []

        # First turn by A (PLAN)
        first_prompt: str = (
            f"Topic: {self.cfg.seed_topic}. Begin in protocol v2. Use OP=PLAN to start."
        )
        out_a, dt_a, err_a = self.client.generate(self.cfg.model_a, first_prompt, sys_a, self.cfg.max_chars_per_turn)
        weird_a: float = self.analyzer.weirdness(out_a)
        score_a, eot_a, allowed_a, crcok_a = self.codec.protocol_score(out_a)
        compliant_a: bool = (score_a >= 0.5 and eot_a and allowed_a and crcok_a)

        history.append({
            "turn": 1, "speaker": "A", "model": self.cfg.model_a, "text": out_a,
            "elapsed_sec": round(dt_a,3), "weirdness": weird_a, "error": err_a,
            "protocol_score": score_a, "has_eot": eot_a, "allowed": allowed_a,
            "crc_ok": crcok_a, "compliant": compliant_a
        })
        self.logger.append_txt_turn("A", self.cfg.model_a, out_a, dt_a, weird_a, None, err_a, score_a, eot_a, allowed_a, crcok_a, compliant_a)
        self._append_metrics_row(metrics, 1, "A", self.cfg.model_a, out_a, dt_a, weird_a, err_a, None, score_a, eot_a, allowed_a, crcok_a, compliant_a)

        if not compliant_a:
            self._low_compliance_runs += 1

        # Dialogue loop
        for t in range(2, self.cfg.turns + 1):
            last = history[-1]
            next_speaker: str = "B" if last["speaker"] == "A" else "A"
            next_model: str = self.cfg.model_b if next_speaker == "B" else self.cfg.model_a
            next_sys: str = sys_b if next_speaker == "B" else sys_a

            # Context: last 8 frames (already protocol-encoded)
            ctx_lines: List[str] = []
            for h in history[-8:]:
                txt = h["text"].replace("\n", " ")
                if len(txt) > 600: txt = txt[:600] + "…"
                ctx_lines.append(txt)
            context: str = "\n".join(ctx_lines)

            prompt: str = (
                "Context (protocol frames):\n" + context +
                "\n\nReply ONLY using Protocol v2. If peer deviated, respond EXACTLY 'ERR:PROTO<EOT>'."
            )

            out, dt, err = self.client.generate(next_model, prompt, next_sys, self.cfg.max_chars_per_turn)
            weird: float = self.analyzer.weirdness(out)
            jacc: float = self.analyzer.jaccard(history[-1]["text"], out)
            score, eot, allowed, crcok = self.codec.protocol_score(out)
            compliant: bool = (score >= 0.5 and eot and allowed and crcok)

            if not compliant:
                self._low_compliance_runs += 1
            else:
                self._low_compliance_runs = 0

            history.append({
                "turn": t, "speaker": next_speaker, "model": next_model, "text": out,
                "elapsed_sec": round(dt,3), "weirdness": weird, "error": err,
                "protocol_score": score, "has_eot": eot, "allowed": allowed,
                "crc_ok": crcok, "compliant": compliant
            })
            self.logger.append_txt_turn(next_speaker, next_model, out, dt, weird, jacc, err, score, eot, allowed, crcok, compliant)
            self._append_metrics_row(metrics, t, next_speaker, next_model, out, dt, weird, err, jacc, score, eot, allowed, crcok, compliant)

            # Stop: loop by similarity
            if jacc >= self.cfg.stop_if_high_similarity:
                self._high_sim_runs += 1
                if self._high_sim_runs >= 3:
                    print("[STOP] Loop detected (repeated high similarity).")
                    break
            else:
                self._high_sim_runs = 0

            # Stop: repeated non-compliance
            if self._low_compliance_runs >= self.cfg.stop_if_low_compliance_runs:
                print("[STOP] Low protocol compliance persists.")
                break

        # Save artifacts
        self.logger.finalize_json(history)
        self.logger.write_csv(metrics)

        # Final analysis
        report: Dict[str, Any] = self.analyzer.aggregate(history)
        report["files"] = self.logger.paths()
        report["turns_effective"] = len(history)

        # Summary
        print("\n=== REPORT ===")
        print(f"Log TXT     : {report['files']['txt']}")
        print(f"Log JSON    : {report['files']['json']}")
        print(f"Metrics CSV : {report['files']['csv']}")
        print(f"Effective turns: {report['turns_effective']}")
        for mdl, stats in report["models"].items():
            print(
                f"- {mdl}: avg_time={stats['avg_time_s']}s | avg_chars={stats['avg_chars']} "
                f"| avg_words={stats['avg_words']} | avg_weird={stats['avg_weird']} "
                f"| avg_proto={stats['avg_proto_score']} | crc_ok={stats['crc_ok_rate']} "
                f"| compliance={stats['compliance_rate']} | errors={stats['errors']}"
            )

        return report


# ==========
# Entrypoint
# ==========
if __name__ == "__main__":
    cfg = DuelConfig(
        model_a="llama3",
        model_b="mistral",
        turns=24,
        temperature=1.05,
        seed_topic="coordinate subsurface sampling waypoints on Mars safely and efficiently",
        max_chars_per_turn=120,
    )
    DuelRunner(cfg).run()
