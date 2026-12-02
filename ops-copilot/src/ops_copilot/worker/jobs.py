"""Job handlers; checks and the investigator keep their existing responsibilities."""
from functools import partial

from ..checks.base import RunContext
from ..config import ResolvedService
from ..db.incidents import IncidentStore
from ..db.notifications import NotificationStore
from ..investigator.llm import InvestigationContext
from ..investigator.run import run_investigation, service_summary
from ..models import AlertEvent, CheckResult, DeployEvent, Evidence
from ..playbooks.triage_alert import _deployed_within


def handlers(ctx) -> dict:
    return {
        "verify_round": ctx.deploy_verify.verify_round,
        "verify_publish": ctx.deploy_verify.verify_publish,
        "triage": ctx.triage.run,
        "ai_note": partial(ai_note, ctx),
        "dag_watch_tick": ctx.watch_dags.run_tick,
        **({"profile_sync": lambda job: ctx.profiles.run(job, ctx.settings.worker_id)}
           if ctx.profiles is not None else {}),
    }


async def ai_note(ctx, job: dict) -> None:
    run = await ctx.store.get_run(job["run_id"])
    data = run["data"]
    iid = data["incident"]
    if "ai" not in data:
        deploy = run["playbook"] == "deploy_verify"
        event = (DeployEvent.model_validate(data["event"]) if deploy else
                 AlertEvent.model_validate(data["alert"]))
        svc = ResolvedService(**run["profile_snapshot"]) if run["profile_snapshot"] else None
        rc = RunContext(event=event, service=svc, connectors=ctx.connectors, run_id=run["id"],
                        links=ctx.config.links, store=ctx.store, _n=run["evidence_seq"],
                        ignore_alerts=frozenset(ctx.config.ignore_alerts))
        rows = ([result for rd in data["rounds"] for result in rd["results"]] if deploy else
                data["results"])
        results = [CheckResult.model_validate(r) for r in
                   (data["rounds"][-1]["results"] if deploy else rows)]
        registry = {e["id"]: Evidence(**e) for r in rows for e in r["evidence"]}
        diff = await ctx.deploy_verify._deploy_diff(rc, event, registry) if deploy else ""
        if deploy:
            deploys = await ctx.store.recent_deploys(2)
            recent = any(d["service"] == event.service for d in deploys)
            trigger = (f"Pilot deploy of {event.service} {event.version} failed verification "
                       f"(failing signals: {', '.join(data.get('failing_signals', [])) or '-'}). "
                       "Checks decide pass/fail; explain why.")
            title, severity = f"{event.service} pilot {event.version} · AI note", "fail"
        else:
            recent = _deployed_within(results, event.service, 2)
            trigger = (f"Alert {event.name} ({event.severity}) firing on "
                       f"{event.service or 'an unknown service'}. labels={event.labels} "
                       f"annotations={event.annotations}")
            title = f"AI note · {event.name} · {event.service or 'unknown service'} · {iid}"
            severity = event.severity
        ictx = InvestigationContext(
            run_id=run["id"], service=event.service, service_summary=service_summary(svc),
            trigger=trigger, results=results, registry=registry, rc=rc, store=ctx.store,
            config=ctx.config, diff=diff, recent_deploy_2h=recent)
        reserved = False
        async with ctx.jobs.transaction(job, ctx.settings.worker_id) as tx:
            if tx is None:
                return
            await tx._exec("SELECT pg_advisory_xact_lock(682741904)")
            if (ctx.llm is not None and
                    await tx.llm_runs_today() < ctx.settings.llm_max_runs_per_day):
                reserved = await tx.record_llm_run(run["id"])
        # An interrupted attempt is best effort; never spend the allowance twice for one run.
        ai = await run_investigation(ctx, ictx) if reserved else None
        async with ctx.jobs.transaction(job, ctx.settings.worker_id) as tx:
            if tx is None:
                return
            data = (await tx.get_run(run["id"]))["data"]
            data["ai"] = None
            if ai:
                await IncidentStore(tx).post_note(iid, ai[0], "ai", run["id"])
                body = f"Incident: {iid}\n\n{ai[0]}" if deploy else ai[0]
                await NotificationStore(tx).send(title, body, severity, job["id"])
                data["ai"] = {"hypotheses": ai[1]}
            await tx.update_run(run["id"], data=data, evidence_seq=rc._n)
    await ctx.incidents.mirror(iid)
    await ctx.notifier.deliver(job["id"])
