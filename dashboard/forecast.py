"""
forecast.py

A 14-day price forecast for one item, plus an honest check of how good
that forecast actually is. Pure maths, no Streamlit and no database,
so it can be tested on its own.

THE MODEL: EXPONENTIAL SMOOTHING (ETS)
--------------------------------------
ETS (Error, Trend, Seasonal) forecasts by blending recent prices, with
the newest days counting the most and older days fading out
"exponentially". On top of that "level" it tracks:
  - a TREND (is the price drifting up or down?), DAMPED so the model
    doesn't assume a rise or fall carries on forever. Without damping a
    model that saw a crash would forecast the price going below zero.
  - a WEEKLY SEASON (seasonal_periods=7), because OSRS has weekend
    patterns in trading.

We model the LOG of the price, not the price itself. On a log scale a
5% move is the same size whether the item costs 100gp or 1B gp, which
suits prices much better, and turning the forecast back with exp()
means it can never go negative.

THE LIKELY RANGE (prediction interval)
--------------------------------------
Next to the forecast line, the model gives a range the price should
land inside 80% of the time. It widens further into the future,
because the further ahead you look, the more can change.

THE HONESTY CHECK (backtest)
----------------------------
A forecast line always LOOKS convincing, so we test it. We pretend it's
an earlier date, forecast the next 14 days from there, and compare with
what really happened. We do that from 4 different starting points and
average the error.
The yardstick is the simplest possible guess: "the price stays the
same as today" (called a NAIVE forecast). GE prices behave a lot like
a random walk, where tomorrow's best guess really is today's price, so
the naive guess is hard to beat. If our model can't beat it for an
item, the dashboard says so instead of pretending.
"""

import warnings

import numpy as np
import pandas as pd
from statsmodels.tsa.exponential_smoothing.ets import ETSModel

HORIZON = 14        # days to forecast
SEASON = 7          # weekly pattern
MIN_DAYS = 60       # need about 2 months of history to fit sensibly
INTERVAL = 0.80     # width of the likely range (80%)
BACKTEST_ORIGINS = 4
BACKTEST_STEP = 7   # days between backtest starting points


def prepare(prices: pd.Series) -> pd.Series:
    """
    Clean a daily price series ready for the model:
      - drop missing and non-positive prices (log needs > 0)
      - put it on a strict one-row-per-day calendar (asfreq), because
        the weekly season only works if every 7 rows really is a week
      - fill any missing days by drawing a straight line between the
        neighbours (interpolate), e.g. a day nobody traded the item
    """
    s = prices.dropna()
    s = s[s > 0]
    s.index = pd.to_datetime(s.index)
    s = s.sort_index().asfreq("D")
    return s.interpolate(method="time")


def _fit(prices: pd.Series):
    """Fit the ETS model to log prices. Returns the fitted results."""
    with warnings.catch_warnings():
        # The fitting routine can warn about how hard it had to search
        # for the best settings. That's normal and not useful to show.
        warnings.simplefilter("ignore")
        model = ETSModel(np.log(prices), error="add", trend="add", damped_trend=True,
                         seasonal="add", seasonal_periods=SEASON)
        return model.fit(disp=False)


def forecast(prices: pd.Series, horizon: int = HORIZON) -> pd.DataFrame | None:
    """
    Forecast the next `horizon` days.
    Returns a table indexed by date with columns forecast, lower, upper,
    or None if there isn't enough history.
    """
    s = prepare(prices)
    if len(s) < MIN_DAYS:
        return None
    result = _fit(s)
    frame = result.get_prediction(start=len(s), end=len(s) + horizon - 1) \
                  .summary_frame(alpha=1 - INTERVAL)
    dates = pd.date_range(s.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    # exp() turns log prices back into GP.
    return pd.DataFrame({
        "forecast": np.exp(frame["mean"].to_numpy()),
        "lower": np.exp(frame["pi_lower"].to_numpy()),
        "upper": np.exp(frame["pi_upper"].to_numpy()),
    }, index=dates)


def backtest(prices: pd.Series, horizon: int = HORIZON) -> dict | None:
    """
    How wrong would this model have been recently, compared with simply
    assuming the price stays flat?

    Returns average percentage errors for both, e.g.
        {"model_error": 4.1, "naive_error": 4.6, "tests": 4}
    meaning "over 14 days the model was off by 4.1% on average, the
    flat guess by 4.6%". None if there isn't enough history.

    The error measure is MAPE (Mean Absolute Percentage Error): for each
    day, how far off the guess was as a % of the real price, averaged.
    """
    s = prepare(prices)
    needed = MIN_DAYS + horizon + BACKTEST_STEP * (BACKTEST_ORIGINS - 1)
    if len(s) < needed:
        return None

    model_errors, naive_errors = [], []
    for i in range(BACKTEST_ORIGINS):
        # Cut the history at an earlier point, train on what came before,
        # and keep the next `horizon` days to check against.
        cut = len(s) - horizon - i * BACKTEST_STEP
        train, actual = s.iloc[:cut], s.iloc[cut:cut + horizon]

        guess = np.exp(_fit(train).forecast(horizon).to_numpy())
        flat = np.full(horizon, train.iloc[-1])

        model_errors.append(np.mean(np.abs(guess - actual.to_numpy()) / actual.to_numpy()))
        naive_errors.append(np.mean(np.abs(flat - actual.to_numpy()) / actual.to_numpy()))

    return {
        "model_error": float(np.mean(model_errors) * 100),
        "naive_error": float(np.mean(naive_errors) * 100),
        "tests": BACKTEST_ORIGINS,
    }


MIN_GAP = 0.3   # percentage points needed to call one clearly better


def verdict(scores: dict) -> str:
    """
    Turn backtest scores into a plain-English judgement.

    Being better or worse needs BOTH a relative gap (5%) and an absolute
    one (MIN_GAP percentage points). Otherwise 1.4% vs 1.3% error would
    count as "worse", when both are tiny and practically the same.
    """
    model, naive = scores["model_error"], scores["naive_error"]
    if model < naive * 0.95 and naive - model >= MIN_GAP:
        return (f"Useful: over the last few weeks the forecast was off by {model:.1f}% on "
                f"average, better than the {naive:.1f}% from just assuming the price stays flat.")
    if model <= naive * 1.05 or model - naive < MIN_GAP:
        return (f"About as good as a flat line: {model:.1f}% average error vs {naive:.1f}% "
                f"for assuming no change. Treat the trend with caution.")
    return (f"Not reliable for this item: {model:.1f}% average error, worse than the "
            f"{naive:.1f}% from just assuming the price stays flat. Shown for interest only.")
