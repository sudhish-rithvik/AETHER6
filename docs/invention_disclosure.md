# Invention disclosure: working draft

Material for a conversation with a patent professional. **It is not a legal opinion, not a claim of
novelty and not a filing.**

## Read this first

- **The repository is public.** The method below was published there on 2026-12-29. In many countries
  a publication before filing destroys novelty; some, such as the United States, have a grace period
  with conditions. Ask a professional soon whether and where an application is still
  possible.
- Who counts as an inventor is a legal question. The project was specified by its owner and written
  largely with an AI system, and offices treat contributions by AI differently. State this openly.
- The prior-art search so far covers one literature database, mostly abstracts, and a first look at
  patents in which four were read. See [novelty hypotheses](novelty_hypotheses.md).

## The candidate

**Problem.** Stations that sleep to save energy take away the spare capacity that would absorb the
failure of a neighbour. A fixed margin of spare capacity ignores where the failure would happen and
whether the remaining stations could reach the affected devices.

**Method**, as implemented in `backend/controllers/energy.py`:

1. A digital twin is kept in step with the network from its telemetry alone.
2. A station with little load is chosen as a candidate for sleep.
3. The twin simulates the failure of another station twice over the same possible futures: with the
   candidate awake, and with it asleep.
4. The candidate may sleep only if sleep adds less than a set amount to the damage of that failure.
   This is repeated for several possible failures.
5. Sleeping stations are woken early if load is heading up, a station fails, or one shows wear.
6. The real effect is compared with the forecast, and the command is undone if the network did worse.

**What may set it apart.** Not the testing of actions in a twin, nor gating them by confidence: both are
published. The remaining difference is steps 3 and 4, a comparison of failure damage *with and without*
the sleeping station, made during operation.

## Closest known work

| Work | Shares | Differs |
|---|---|---|
| Masoudi et al. 2022, [doi](https://doi.org/10.1109/TVT.2022.3206498) | A twin estimates the risk of sleep decisions | Risk of delay through traffic, not of a further failure |
| Tian et al. 2020, [doi](https://doi.org/10.1109/ACCESS.2020.2997396) | Survivability together with energy | Backhaul, decided at planning time |
| Zhang et al. 2026, [arXiv:2605.24662](https://arxiv.org/abs/2605.24662) | Actions tested and gated in a twin | Its abstract names no further failures |
| Huawei, [US9301250B2](https://patents.google.com/patent/US9301250B2/en) | Wakes a sleeping cell when another fails: **step 5 is not new** | Does not ask before the sleep what a failure would do |
| Ma et al. 2026, [doi](https://doi.org/10.1145/3842721.3849657) | Twin-based cell shutdown | Its abstract names quality limits, not failures |

Checking that a system survives the loss of any one element ("N-1") is standard in power grids. A
reviewer may call its transfer to sleeping cells obvious.

## Evidence

**Unfavourable so far.** On three scenarios with eight seeds each, the method was not better than a
fixed margin of 50 % ([energy saving](energy.md)). A [trial](results.md) with eight random scenarios did not settle it
either. The [final benchmark](experiment_protocol.md) would test it as hypothesis H2 but has not been run.

## Open questions for the professional

1. Can anything still be filed after the publication, and where?
2. Is the comparison in steps 3 and 4 patentable at all, given N-1 checks in power grids?
3. Is a method without a measured advantage worth an application?
