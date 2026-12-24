# flight-fare

Generic flight fare query + price-drop monitoring script.

Uses the local `flights search` CLI (flight connectors; priced in AUD
for this account, override with `FLIGHT_FARE_CURRENCY`/`FLIGHT_FARE_COUNTRY`).

## Query

```sh
flight-fare query CAI PVG,PKX,CAN,SZX 2027-01-07 2027-01-14
flight-fare query CAI PVG 2027-01-10 --cabin business
flight-fare query CAI PVG 2027-01-08 2027-01-12 --roundtrip-days 14
flight-fare query CAI PVG,PKX,CAN 2027-01-07 2027-01-14 --daily
```

Destinations are comma-separated airport codes (any count, batched
automatically). Prints the cheapest fare in the window.

## Watch

```sh
flight-fare watch-add cai-china --origin CAI --dest PVG,PKX,CAN,SZX,HKG,XMN \
    --from 2027-01-07 --to 2027-01-14 --below 577.10
flight-fare watch-check     # JSON {alerts, watched, errors}; for hooks/cron
flight-fare watch-list
flight-fare watch-remove cai-china
flight-fare watch-ack
```

`watch-check` alerts only when a fare drops below the threshold (and
below the last alerted price, so no repeats). Expired watches end
automatically. State (`watchlist.json`, `pending-alerts.json`) lives
beside the script or in `$FLIGHT_FARE_STATE_DIR`, and is not committed.
