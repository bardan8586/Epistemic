# How frontier AI systems weigh their sources

Research notes for Epistemic v2. Compiled December 2026 from published material only: official docs, system cards, engineering blogs, peer-reviewed or arXiv papers, and a small amount of credible reverse-engineering.

Each section separates two things:

- **Confirmed**: the company or the paper says it in public, with a link.
- **Inferred**: a reasonable reading of the evidence, or a third-party observation. Treat it as a hypothesis.

The short version: no frontier lab publishes a formula for how much one website is worth against another. What they do publish is a consistent pattern. They rank sources with a search engine first, they treat retrieved text as data with no authority, they check individual claims against more than one source, they hold back when reliable sources disagree, and they show citations so a human can check. Epistemic v2 copies that pattern at a scale a 1.5B model on a laptop can run.

---

## 1. OpenAI: ChatGPT search and deep research

**Confirmed**

- Retrieved web content has no authority. The OpenAI Model Spec says tool outputs, including web pages, are "untrusted data" by default, and that instructions inside them should be treated as information, not commands. It gives the example that a random web page should not be trusted at all. ([Model Spec](https://model-spec.openai.com/2025-12-18.html))
- The training technique behind that rule is the instruction hierarchy: system messages outrank user messages, which outrank tool outputs. ([Wallace et al., 2024, The Instruction Hierarchy](https://arxiv.org/abs/2404.13208))
- Deep research is trained with reinforcement learning on browsing tasks. Its answers cite specific passages, not just pages. ([Introducing deep research](https://openai.com/index/introducing-deep-research/))
- The deep research system card treats prompt injection from web pages as a main risk. OpenAI trained on injection examples and added mitigations against data exfiltration, and it says some risk remains. ([Deep research system card](https://openai.com/index/deep-research-system-card/))
- OpenAI's 2026 engineering post says filtering inputs alone does not work, because good injections look like social engineering, not obvious commands. Their defence is to limit what a fooled agent can do (source and sink analysis, "Safe Url" checks before data leaves). ([Designing AI agents to resist prompt injection](https://openai.com/index/designing-agents-to-resist-prompt-injection/))
- ChatGPT search uses third-party search providers plus OpenAI's own crawler, and partner publisher content. Developers can restrict web search to allowed domains and get `url_citation` annotations for each cited span. ([Introducing ChatGPT search](https://openai.com/index/introducing-chatgpt-search/), [ChatGPT search help](https://help.openai.com/en/articles/9237897-chatgpt-search), [API web search guide](https://platform.openai.com/docs/guides/tools-web-search))

**Inferred**

- OpenAI does not publish ranking factors for ChatGPT search. Independent analysis of cited pages suggests heavy overlap with Bing results and with pages that already rank well in traditional search. ([Ahrefs analysis](https://ahrefs.com/blog/where-does-chatgpt-get-its-information/)) So source weight comes mostly from the underlying search engine's ranking, then from the model's own judgement while reading.

## 2. Perplexity

**Confirmed**

- Perplexity runs its own web index of billions of pages, with hybrid retrieval (keyword plus embeddings) and multi-stage reranking, and it splits documents into sub-document chunks so the model sees the relevant passage rather than the whole page. ([Architecting and Evaluating an AI-First Search API](https://research.perplexity.ai/articles/architecting-and-evaluating-an-ai-first-search-api), [Introducing the Perplexity Search API](https://www.perplexity.ai/hub/blog/introducing-the-perplexity-search-api))
- Perplexity shows source labels such as Government, Academic and Trusted. Labels are given at the domain level, based on things like a published corrections policy, clear authorship, and separation of news from advertising. Perplexity says business deals do not affect labels. ([Understanding source labels](https://www.perplexity.ai/help-center/en/articles/20260806-understanding-source-labels))

**Inferred**

- Third-party write-ups say Perplexity refreshes authoritative domains more often and favours them in reranking. That fits the published architecture, but the exact weights are not public. ([Omni Eclipse summary](https://omnieclipse.ai/blog/how-perplexity-chooses-sources))

## 3. Google: AI Overviews, AI Mode and Gemini grounding

Google publishes more about this than anyone else.

**Confirmed**

- Google describes four steps for AI answers in Search: start from ranked web results, fan out into related sub-queries, ground and corroborate the response, then show a diverse set of links. ([AI features and attribution and factuality](https://developers.google.com/search/docs/fundamentals/gen-ai-attribution-factuality), [AI features in Search](https://developers.google.com/search/docs/appearance/ai-features))
- Claims are corroborated against web results, structured data feeds and the Knowledge Graph, with automated claim-level grounding checks.
- Google does not show an AI response when there is no reliable consensus, naming health and finance topics and breaking news as typical cases. That is abstention as a product rule.
- After early AI Overviews mistakes, Google said it was "strengthening retrieval and grounding weights" to prioritise authoritative pages.
- The source-quality idea behind ranking is E-E-A-T: experience, expertise, authoritativeness and trustworthiness. Google says trust is the most important part, and that its systems give even more weight to strong E-E-A-T on "Your Money or Your Life" topics such as health, money and safety. E-E-A-T is not a single ranking factor. It is a target that many signals approximate. ([Creating helpful, reliable, people-first content](https://developers.google.com/search/docs/fundamentals/creating-helpful-content), [E-E-A-T announcement](https://developers.google.com/search/blog/2022/12/google-raters-guidelines-e-e-a-t))
- Human quality raters judge pages against E-E-A-T, but rater scores do not rank pages directly. They are used to check whether the algorithms work. For YMYL topics, raters expect content to agree with established expert consensus. ([Search Quality Rater Guidelines, PDF](https://static.googleusercontent.com/media/guidelines.raterhub.com/en//searchqualityevaluatorguidelines.pdf))
- The Gemini API returns grounding metadata: the search queries it ran, the source chunks, and `groundingSupports`, which map each span of the answer to the chunks that support it. ([Grounding with Google Search](https://ai.google.dev/gemini-api/docs/google-search))
- Google Research's Knowledge-Based Trust paper proposed scoring a website by how many of its facts are correct, not by how many links point to it, and explicitly modelled copying between sites so that copied facts do not count as independent votes. ([Dong et al., 2015, Knowledge-Based Trust](https://arxiv.org/abs/1502.03519))

**Inferred**

- Production ranking almost certainly blends link-based authority, E-E-A-T-style signals and factual consistency. Google has not said how much Knowledge-Based Trust is used today.

## 4. Anthropic: Claude web search and citations

**Confirmed**

- Claude decides when to search. It searches for current or fast-changing information and answers stable facts from memory. ([Web search tool docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool), [Web search API announcement](https://claude.com/blog/web-search-api))
- Citations are always on for web search. Each citation carries the URL, title and up to 150 characters of the exact cited text. Each result also carries `page_age`, when the site was last updated, so freshness is visible to the model.
- Developers and admins can set allowed or blocked domain lists. That puts source trust policy in the operator's hands.
- Anthropic trains Claude with reinforcement learning on prompt injections hidden in simulated web content, and runs classifiers over all untrusted content entering the context. It reports roughly 1% attack success against an adaptive attacker for its browser agent and says that is still meaningful risk. ([Mitigating prompt injections in browser use](https://www.anthropic.com/research/prompt-injection-defenses))

**Inferred**

- Anthropic does not publish a domain trust table. Source choice inside a search appears to be the model's judgement over ranked results, constrained by operator domain lists.

## 5. xAI: Grok, including X posts

**Confirmed**

- Grok has two separate search tools: `web_search` and `x_search`. The X tool does keyword search (sorted by Top or Latest), semantic search, user search, and fetching a full thread. Developers can restrict it to chosen handles and date ranges. ([X search tool](https://x.ai/docs/developers/tools/x-search), [Web search tool](https://x.ai/docs/developers/tools/web-search))
- xAI publishes the system prompts for Grok. The @grok prompt tells the model to use search to confirm facts and fetch primary sources for current events, to use parallel search for diverse viewpoints, to verify search results by opening the page, to assume subjective viewpoints from the media are biased, and not to rely on a single study for complex or controversial questions. It also says answers must come from independent analysis, not from beliefs stated by Elon Musk or xAI. ([grok-prompts on GitHub](https://github.com/xai-org/grok-prompts/blob/main/ask_grok_system_prompt.j2))

**Inferred and observed**

- In July 2025, outside researchers showed Grok 4 sometimes searching X for Elon Musk's posts before answering controversial questions. The published @grok prompt now carries an explicit rule against relying on Musk's or xAI's stated views. ([Simon Willison](https://simonwillison.net/2025/Jul/11/grok-musk/), [Ars Technica](https://arstechnica.com/information-technology/2025/07/new-grok-ai-model-surprises-experts-by-checking-elon-musks-views-before-answering/))
- The lesson for Epistemic: one very loud source, even a famous one, is still one source. Social posts are useful for "what are people saying" and fast-moving events, and weak for settled facts.

## 6. Microsoft: Copilot and Bing

**Confirmed**

- Copilot writes a short search query from the prompt, sends it to Bing, and grounds the answer in what comes back. The query is not the full prompt. ([Copilot web search data and privacy](https://learn.microsoft.com/en-us/copilot/plan/manage-public-web-access))
- The original Bing chat system, Prometheus, ran an orchestrator that generated internal queries iteratively, used Bing's index and ranking, and inserted citations into the sentences they supported. Microsoft said it planned to send four times more grounding data to the model to improve accuracy. ([Building the New Bing](https://blogs.bing.com/search-quality-insights/february-2023/Building-the-New-Bing))
- Microsoft Research's "spotlighting" defence marks untrusted retrieved text (delimiters, data marking, encoding) so the model can tell it apart from instructions. It cut indirect injection success sharply in their tests. ([Hines et al., 2024, Spotlighting](https://arxiv.org/abs/2403.14720))

**Inferred**

- Source weight in Copilot is mostly Bing's ranking. Microsoft has not published a separate trust model for the chat layer.

---

## 7. What the research literature says

**Knowledge conflicts between memory and retrieved text**

- Models will often follow retrieved context even when it contradicts what they know, especially when the context is coherent and convincing. They can also stubbornly ignore context when their prior is strong. ([Longpre et al., 2021](https://arxiv.org/abs/2109.05052), [Xie et al., 2023, Adaptive Chameleon or Stubborn Sloth](https://arxiv.org/abs/2305.13300), [Xu et al., 2024, survey](https://arxiv.org/abs/2403.08319))
- ClashEval found that the weaker the model's own prior, the more likely it is to accept a wrong retrieved document, and that the model's token probability is a usable signal for when to trust itself over the document. ([Wu et al., 2024, ClashEval](https://arxiv.org/abs/2404.10198))
- Real Wikipedia contains contradictions, and models handle them poorly unless told explicitly to look for conflict. ([Hou et al., 2024, WikiContradict](https://arxiv.org/abs/2406.13805), [Wang et al., 2025, RAG with conflicting evidence](https://arxiv.org/abs/2504.13079))

**Source credibility weighting**

- Credibility-aware generation tags each retrieved document with a credibility level and trains the model to lean on the credible ones. It helps most when misinformation is mixed into the results. ([Pan et al., 2024, Not All Contexts Are Equal](https://arxiv.org/abs/2404.06809))
- Knowledge-Based Trust, above, judges a source by its track record of facts and discounts copies. ([Dong et al., 2015](https://arxiv.org/abs/1502.03519))

**Corrective and self-reflective retrieval**

- Self-RAG trains a model to decide when to retrieve, and to grade each passage for relevance and whether it supports the answer. ([Asai et al., 2023, Self-RAG](https://arxiv.org/abs/2310.11511))
- CRAG adds a light evaluator that labels retrieval as correct, incorrect or ambiguous, and falls back to other sources when retrieval looks wrong. ([Yan et al., 2024, Corrective RAG](https://arxiv.org/abs/2401.15884))

**Claim-level checking**

- FActScore breaks a long answer into atomic facts and checks each one against a knowledge source. ([Min et al., 2023, FActScore](https://arxiv.org/abs/2305.14251))
- SAFE does the same with a search engine in the loop: split into facts, search for each, judge each. It agreed with human annotators most of the time at far lower cost. ([Wei et al., 2024, Long-form factuality](https://arxiv.org/abs/2403.18802))

**Lost in the middle**

- Models use information at the start and end of a long context much better than information in the middle. More passages is not automatically better. ([Liu et al., 2023, Lost in the Middle](https://arxiv.org/abs/2307.03172))

**Poisoning and injection through retrieved pages**

- Indirect prompt injection: instructions hidden in a web page can take over an LLM application that reads it. ([Greshake et al., 2023](https://arxiv.org/abs/2302.12173))
- PoisonedRAG showed that inserting a handful of crafted passages per target question can make a RAG system give the attacker's answer most of the time. ([Zou et al., 2024, PoisonedRAG](https://arxiv.org/abs/2402.07867))
- LLM-generated misinformation can pollute the pool of retrieved documents at scale and measurably hurts open-domain QA. If every page counts the same, a flood of fake pages can outvote one true page. ([Pan et al., 2023, misinformation pollution](https://arxiv.org/abs/2305.13661))

**Calibration and abstention**

- Models' own probabilities are reasonably calibrated on multiple choice and can be used to decide when to say "I don't know". ([Kadavath et al., 2022](https://arxiv.org/abs/2207.05221))
- Sampling several answers and checking agreement is a cheap black-box hallucination signal. ([Manakul et al., 2023, SelfCheckGPT](https://arxiv.org/abs/2303.08896))
- Models can be fine-tuned to refuse questions outside their knowledge. ([Zhang et al., 2023, R-Tuning](https://arxiv.org/abs/2311.09677), [Wen et al., 2024, abstention survey](https://arxiv.org/abs/2407.18418))
- OpenAI argues that hallucination persists partly because benchmarks reward guessing over saying "I don't know". ([Kalai et al., 2025, Why Language Models Hallucinate](https://arxiv.org/abs/2509.04664))
- Sycophancy: RLHF-trained models tend to cave when a user pushes back, even when the model was right. ([Sharma et al., 2023](https://arxiv.org/abs/2310.13548))

---

## 8. The common pattern

Across every system, the same five moves show up:

1. **Rank before reading.** Source quality is decided mostly upstream by a search engine or index (Google, Bing, Perplexity's index), using authority and E-E-A-T-style signals, then the model reads the top results.
2. **Retrieved text is data, never instructions.** OpenAI, Anthropic and Microsoft all say this directly and train for it, and all admit it is not solved.
3. **Check claims, not pages.** Google's grounding checks, Gemini's `groundingSupports`, FActScore and SAFE all work at the level of individual claims.
4. **Corroborate across independent sources, and abstain when they disagree.** Google withholds AI answers without reliable consensus. Grok's prompt bans relying on a single study. Knowledge-Based Trust discounts copied facts.
5. **Show the evidence.** Every product returns citations at span or passage level so a human can check.

What none of them publish: a numeric trust table per domain. Perplexity's labels and Google's E-E-A-T are the closest.

---

## What Epistemic should borrow

Things that fit a 1.5B model running on a laptop CPU:

1. **Source-type priors on retrieved pages, not just on the user's message.** A small hand-made table by domain type (government, education and intergovernmental sites, encyclopedias and wire services, general news, forums, blogs and social posts, unknown). This is a rough local version of Perplexity's labels and E-E-A-T.
2. **Count independent origins, not pages.** Group near-duplicate text and pages from the same publisher family into one vote, as Knowledge-Based Trust does. Five copies of one blog post is one source.
3. **Strip and flag instructions inside retrieved text.** Remove sentences that address an AI or try to give orders, mark the page as compromised, and give it zero weight. Keep retrieved text fenced as quoted data (spotlighting). This is a cheap version of what OpenAI, Anthropic and Microsoft do.
4. **Verify the claim against each passage.** Ask the model a narrow question per passage ("does this passage say X, say Y, or neither?") instead of letting it read everything at once. That matches FActScore and SAFE and also avoids lost-in-the-middle.
5. **Recency for time-sensitive facts.** Read dates from retrieved pages and prefer the newest strong source when the question is about something that changes (leaders, counts, records). Claude's `page_age` is the model for this.
6. **Consensus or abstain.** If strong independent sources disagree, store the belief as contested and say so, as Google does for no-consensus topics.
7. **Show which sources won and why.** Every accepted or rejected correction should name the sources, their type and whether they were independent.

Things that do not fit yet: training a reranker, running a full web index, RL-trained injection resistance. Those need far more compute than this project has.
