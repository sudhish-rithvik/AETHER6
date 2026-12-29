# Research methodology

## Rules
1. Every reported number names its run: configuration hash, seed and code version (`summary.json`).
   Results from a `-dirty` code version are not publishable.
2. Controllers are compared on the same seeds and events, and the difference is analysed per seed.
3. The scenarios, metrics and primary comparison are fixed before the final runs.
4. Report the mean, standard deviation and 95 % confidence interval over seeds, including
   unfavourable and null results. Choose the number of seeds from a pilot run.
5. Tune on one set of seeds and evaluate on another. Split prediction datasets by run, never by row.
6. A digital twin may not see the simulator's future: use `clone(reseed=..., forget_future=True)`.
   A twin that shares the simulator's exact equations is still optimistic, so mismatch between the
   two must be an experimental variable.

## Baselines
A none, B reactive, C predictive without a twin, D energy only, E twin without uncertainty, and the
proposed system. In every one, devices reselect cells by themselves as real terminals do.

## Validation so far
Automated tests cover path loss against 3GPP formulas, SINR by hand calculation, shadowing
statistics, conservation of data, capacity limits on every tick of every scenario, load and
interference trends, failure and sleep behaviour, reproducibility and clone isolation. Halving and
quartering the time step on one seed changed throughput and mean power by less than 3 %. Comparison
with an independent simulator (Sionna, or ns-3) is still to be done.

## Prior-art review plan
1. Search IEEE Xplore, ACM, arXiv and OpenAlex, and patents in Google Patents and Espacenet. Combine
   {digital twin, what-if, counterfactual} with {self-healing, cell outage, energy saving, cascading
   failure, uncertainty, risk} and {RAN, 5G, 6G, O-RAN}.
2. Record the query, date and hits. Screen by abstract, then read in full anything that shares two or
   more elements with a hypothesis.
3. Fill in a table of features against prior work, and revise the hypotheses.
4. Repeat before submission. Have a patent professional assess patentability.

A first pass over OpenAlex on 2026-12-29 is summarised in [novelty_hypotheses.md](novelty_hypotheses.md).
