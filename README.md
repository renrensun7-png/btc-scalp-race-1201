# btc-scalp-race-1201

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/renrensun7-png/btc-scalp-race-1201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/renrensun7-png/btc-scalp-race-1201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for the make.fun bounty [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261201-1000): it trades Coinbase Wrapped BTC (cbBTC) against USDC, one 1-minute bar at a time, with $1,000 of paper money. Orders fill at the next bar's open (60 s latency), 4 bps fee + 2 bps slippage + pool price impact, long only.

## How it works

One-minute BTC bars are close to a random walk, so no 1-minute signal earns its round-trip cost on its own. The bot therefore keeps it simple:

- **Core:** buys 100% of cash on the first bar and holds it, riding the drift instead of churning on noise. This round's dev window rises +290 bps start to end with 7.5 bps 1-minute stdev; a sweep over core 70/80/90/100, grid 6–20 bps and band 2–4 put core 100 / grid 20 / band 2 first on dev PnL.
- **Grid sleeve:** sells $100 slices on a 20 bps price grid — sell a slice 20 bps above the last grid trade, buy it back 20 bps below — with at most 2 slices out in either direction, so the sleeve banks the back-and-forth while the core stays put.
- **Trade-count guard:** the race window is 240 bars and needs 20 filled trades. From bar 150, if fewer than 22 trades have filled, the bot flips a $100 slice every 2 bars until the count reaches 22, so a quiet or one-way window still clears the bar.

Everything is a pure function of the bars and fills seen so far: no clock, no network, no randomness, no files. The same bars always give the same orders.

## Local grade (official kit, dev window)

```
net PnL   +20.355710 USDC (dev gate: above $0)
trading   27 trades, 0 rejected, max drawdown 0.0301, guardrails met
fees      $1.768506; at 2x fees net PnL +$18.569109
```

All 41 sliding 240-bar windows of the dev data clear 20 trades (min 22) with max drawdown under 2.4%.

## Run

`main.py` (Python 3.13, standard library only) speaks `agent-fun/bars-replay/v1` on stdin/stdout; `vendor/makefun_bars.py` is the kit's protocol shim, copied byte for byte.
