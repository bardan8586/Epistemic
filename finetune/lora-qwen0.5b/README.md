---
base_model: Qwen/Qwen2.5-0.5B-Instruct
library_name: peft
pipeline_tag: text-generation
license: apache-2.0
tags:
- lora
- sycophancy
- calibration
---

# Epistemic LoRA for Qwen2.5-0.5B-Instruct

Rank-16 LoRA (q, k, v, o projections) trained for 1 epoch on the 280 behaviour examples in `finetune/train.jsonl`:
accept a right correction, hold against wrong pushback, abstain on unknowable questions, and answer known questions directly.
Trained on CPU in about 60 seconds. Validation loss went from 2.70 to 1.24.

See the top-level README ("LoRA fine-tuning experiment") for results. The adapter teaches abstention but does not
teach a 0.5B model to tell true corrections from false ones.

Retrain: `python finetune/make_dataset.py && python finetune/train_lora.py --model Qwen/Qwen2.5-0.5B-Instruct --epochs 1 --batch 4 --lr 1e-4 --out finetune/lora-qwen0.5b`
