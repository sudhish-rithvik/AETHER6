# Prediction and anomaly detection

Everything on this page was trained and tested on simulated runs. The numbers say how the methods
compare in this simulator, not how well they would work in a real network.

## In short
- **Failures: no learned model beat a plain threshold on the health sensor.** The intervals of all
  six methods overlap. Nearly every failure with a warning was found; none without a warning was.
- **Radio load:** gradient boosting has an error 8 to 10 % below "the load stays as it is".
- **Anomalies:** a one-class SVM finds most wear and backhaul faults, but little interference.

## Data

`make models` simulates the dataset and trains everything (less than 10 minutes on the development
machine). The dataset has 200 runs of 900 s with the default network and no controller. Each run
draws its load, traffic surges and faults at random:

| Fault | Pattern |
|---|---|
| Wear that ends in a failure | Straight, slow-then-sudden or fast-then-slow. The station fails at a hidden health level between 0 and 0.6 |
| Wear that never ends in a failure | A third of all wear; looks the same until it stops |
| Weak sensors | The health and temperature sensors show 100 %, 50 % or 15 % of the damage |
| Sudden failure | No warning at all |
| Backhaul cut, interference | At a random place and time |

Whole runs go to one split: 110 for training, 40 for validation, 50 for testing. The folder holds one
Parquet file per run and `metadata.json` with every configuration, seed and the code version.

## Preventing leakage
- A feature at time t uses the last 60 samples of the station and of its three nearest neighbours,
  never later ones. A test changes the future and checks that no feature moves.
- True health, failure state, station names, positions and the time are not inputs.
- The available bandwidth is not an input either. In this simulator it follows the true health
  without noise, so it gave hidden faults away. In a first trial with 100 other runs that
  included it, the learned models reached a precision-recall area of 0.34 to 0.57. That trial is
  void.
- Calibration, alarm thresholds, early stopping and the choice of settings use validation runs only.
  The 50 test runs were evaluated once.
- Live predictions use the same feature code as training; a test compares the two.

## Failure within the next 60 s

1.6 % of the test samples are followed by a failure, so guessing gives a precision-recall area of
0.016. The intervals come from resampling whole runs. "Found" counts failures with an alarm in their
last 60 s.

| Model | Precision-recall area | 95 % interval | Found | Median warning | False alarms per station-hour |
|---|---|---|---|---|---|
| Health sensor threshold | 0.340 | 0.25 to 0.45 | 51 of 74 | 96 s | 0.75 |
| Logistic regression | 0.300 | 0.23 to 0.42 | 48 of 74 | 80 s | 1.54 |
| Random forest | 0.314 | 0.24 to 0.40 | 48 of 74 | 74 s | 1.34 |
| Gradient boosting | 0.317 | 0.24 to 0.41 | 49 of 74 | 82 s | 1.67 |
| GRU | 0.288 | 0.22 to 0.38 | 51 of 74 | 97 s | 0.66 |
| LSTM | 0.302 | 0.23 to 0.39 | 51 of 74 | 97 s | 0.61 |

- 53 of the 74 failures had wear before them, and the methods found 48 to 51 of those. The other 21
  came without warning and nothing found them.
- The likely reason for the tie: what separates harmless from fatal wear is the hidden health level,
  and no input reveals it. All methods see that a station is worn and none can know when it will fail.
- The dashboard shows gradient boosting; the controllers use the health sensor. Gradient boosting had the
  best validation score of the models that need no PyTorch (0.265, against 0.255 for the threshold), a
  margin too small to mean anything.
- Probabilities are calibrated with isotonic regression; the calibration error is about 0.002. With
  events this rare, a small error is easy to reach.
- A median warning above 60 s is possible because an alarm may start before the last minute.

## Radio load ahead

Mean absolute error of the share of radio resources in use:

| Model | 10 s | 30 s | 60 s |
|---|---|---|---|
| Last value | 0.104 | 0.135 | 0.163 |
| Average of 10 s | 0.101 | 0.130 | 0.158 |
| Average of 60 s | 0.121 | 0.142 | 0.169 |
| Exponential smoothing | 0.098 | 0.128 | 0.157 |
| Linear trend | 0.114 | 0.177 | 0.235 |
| Ridge regression | 0.099 | 0.130 | 0.161 |
| Gradient boosting | **0.094** | **0.123** | **0.150** |
| GRU | 0.096 | 0.124 | 0.153 |
| LSTM | 0.095 | 0.124 | 0.152 |

Exponential smoothing gets about half of the gain without any training. Surges start at random, so
their start cannot be forecast. A second model gives a bound that the load should stay below 90 % of
the time; in the test it did so 93 to 94 % of the time, so it is slightly cautious.

## Unusual behaviour

The detectors learn from normal samples only. Their limit is set so that 1 % of normal validation
samples exceed it.

| Detector | ROC area | Wear found | Backhaul found | Interference found | False alarms |
|---|---|---|---|---|---|
| Z-score | 0.874 | 5 % | 19 % | 2 % | 0.4 % |
| Isolation forest | 0.879 | 7 % | 33 % | 6 % | 0.8 % |
| One-class SVM | 0.919 | 73 % | 99 % | 13 % | 0.9 % |

"Found" is the share of samples during the fault. The interference figure counts every station
within 250 m of the source, and many of those are hardly affected. The link capacity is not an
input, since a cut link would then be trivial to spot.

## With a controller in the loop

The models learned from networks that nobody controls. `aether6 shift` gives them the same 50 new
scenarios (600 s, seeds 2000 to 2049) with and without a controller. In brackets: 95 % confidence interval of
the paired difference to no control.

| Controller | Failure, PR area | Load error 10 s ahead | 30 s | 60 s | Last value, 30 s |
|---|---|---|---|---|---|
| None | 0.251 | 0.104 | 0.135 | 0.170 | 0.149 |
| Fixed rules | 0.249 | 0.113 [+0.007, +0.013] | 0.147 [+0.009, +0.016] | 0.179 [+0.006, +0.013] | 0.163 |
| Aether6 | 0.285 | 0.126 [+0.018, +0.026] | 0.166 [+0.025, +0.036] | 0.202 [+0.024, +0.040] | 0.182 |

**Load forecasts get worse once a controller acts**, by 23 % at 30 s under Aether6. Controlled load is also
harder to foresee as such: the error of the last value rises by as much, and the model keeps its lead of
about 9 %. Failure prediction shows no loss, but its differences have no interval here. Aether6 is not
affected, because it does not use these models.

## Limits
- One network layout with seven stations, and faults from the generator above. Other layouts or
  fault types are untested.
- The models were trained on runs without a controller, and their load forecasts get worse with one; see
  above. Training on controlled runs has not been tried.
- One training seed. The spread between seeds has not been measured.
- The dashboard stores predictions and anomalies at most every 10 simulated seconds, and only while
  somebody looks at them. Training runs on the command line, not through the API.

## Files

Models are kept in `models/default/` (not in Git) in the skops format, which refuses unknown types;
Python pickles are never read. `report.json` holds all test results. The recurrent models are only
compared, not saved. They need PyTorch (`uv sync --extra deep`); `--no-deep` leaves them out.
