# WBTC market research

The order-coupled shadow implementation has been removed following PR #9 review.
There are no hooks in swap execution or strategy evaluation. The collector saves
raw public market observations only, and defaults to disabled.

See [research design, self-review and runbook](../../research/wbtc_shadow/README.md).
