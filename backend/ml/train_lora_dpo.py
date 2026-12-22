"""Offline student distillation (NOT run in the pilot build: needs a GPU and real week-1 data).

  pip install "trl>=0.12" peft transformers datasets accelerate
  python -m ml.train_lora_dpo --base Qwen/Qwen2.5-1.5B-Instruct --pairs ml/data/dpo_pairs.jsonl --out ml/artifacts/student-lora

The resulting adapter is only ever loaded into ModelRouter's `student_routed` mode after it
passes ml/gate.py-style checks (100% safety suite, >= baseline on the frozen 300-chat set and
on past ops-override regressions). Live eval traffic stays on `laya_gated`.
"""
from __future__ import annotations

import argparse


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--pairs", default="ml/data/dpo_pairs.jsonl")
    ap.add_argument("--out", default="ml/artifacts/student-lora")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--beta", type=float, default=0.1)
    a = ap.parse_args()

    from datasets import load_dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import DPOConfig, DPOTrainer

    tok = AutoTokenizer.from_pretrained(a.base)
    model = AutoModelForCausalLM.from_pretrained(a.base, torch_dtype="auto")
    ds = load_dataset("json", data_files=a.pairs, split="train")
    peft_cfg = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM")
    cfg = DPOConfig(output_dir=a.out, num_train_epochs=a.epochs, beta=a.beta, per_device_train_batch_size=4, gradient_accumulation_steps=4,
                    learning_rate=5e-6, logging_steps=10, save_strategy="epoch", bf16=True)
    DPOTrainer(model=model, args=cfg, train_dataset=ds, processing_class=tok, peft_config=peft_cfg).train()
    print("saved adapter to", a.out, "- run the promotion gate before routing any traffic to it")


if __name__ == "__main__":
    main()
