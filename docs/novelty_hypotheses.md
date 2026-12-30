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

## Second pass: energy saving under failures (2026-12-29)

Eight combinations of {cell sleep, energy saving} with {failure, survivability, margin, cascade, risk,
twin} in OpenAlex gave 125 titles, four of {adaptive horizon} with networks gave 119. All titles and the
abstracts below were read, no full texts. For patents see the third pass.

| Work | What its abstract describes | Difference to this project |
|---|---|---|
| Masoudi et al., *Digital Twin Assisted Risk-Aware Sleep Mode Management Using Deep Q-Networks*, IEEE TVT 2022, [doi](https://doi.org/10.1109/TVT.2022.3206498) | A twin estimates the risk that sleep modes of one station delay users, and sleep is stopped above a threshold | The risk comes from traffic, not from failures of other stations. **Closest work on 16.4** |
| Tian et al., *Joint Optimization of Survivability and Energy Efficiency in 5G C-RAN With mm-Wave Based RRH*, IEEE Access 2020, [doi](https://doi.org/10.1109/ACCESS.2020.2997396) | Placement of radio heads so that backhaul failures can be bypassed while links are switched off | Combines survivability and energy already, but at planning time and for the backhaul |
| Luna et al., *A robust approach to the cell switch-off problem in 5G ultradense networks*, HPCS 2019, [doi](https://doi.org/10.1109/HPCS48598.2019.9188085) | Switch-off plans that tolerate errors in the traffic estimate, by Monte Carlo sampling | Robust against demand, not against failures |
| Kumagai et al., *Wireless base station sleep mode control for energy saving with network congestion avoidance and network outage suppression*, IEICE Tech. Rep. 2011 | No abstract available; the title may overlap. **Read in full** | Unknown |
| Jawad et al., *A Runtime Safety Copilot for AI-Native O-RAN*, IEEE Access 2026, [doi](https://doi.org/10.1109/ACCESS.2026.3686132) | Checks AI actions against limits before execution, with rollback | Overlaps with the safety layer and rollback (16.2, 16.6) |

No work was found that, during operation, simulates the failure of a further station before it lets one
sleep. That is the absence of a hit in one database, not proof of novelty. Adaptive horizons are common in
model predictive control of vehicles and robots; none was found for self-healing networks.

## Third pass: patents (2026-12-30)

Five web searches, mostly on Google Patents. The pages of the four patents below were read, partly as
automatic summaries or translations. **This is a first look and does not replace a professional
search.** Applications are published up to 18 months after filing, so recent ones cannot be found.

| Patent | What it describes | Meaning for this project |
|---|---|---|
| Huawei, [US9301250B2](https://patents.google.com/patent/US9301250B2/en), priority 2010 | A cell that saves energy returns to normal when the cell covering for it fails | **Waking sleeping cells after a failure is not new** |
| ZTE, [US8977325B2](https://patents.google.com/patent/US8977325B2/en), priority 2010 | A cell asks its neighbour before it sleeps; the neighbour may refuse, for example if it would be overloaded | Checks the normal case, not a failure |
| Huawei, [US9730153B2](https://patents.google.com/patent/US9730153B2/en) and [CN105531963A](https://patents.google.com/patent/CN105531963A/en), priority 2013 | Chooses the cells to switch off under limits on capacity and on the area without coverage | Its "outage" is weak signal, not a broken station |
| MediaTek, [CN117858121A](https://patents.google.com/patent/CN117858121A/en), priority 2022 | Cells switched off by traffic and share of renewable energy | No failures considered |

None of the four estimates, before a cell sleeps, the damage of another station's later failure with and
without that cell.

## Assessment

Testing actions in a twin before applying them, and gating them on calibrated confidence, are already
published. Presenting either as the main novelty is unlikely to survive review.

| Hypothesis (specification section) | Status |
|---|---|
| 16.1 Confidence-aware intervention | Closely matched by OpenTwin |
| 16.2 Counterfactual verification of actions | Published in several forms |
| 16.3 Preventing secondary failures caused by the recovery itself | No close match for the sleeping case, but the effect was not better than a fixed margin so far ([energy saving](energy.md)) |
| 16.4 Joint energy and reliability control | Matched in parts by Masoudi et al. and Tian et al.; the interaction with 16.3 looks open |
| 16.5 Adaptive prediction horizon | Known from model predictive control, and [no benefit found here](digital_twin.md#should-the-horizon-adapt-to-the-situation) |
| 16.6 Closed-loop validation of interventions | Partly matched |

## Suggested direction (to be tested)

> When cells sleep to save energy, the spare capacity that would absorb a failure shrinks. A
> controller that estimates the risk that its own recovery or sleep actions trigger secondary
> overloads can save energy at an equal rate of cascading failures.

It would be refuted if a fixed capacity margin performs as well as the risk estimate. That simple
controller must therefore be one of the baselines.
