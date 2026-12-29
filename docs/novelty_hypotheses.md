# Novelty hypotheses

**None of these is a confirmed contribution.** They are candidates to test against prior art and
experiments.

## First look at prior art (2026-12-29)

Found through OpenAlex. Only abstracts were read, so this list is incomplete and preliminary.

| Work | What its abstract describes | Overlaps |
|---|---|---|
| Zhang et al., *OpenTwin: Closed-Loop Digital Twins for Trustworthy Policy Deployment in Open RAN*, 2026, [arXiv:2605.24662](https://arxiv.org/abs/2605.24662) | Evaluates each action in a calibrated twin before execution, admits it only if the predicted range is safe with a bounded error rate, and detects drift | **16.1, 16.2 and part of 16.6, very closely** |
| Mahadasu, *Digital Twin-Driven Autonomous Enterprise 6G Networks for Fault Recovery and Energy Optimization*, 2024, [IJISAE](https://ijisae.org/index.php/IJISAE/article/view/8096) | Validates recovery actions by what-if simulation, with joint recovery and energy goals | 16.2, 16.4 |
| Ma et al., *TWINERGY*, MobiHoc 2026, [doi](https://doi.org/10.1145/3842721.3849657) | Twin-based cell shutdown under QoS constraints, with live network trials | 16.4 (energy part) |
| Knight et al., *Test Before You Sleep*, 2026, [doi](https://doi.org/10.1145/3842434.3844961) | City-scale twin that evaluates carrier switch-off policies | 16.4 (energy part) |
| Yu et al., *Digital Twin Driven Service Self-Healing With Graph Neural Networks in 6G Edge Networks*, JSAC 2023, [doi](https://doi.org/10.1109/JSAC.2023.3310063) | Anomaly detection and service redeployment with a twin and graph models | 16.6, unified framework |
| Wang, Pan, Liu, *Digital Twin-Driven Self-healing Framework for Cellular Networks...*, IEEE IoT Journal 2026, [doi](https://doi.org/10.1109/JIOT.2026.3768855) | No abstract available; the title overlaps directly. **Read in full first** | Unified framework |

## Assessment

Testing actions in a twin before applying them, and gating them on calibrated confidence, are already
published. Presenting either as the main novelty is unlikely to survive review.

| Hypothesis (specification section) | Status |
|---|---|
| 16.1 Confidence-aware intervention | Closely matched by OpenTwin |
| 16.2 Counterfactual verification of actions | Published in several forms |
| 16.3 Preventing secondary failures caused by the recovery itself | **No close match in this first pass; most promising** |
| 16.4 Joint energy and reliability control | Partly matched; the interaction with 16.3 looks open |
| 16.5 Adaptive prediction horizon | Not searched yet |
| 16.6 Closed-loop validation of interventions | Partly matched |

## Suggested direction (to be tested)

> When cells sleep to save energy, the spare capacity that would absorb a failure shrinks. A
> controller that estimates the risk that its own recovery or sleep actions trigger secondary
> overloads can save energy at an equal rate of cascading failures.

It would be refuted if a fixed capacity margin performs as well as the risk estimate. That simple
controller must therefore be one of the baselines.
