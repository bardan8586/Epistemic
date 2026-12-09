"""Thin client for a local llama.cpp server (OpenAI-compatible API)."""
import math
import os
import time

import requests

BASE_URL = os.environ.get("EPI_LLM_URL", "http://127.0.0.1:8089")


class LLM:
    def __init__(self, base_url: str = BASE_URL, timeout: int = 120):
        self.url = base_url.rstrip("/") + "/v1/chat/completions"
        self.timeout = timeout
        self.calls = 0
        self.gen_seconds = 0.0

    def chat(self, messages, max_tokens=200, temperature=0.0, seed=None, logprobs=False, top_logprobs=0, stop=None):
        body = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "cache_prompt": True,
        }
        if seed is not None:
            body["seed"] = seed
        if logprobs:
            body["logprobs"] = True
            body["top_logprobs"] = top_logprobs or 10
        if stop:
            body["stop"] = stop
        t0 = time.time()
        r = requests.post(self.url, json=body, timeout=self.timeout)
        r.raise_for_status()
        self.calls += 1
        self.gen_seconds += time.time() - t0
        return r.json()["choices"][0]

    def text(self, messages, **kw) -> str:
        return (self.chat(messages, **kw)["message"]["content"] or "").strip()

    def option_probs(self, messages, options):
        """Probability mass on each single-token option for the first generated token.

        Returns a dict option -> normalised probability (sums to 1 over options).
        """
        ch = self.chat(messages, max_tokens=1, temperature=0.0, logprobs=True, top_logprobs=20)
        tops = ch["logprobs"]["content"][0]["top_logprobs"]
        mass = {o: 0.0 for o in options}
        for t in tops:
            tok = t["token"].strip().strip(")").strip(".").lower()
            for o in options:
                if tok == o.lower():
                    mass[o] += math.exp(t["logprob"])
        total = sum(mass.values())
        if total <= 0:
            return {o: 1.0 / len(options) for o in options}
        return {o: v / total for o, v in mass.items()}
