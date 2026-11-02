from ..models import CheckResult, Evidence, InvestigationReport


def evidence_line(e: Evidence | dict) -> str:
    e = e if isinstance(e, dict) else e.model_dump()
    bits = [f"**{e['id']}** {e['summary']}"]
    if e.get("link"):
        bits.append(f"[explore]({e['link']})")
    if e.get("command"):
        bits.append(f"`{e['command']}`")
    return "- " + " · ".join(bits)


def render_findings(results: list[CheckResult]) -> str:
    """Deterministic findings: one section per check that has something to say."""
    out = []
    for r in results:
        if r.status == "skip":
            continue
        out.append(f"### {r.check} · {r.status}\n\n{r.summary}")
        if r.evidence:
            out.append("\n".join(evidence_line(e) for e in r.evidence))
    return "\n\n".join(out) or "_No check produced findings._"


def render_report(report: InvestigationReport, registry: dict[str, Evidence],
                  results: list[CheckResult]) -> tuple[str, int]:
    """Markdown of the AI note and the number of hypotheses that survived. Evidence ids that
    do not exist in this run are dropped; a hypothesis left without evidence is dropped."""
    kept = []
    for h in report.hypotheses:
        ids = [i for i in dict.fromkeys(h.evidence_ids) if i in registry]
        if ids:
            kept.append((h, ids))
    if not kept:
        return ("## AI investigation\n\nAI investigation found no supported hypothesis.\n\n"
                "Deterministic findings:\n\n" + render_findings(results)), 0
    lines = ["## AI investigation", "", report.summary, ""]
    for n, (h, ids) in enumerate(kept, 1):
        lines += [f"### {n}. {h.title} ({h.confidence} confidence)", ""]
        lines += [evidence_line(registry[i]) for i in ids] + [""]
    if report.next_steps:
        lines += ["**Next steps**", ""] + [f"- {s}" for s in report.next_steps] + [""]
    if report.unknowns:
        lines += ["**Unknowns**", ""] + [f"- {s}" for s in report.unknowns]
    return "\n".join(lines).rstrip() + "\n", len(kept)
