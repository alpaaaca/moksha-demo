"""Wait for an outside system: the payment provider's settlement export.

    make vendor                         # the provider, in a terminal of its own
    moksha start settlement --param day=2026-10-03 --wait

The provider takes a while to make a day's export, and says when it's done
by calling back. So the run asks for it, then waits for the callback as a
signal, with a deadline:

    request_settlement ──► wait_signal("settlement_ready", timeout) ──► load_settlement
     (job + whom to call)     │ payload: {"job", "status",                (the export as a
                              │           "location" | "error"}           data version)
                              ├─ status "failed"  ──► the run fails with the provider's reason
                              └─ no callback in time ──► cancel_settlement, then the run fails

The provider calls moksha's API (RunService/SignalRun) with the run ID the
request carried: see shop/vendor.py, which does it with plain HTTP, as any
system could. While the run waits, no worker is busy: the server holds the
wait and its timer, and a restart or deploy doesn't lose either.

Try it with the provider misbehaving:

    make vendor SILENT=1      # never calls back: the run times out, cancels the job
    moksha start settlement --param day=2026-11-01 --wait   # no payments that day: it says "failed"
"""

from datetime import timedelta

import moksha as mk

from .steps import SETTLEMENT_SIGNAL, cancel_settlement, load_settlement, request_settlement


class ProviderFailed(Exception):
    """The provider called back, and said it couldn't make the export."""


class ProviderTimedOut(Exception):
    """The provider never called back."""


@mk.pipeline(title="Settlement (waits for the provider)", group="shop")
def settlement(ctx, day: str, wait_minutes: int = 30):
    """Asks the payment provider for the day's settlement, waits for its callback, loads the export."""
    job = ctx.step(request_settlement, day, ctx.run_id)

    try:
        done = ctx.wait_signal(SETTLEMENT_SIGNAL, timeout=timedelta(minutes=wait_minutes))
    except mk.SignalTimeout:
        # Don't leave the provider working for nobody, and fail loudly: a
        # missing settlement is something a person should hear about.
        ctx.step(cancel_settlement, job)
        raise ProviderTimedOut(f"no callback for {job} within {wait_minutes} min; the job is cancelled")

    done = done or {}
    if done.get("job") != job:
        raise ProviderFailed(f"the callback is for {done.get('job')!r}, this run asked for {job!r}")
    if done.get("status") != "succeeded":
        raise ProviderFailed(f"{job}: {done.get('error') or done.get('status') or 'no reason given'}")

    loaded = ctx.step(load_settlement, done["location"], day)
    return {"day": day, "job": job, **loaded.result}
