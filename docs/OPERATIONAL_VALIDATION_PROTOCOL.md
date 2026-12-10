# Prospective inventory validation protocol

## Purpose

Validate whether a forecast-driven replenishment policy improves service and/or reduces realized operating cost relative to the retailer's existing policy. M5 is not sufficient for this phase because it contains sales but no verified inventory positions, stockout flags, purchase orders, lead-time realizations, or retailer-approved cost data.

## Required data contract

Supply a privacy-safe item-store-day or item-store-event dataset with:

- Stable item and store identifiers.
- Date and observed units sold.
- Opening and closing on-hand inventory.
- In-stock / out-of-stock status and stockout start/end timestamps.
- Replenishment order quantity, order date, expected arrival and actual receipt date.
- Returns, cancellations, substitutions and lost-sales estimates where recorded.
- Unit acquisition cost, holding-cost basis, order-processing cost and shortage/lost-margin cost.
- Promotions, price changes and calendar events with the timestamp at which each became known.
- Existing replenishment policy decisions and service-level targets.

Record source system, extraction timestamp, timezone, units, missingness, data lineage and permission to use the data. Never infer an out-of-stock label from zero sales alone.

## Study design

1. **Pre-register the protocol.** Define primary outcomes, exclusions, cost accounting, forecast horizon, service target, randomization unit and stopping rule before looking at treatment outcomes.
2. **Establish a baseline.** Replay the existing policy on a historical period with verified inventory and receipt records. Validate the inventory balance equation each day.
3. **Shadow mode.** Generate candidate forecasts and orders without changing operations. Compare recommendations with actual decisions and resolve data-quality issues.
4. **Controlled pilot.** Randomize comparable stores or item-store clusters to existing policy versus candidate policy, stratifying by category, demand volume and store. Avoid cross-arm inventory transfers where possible.
5. **Protect customers and operations.** Apply order caps, minimum stock safeguards, human override, escalation and rollback criteria.
6. **Measure outcomes.** Primary: realized total relevant cost per item-store-week and fill rate. Secondary: stockout duration, lost units, average inventory, waste/expiry, order frequency, forecast error and override rate.
7. **Estimate uncertainty.** Use cluster-aware confidence intervals at the randomization unit, report intention-to-treat results, pre-specify missing-data handling and adjust for multiple primary comparisons if applicable.
8. **Replicate.** Repeat across a later time window and additional stores before claiming generalizable savings.

## Cost accounting

Costs must be supplied or approved by the retailer. Document the accounting definition and currency for holding, ordering, shortage/lost margin, waste, markdown, expedited freight and return costs. Do not use the project's illustrative M5 cost parameters as realized business economics.

## Acceptance criteria

A claim of operational savings requires all of the following:

- Verified inventory and receipt data with reconciled stock balances.
- A controlled comparison against the existing replenishment policy.
- Positive estimated net benefit after all agreed costs.
- Service-level non-inferiority or improvement under a pre-agreed margin.
- Confidence intervals and sensitivity to exclusions / missing data.
- Replication on a later period or independent store cohort.

Until those criteria are met, report only offline simulation results and label them as simulated.

## M5-specific boundary

M5 sales are censored observations whenever availability is constrained, but the dataset does not identify which zero or low-sales observations are stockouts. Synthetic masking experiments are stress tests only. They cannot prove latent demand reconstruction or operational savings.
