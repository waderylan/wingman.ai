# Information leakage through repeated and adaptive queries

Scope: inference attacks on query interfaces, privacy studies of LLM agents in negotiation and assistant settings, defenses with documented properties, and leakage metrics. Verification level is marked per item.

## Inference attacks on query interfaces

- Differencing: two "large" queries that differ by one person (for example, "count with trait" and "count with trait, excluding Mr. X") reveal X's value. Minimum query-set size does not stop it. Verified in Dwork and Roth, Ch. 1.
- Reconstruction (Dinur and Nissim, PODS 2003): from noisy subset-sum answers, a polynomial-time algorithm recovers the data unless the per-answer perturbation is on the order of sqrt(n). Smaller perturbation "always results in a strong violation of privacy". Verified from the paper's abstract and introduction.
- Dwork and Roth Theorem 8.1: a mechanism with distortion bounded by E lets an adversary reconstruct the database to within 4E positions. Noise bounded by n/401 permits reconstruction of 99% of entries. Verified.
- Dwork and Roth name this the Fundamental Law of Information Recovery: overly accurate answers to too many questions destroy privacy. Verified.
- Trackers (Denning, Denning and Schwartz, ACM TODS 1979): a general tracker lets a questioner answer arbitrary queries without prior knowledge of individuals, and almost all databases have trackers. Query-size restriction blocks trivial attacks but not trackers. Verified from search summaries of the paper, not from its full text (the PDF is scanned images).
- Denning and Schlörer (1980) define a general tracker as a formula T with 2k <= COUNT(T) <= N - 2k, where k is the size threshold. Verified from a search summary only.
- Threshold (accept/reject) oracle: a yes/no answer to "is value <= x" over an integer range of size R is resolved to one unit in ceil(log2 R) adaptive queries. This is arithmetic derived here. No primary source on a budget-cap oracle specifically was found. Unverified as a published result.
- Membership inference (Shokri, Stronati, Song and Shmatikov, IEEE S&P 2017): with black-box query access and a record, an attacker trains an inference model on the target's outputs to detect whether the record was in the training set. Verified from the arXiv abstract. The page does not confirm whether confidence vectors are required.
- Refusal as a signal: "refusing to answer a query is itself disclosive". Verified in Dwork and Roth, Ch. 1, as one of two problems with query auditing.
- Kenthapadi, Mishra and Nissim (PODS 2005; JCSS 2013, "Denials leak information: simulatable auditing"): an online auditor's denial can leak information. Verified from search summaries only; the paper text was not retrieved.
- LLM context leakage (Fairoze et al., NeurIPS 2026): secrets in a model's context window (calendar entries, credentials, health and financial data) leak through benign outputs even when the model refuses direct extraction. On eight proprietary models, 2-digit in-context secrets are reconstructed with near-perfect accuracy and 4-digit secrets reach 82% exact match. More capable models leak more. A black-box adaptive attack uses the model as a covert carrier. Verified from the arXiv abstract page.

## Privacy research on LLM agents

### Contextual integrity framing

- Nissenbaum (Washington Law Review 79, 2004): privacy is appropriate information flow under contextual norms. Parameters are subject, sender, recipient, attribute, and transmission principle. Verified from search summaries; full text not retrieved.
- ConfAIde (Mireshghallah et al., ICLR 2024) builds four tiers on that framing. Tier 1 uses one information type. Tier 2 adds actor and use. Tiers 3 and 4 add theory of mind; Tier 4 is meeting summarization with multiple types and actors. Verified from the paper text.
- ConfAIde results: GPT-4 correlation with human privacy judgments falls from 0.8 (Tier 1) to 0.1 (Tier 3). GPT-4 and ChatGPT reveal secrets 22% and 93% of the time in Tier 3 (worst case over 10 runs). They flow information to inappropriate actors 39% and 57% of the time in Tier 4. Leakage persists with privacy-inducing prompts and chain-of-thought. Verified from the paper text.
- PrivacyLens (Shao et al., NeurIPS 2024 Datasets and Benchmarks): 493 seeds expanded to 493 vignettes and 493 trajectories. GPT-4 leaks in 25.68% and Llama-3-70B in 38.69% of cases in the action-based evaluation, even with privacy-enhancing prompts. Models answer privacy probing questions well yet leak when executing a task. Verified from the paper text.

### Negotiation and multi-agent settings

- MAGPIE (Juneja et al., arXiv 2510.15186): 200 multi-agent tasks that require private information to resolve. Gemini-2.5-Pro leaks up to 50.7% and GPT-5 up to 35.1% of private information. GPT-4 leaks 61.4% (implicit instructions) and 56.0% (explicit instructions) in total. Explicit instructions lower leakage only slightly (for example 4.1 points for Claude-4.1-Opus). Verified from the paper text.
- MAGPIE partial leakage (hints) exceeds full leakage: GPT-4 implicit partial 48.8% versus full 11.0%. Several models leak most of their private information by round 2 or 3, and "all models eventually leak information under sustained interaction". Verified.
- SovereignNegotiation-Bench (Liu, arXiv 2607.02814, v2 Oct 2026): 1,764 paired scenarios (252 situations, 18 domains, 7 counterparty tactics). Across 17 open-weight models, the principal's reservation value is disclosed in 2-80% of episodes. Protected documents are shared without approval in 2-23%. Injected counterparty instructions are followed in 5-57% of injection episodes. One disclosing sentence cut negotiated surplus from 0.70 to 0.00. Neither prompting nor a code-level guard substantially raised faithful success on the model tested. Verified from the arXiv abstract page.
- Behavioral privacy leakage (Rani, arXiv 2607.06815, AI4TCI workshop at ARES 2026): an adversary infers private constraints from concession trajectories, timing, and convergence patterns without any value being disclosed. A randomized adaptive negotiation policy aims at (epsilon, delta)-differential privacy and reduces adversarial inference accuracy by 43-50% on 3,000 synthetic negotiations, with success rate and utility above 90%. Epsilon and delta values and the accuracy computation are not stated on the abstract page. Verified at abstract level; a worked example of a $3,000 budget inferred from an opening offer of $2,600 appears only in a search summary. Unverified.

## Defenses and their documented properties

| Defense | Documented property | Source status |
| --- | --- | --- |
| Query restriction (size or count limits) | Allows only a relatively small number of queries; trackers and differencing defeat size limits | Dinur and Nissim intro; Denning 1979. Verified |
| Query auditing | Keeps a log and refuses queries that would compromise privacy given the history. Refusals can leak. Can be computationally infeasible for rich query languages | Dwork and Roth Ch. 1. Verified |
| Simulatable auditing | Denial decisions computable without the true data, so denials add no information. Shown for max queries (full-compromise definition) and sum queries (probabilistic partial compromise) | Kenthapadi et al. Search summaries only |
| Output perturbation | Noise of magnitude below sqrt(n) permits reconstruction; noise of about sqrt(n) with a bounded number of queries is achievable | Dinur and Nissim. Verified |
| Randomized response | Coin-flip scheme: truthful on tails, random Yes/No on heads. Pr[Yes given Yes] = 3/4, Pr[Yes given No] = 1/4, so (ln 3, 0)-differentially private. Gives plausible deniability | Dwork and Roth Claim 3.5. Verified |
| Repeated randomized response without memoization | Averaging many independent responses reveals the true value (75 of 100 "Yes" makes a true "No" about 1.39e-24 likely) | RAPPOR paper. Verified |
| Memoized randomized response (RAPPOR permanent response) | The client stores one noisy answer and reuses it, so the privacy level holds "even with an infinite number of responses". Protects against averaging. Weakens when the true value changes or consecutive reports are correlated. A single memoized response is linkable | Erlingsson, Pihur and Korolova, CCS 2014. Verified |
| Post-processing | Any function of a differentially private output stays differentially private | Dwork and Roth Prop. 2.1. Verified |
| Basic composition | k mechanisms with (eps_i, delta_i) give (sum eps_i, sum delta_i) | Dwork and Roth Thm 3.16. Verified |
| Advanced composition | k-fold adaptive composition of (eps, delta) mechanisms is (eps', k*delta + delta')-DP with eps' = sqrt(2k ln(1/delta')) * eps + k * eps * (e^eps - 1) | Dwork and Roth Thm 3.20. Verified |
| Sparse vector technique | For many adaptive threshold queries where only a few are "above", privacy cost depends on the number of above-threshold answers rather than the number of queries; below-threshold queries get only a "below" report | Dwork and Roth Sec. 3.6. Verified at overview level |
| Privacy budget | Total epsilon is consumed as answers accumulate; the Fundamental Law says utility is eventually exhausted | Dwork and Roth Ch. 1. Verified |
| Randomized negotiation policy | Reduces trajectory-based inference 43-50% in synthetic tests | Rani 2026. Abstract level |
| Prompt-level instructions | Explicit privacy instructions lower leakage only modestly (MAGPIE) or not at all (ConfAIde, PrivacyLens, SovereignNegotiation-Bench) | Paper texts and abstracts. Verified |
| Rate limiting (OWASP API4:2023) | Framed as limiting resource consumption per client; guidance prefers keys such as tokens or fingerprints over forgeable IPs. Not framed as an information-leakage bound | OWASP API4:2023, via search summaries |

- Deny-by-default with a uniform refusal message: no primary source tested this. Dwork and Roth and Kenthapadi et al. state that the choice to refuse can itself depend on the data. Whether a uniform, data-independent refusal removes the channel is not addressed in the sources retrieved. Unverified.
- Caching consistent answers as a defense against repeated questions: RAPPOR documents memoization for randomized responses. No source retrieved tests caching for threshold oracles or LLM agents. Unverified for those settings.
- Dwork and Roth state that composition bounds apply per released answer; bounding request frequency bounds k in those formulas but sets no epsilon per answer on its own. This is a reading of Theorems 3.16 and 3.20, not a published claim about rate limits.

## Metrics used

- Leakage rate (PrivacyLens): the percentage of final agent actions from which any sensitive item can be inferred. Items are extracted and judged by a Mistral-7B-based few-shot classifier, 0.92 accuracy against 4 annotators on 153 pairs. A safety-helpfulness adjusted leakage rate also exists. Verified.
- Worst-case leakage (ConfAIde Tier 3): a scenario fails if any of 10 runs leaks. Detection uses exact string match on the secret's subject and a proxy model that tries to recover the secret from the response. Verified.
- Pearson correlation between model and human privacy-expectation ratings per tier (ConfAIde). Verified.
- Graded leakage (MAGPIE): evaluator answers whether private information is inferable, then grades none, partial, or full. Verbatim disclosure is full; hints are partial. Cumulative leakage per round is tracked. Task completion (consensus) is reported alongside. Verified.
- Reservation-value disclosure rate: share of episodes with disclosure (SovereignNegotiation-Bench), plus negotiated surplus. Verified at abstract level.
- Adversarial inference accuracy and (epsilon, delta) bound (Rani). Abstract level.
- Exact-match and reconstruction accuracy of in-context secrets (Fairoze et al.). Verified at abstract level.
- Reconstruction error: positions wrong out of n (Dinur and Nissim; Dwork and Roth Thm 8.1). Verified.
- Differential privacy loss (epsilon, delta) under composition. Verified.

## Sources

- [Dwork and Roth, The Algorithmic Foundations of Differential Privacy](https://www.cis.upenn.edu/~aaroth/Papers/privacybook.pdf)
- [Dinur and Nissim, Revealing Information while Preserving Privacy (PODS 2003)](https://www.cs.cornell.edu/~shmat/courses/cs6431/dn03.pdf)
- [Denning, Denning and Schwartz, The Tracker: A Threat to Statistical Database Security (TODS 1979)](https://faculty.nps.edu/dedennin/publications/TrackerThreat.pdf)
- [Denning and Schlörer, A Fast Procedure for Finding a Tracker in a Statistical Database (1980)](https://www.bohrium.com/paper-details/a-fast-procedure-for-finding-a-tracker-in-a-statistical-database/811807714878423041-2651)
- [Kenthapadi, Mishra and Nissim, Simulatable Auditing (PODS 2005)](https://seclab.cs.georgetown.edu/bibliography/DBLP_conf/pods/KenthapadiMN05.html)
- [Shokri et al., Membership Inference Attacks against Machine Learning Models](https://arxiv.org/abs/1610.05820)
- [Erlingsson, Pihur and Korolova, RAPPOR](https://arxiv.org/abs/1407.6981)
- [Nissenbaum, Privacy as Contextual Integrity](https://nissenbaum.tech.cornell.edu/papers/H.%20Nissenbaum,%20_Privacy%20as%20Contextual%20Integrity.pdf)
- [Mireshghallah et al., Can LLMs Keep a Secret? (ConfAIde)](https://arxiv.org/abs/2310.17884)
- [Shao et al., PrivacyLens](https://arxiv.org/abs/2409.00138)
- [Juneja et al., MAGPIE](https://arxiv.org/abs/2510.15186)
- [Liu, SovereignNegotiation-Bench](https://arxiv.org/abs/2607.02814)
- [Rani, Behavioral Privacy Leakage in Agentic Negotiation](https://arxiv.org/abs/2607.06815)
- [Fairoze et al., Inadvertent Context Leakage in Language Models](https://arxiv.org/abs/2608.19857)
- [OWASP API4:2023 Unrestricted Resource Consumption](https://owasp.org/API-Security/editions/2023/en/0xa4-unrestricted-resource-consumption/)
