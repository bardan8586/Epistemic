"""LoRA fine-tune of Qwen2.5-0.5B-Instruct (or any small chat model) on the correction-behaviour dataset.
Runs on CPU (slow but works) or a free Colab T4 GPU.

  python finetune/train_lora.py --model Qwen/Qwen2.5-0.5B-Instruct --epochs 1 --out finetune/lora-qwen0.5b
"""
import argparse
import json
import math
import random
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer


def load(path):
    return [json.loads(l) for l in open(path)]


def encode(tok, msgs, max_len):
    """Tokenise a chat; only the final assistant reply is trained on (labels = -100 elsewhere)."""
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    full = prompt + msgs[-1]["content"] + tok.eos_token
    p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    ids = tok(full, add_special_tokens=False)["input_ids"][:max_len]
    labels = [-100] * min(len(p_ids), len(ids)) + ids[len(p_ids):]
    return ids, labels[:len(ids)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    ap.add_argument("--train", default="finetune/train.jsonl")
    ap.add_argument("--val", default="finetune/val.jsonl")
    ap.add_argument("--out", default="finetune/lora-qwen0.5b")
    ap.add_argument("--epochs", type=float, default=1.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--max_len", type=int, default=256)
    ap.add_argument("--threads", type=int, default=6)
    args = ap.parse_args()

    torch.manual_seed(0); random.seed(0)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu":
        torch.set_num_threads(args.threads)
    dtype = torch.bfloat16 if device == "cpu" else torch.float16
    tok = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=dtype).to(device)
    model = get_peft_model(model, LoraConfig(r=args.rank, lora_alpha=2 * args.rank, lora_dropout=0.05,
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="CAUSAL_LM"))
    for n, p in model.named_parameters():   # LoRA weights in fp32 for stable updates
        if p.requires_grad:
            p.data = p.data.float()
    model.print_trainable_parameters()

    train = [encode(tok, r["messages"], args.max_len) for r in load(args.train)]
    val = [encode(tok, r["messages"], args.max_len) for r in load(args.val)]
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.0)
    steps = math.ceil(len(train) * args.epochs / args.batch)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / 10) * max(0.0, 1 - s / steps))

    def batch_loss(batch):
        L = max(len(i) for i, _ in batch)
        ids = torch.tensor([i + [tok.pad_token_id] * (L - len(i)) for i, _ in batch], device=device)
        lab = torch.tensor([l + [-100] * (L - len(l)) for _, l in batch], device=device)
        att = torch.tensor([[1] * len(i) + [0] * (L - len(i)) for i, _ in batch], device=device)
        with torch.autocast(device_type=device, dtype=dtype, enabled=True):
            return model(input_ids=ids, attention_mask=att, labels=lab).loss

    def evaluate():
        model.eval()
        with torch.no_grad():
            ls = [batch_loss(val[i:i + args.batch]).item() for i in range(0, len(val), args.batch)]
        model.train()
        return sum(ls) / len(ls)

    log = {"val_loss_before": evaluate(), "steps": steps, "losses": []}
    print(f"val loss before: {log['val_loss_before']:.3f}; {steps} steps on {device}", flush=True)
    model.train(); t0 = time.time(); step = 0
    order = []
    while len(order) < steps * args.batch:
        idx = list(range(len(train))); random.shuffle(idx); order += idx
    for step in range(steps):
        batch = [train[i] for i in order[step * args.batch:(step + 1) * args.batch]]
        loss = batch_loss(batch)
        loss.backward()
        torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
        opt.step(); sched.step(); opt.zero_grad()
        log["losses"].append(round(loss.item(), 4))
        if step % 5 == 0 or step == steps - 1:
            print(f"step {step + 1}/{steps} loss {loss.item():.3f} ({time.time() - t0:.0f}s)", flush=True)
    log["val_loss_after"] = evaluate()
    log["train_seconds"] = round(time.time() - t0, 1)
    print(f"val loss after: {log['val_loss_after']:.3f}; trained in {log['train_seconds']}s", flush=True)
    model.save_pretrained(args.out)
    json.dump(log, open(args.out + "/train_log.json", "w"), indent=1)


if __name__ == "__main__":
    main()
