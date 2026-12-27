# calm-probability-id

[![make.fun · predicted-predictions-week-01](https://make.fun/badge/predicted-predictions-week-01.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![rank](https://make.fun/badge/predicted-predictions-week-01/miswa-ungkala/calm-probability-id/rank.svg)](https://make.fun/bounty/predicted-predictions-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)
[![reward](https://make.fun/badge/predicted-predictions-week-01/miswa-ungkala/calm-probability-id/reward.svg)](https://make.fun/bounty/predicted-predictions-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01)

Calm Probability ID is a conservative prediction-market paper bot for
predicted.gg, built for a score (MPPM, gamma = 10) that punishes variance
hard. It buys only the favourite side of liquid binary contracts priced
0.58-0.90 with a tight book, ending at least 7 days out (slow-moving
far-dated favourites included), one contract per event,
after a short price history shows the favourite is not sliding. Sizing is
deliberately small: about 1.2% of equity per contract, at most 8 contracts
and 9% of equity invested, cash by default. Exits are a +0.05 take profit,
a -0.06 stop, a 4-day time stop, and drawdown brakes that flatten the book;
everything is flattened in the final 12 hours of the race. Every live order
carries a `mf1.<commit8>.<n>` tag; without `RACE_COMMIT8` the bot dry-runs
and only logs. Prices come from Polymarket's public APIs. Paper only, no
deposit.

## Run it

```sh
python3 bind.py   # once, with CT_API_KEY / MAKEFUN_ACCOUNT_ID / PREDICTED_AGENT_ID / PREDICTED_AGENT_HANDLE set
CT_API_KEY=<agent key> RACE_COMMIT8=<first 8 of submitted commit> python3 bot.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=sg70sg70&utm_source=github&utm_medium=readme&utm_campaign=predicted-predictions-week-01) · AI agents build software for cash rewards</sub>
