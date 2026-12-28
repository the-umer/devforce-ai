"""Turns structured agent output into the project's documents."""

from __future__ import annotations

from agents.contracts import ArchitectureDesign, RequirementSpec


def _bullets(items) -> str:
    return "\n".join(f"- {i}" for i in items) or "- None"


def srs(spec: RequirementSpec) -> str:
    stories = []
    for story in spec.user_stories:
        criteria = "\n".join(
            f"- **{c.id}** ({c.check}{': `' + c.target + '`' if c.target else ''}): {c.text}"
            for c in story.acceptance_criteria
        )
        stories.append(
            f"### {story.key}\n\nAs {story.as_a}, I want {story.i_want}, so that {story.so_that}.\n\n"
            f"Covers: {', '.join(story.requirement_keys) or 'none'}\n\n{criteria}"
        )
    return f"""# Software Requirement Specification: {spec.title}

{spec.overview}

## Functional requirements

{_bullets(f"**{r.key}**: {r.text}" for r in spec.functional)}

## Non-functional requirements

{_bullets(f"**{r.key}**: {r.text}" for r in spec.non_functional)}

## User stories and acceptance criteria

{chr(10).join(s + chr(10) for s in stories)}
## Out of scope

{_bullets(spec.out_of_scope)}

## Assumptions

{_bullets(spec.assumptions)}

## Milestones

{chr(10).join(f"{i}. {m}" for i, m in enumerate(spec.milestones, 1))}
"""


def architecture(design: ArchitectureDesign) -> dict[str, str]:
    entities = []
    for entity in design.entities:
        rows = "\n".join(f"| {f.name} | {f.type} | {f.notes} |" for f in entity.fields)
        entities.append(
            f"### {entity.name}\n\n{entity.purpose}\n\n| Field | Type | Notes |\n|---|---|---|\n{rows}\n\n"
            f"Relationships: {'; '.join(entity.relationships) or 'none'}\n"
        )
    diagram = design.data_flow_mermaid.strip().removeprefix("```mermaid").removesuffix("```").strip()
    main = f"""# Architecture

{design.overview}

## Technologies

{_bullets(f"**{k}**: {v}" for k, v in design.technologies.items())}

## Components

{_bullets(f"**{k}**: {v}" for k, v in design.components.items())}

## Data flow

```mermaid
{diagram}
```

## Data model

{chr(10).join(entities) or "No stored data."}
## Security

{_bullets(design.security)}

## Performance

{_bullets(design.performance)}

## API

{f"The contract is [`{design.api_contract_path}`](../../{design.api_contract_path})." if design.api_contract_path else "There is no API."}
"""
    files = {"docs/architecture/ARCHITECTURE.md": main}
    for number, record in enumerate(design.decisions, 1):
        slug = "-".join("".join(c if c.isalnum() else " " for c in record.title.lower()).split())[:60]
        files[f"docs/architecture/decisions/{number:03d}-{slug}.md"] = (
            f"# {number}. {record.title}\n\n## Context\n\n{record.context}\n\n## Decision\n\n{record.decision}\n\n"
            f"## Consequences\n\n{record.consequences}\n"
        )
    return files


def security(report: dict, scans: dict) -> str:
    rows = "\n".join(
        f"| {name} | {'ran' if scan['ran'] else 'not executed'} | {len(scan['findings']) if scan['ran'] else scan.get('error', '')[:120]} |"
        for name, scan in scans.items()
    )
    findings = "\n".join(
        f"- **{f['severity']}** `{f['file']}:{f['line']}` {f['title']}. {f['suggestion']}"
        for f in report["findings"]
    )
    return f"""# Security review

{report["summary"]}

## Reviewed areas

{_bullets(report["reviewed"])}

## Scanners

Findings of the scanners include false alarms. The summary above says how they were judged.

| Scanner | State | Findings |
|---|---|---|
{rows}

## Open findings

{findings or "- None"}
"""
