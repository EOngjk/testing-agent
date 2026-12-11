"""CLI entrypoint for annual batch regulatory audit testing."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from audit_agent.config import discover_mission_configs, load_llm_config
from audit_agent.engine.orchestrator import run_batch_missions
from audit_agent.llm.client import create_llm_client

app = typer.Typer(help="Automated Annual Regulatory Audit Testing Agent")
console = Console()


@app.command("init-year")
def init_year(
    year: str = typer.Option(..., "--year", "-y", help="Audit year (e.g. 2026)"),
    data_root: Path = typer.Option(Path("data"), "--data-root"),
    missions_dir: Path = typer.Option(Path("config/missions"), "--missions-dir"),
) -> None:
    """Create the annual data/<year>/mission_{1..4}/evidence folder structure."""
    configs = discover_mission_configs(missions_dir)
    if not configs:
        console.print(f"[red]No mission YAML configs found in {missions_dir}[/red]")
        raise typer.Exit(1)

    for cfg in configs:
        ev_dir = data_root / year / cfg.mission_id / "evidence"
        ev_dir.mkdir(parents=True, exist_ok=True)
        console.print(f"[green]Ready:[/green] {ev_dir} (place template.xlsx in parent folder)")


@app.command("run")
def run_missions(
    year: str = typer.Option(..., "--year", "-y", help="Audit year (e.g. 2026)"),
    mission: Optional[str] = typer.Option(
        None, "--mission", "-m", help="Optional single mission_id (e.g. mission_1)"
    ),
    data_root: Path = typer.Option(Path("data"), "--data-root"),
    runs_root: Path = typer.Option(Path("runs"), "--runs-root"),
    missions_dir: Path = typer.Option(Path("config/missions"), "--missions-dir"),
    llm_config_path: Path = typer.Option(Path("config/llm.yaml"), "--llm-config"),
    mock: bool = typer.Option(
        False, "--mock", help="Run with offline MockAuditLLMClient instead of enterprise cloud LLM"
    ),
) -> None:
    """Execute all configured audit missions (or a single mission) in automated batch mode."""
    configs = discover_mission_configs(missions_dir)
    if mission:
        configs = [c for c in configs if c.mission_id == mission]
        if not configs:
            console.print(f"[red]Mission '{mission}' not found in {missions_dir}[/red]")
            raise typer.Exit(1)

    llm_cfg = load_llm_config(llm_config_path)
    if mock:
        llm_cfg.provider = "mock"
    llm_client = create_llm_client(llm_cfg)

    console.print(
        f"[bold cyan]Starting Annual Regulatory Audit Batch Run[/bold cyan] "
        f"(year={year}, provider={llm_cfg.provider}, missions={len(configs)})"
    )

    results, consolidated_md, consolidated_docx = run_batch_missions(
        mission_configs=configs,
        audit_year=year,
        data_root=data_root,
        runs_root=runs_root,
        llm_client=llm_client,
    )

    table = Table(title=f"Audit Batch Summary ({year})")
    table.add_column("Mission")
    table.add_column("PASS", justify="right")
    table.add_column("FAIL", justify="right")
    table.add_column("PARTIAL", justify="right")
    table.add_column("NOT_TESTED", justify="right")
    table.add_column("Workpaper")

    for r in results:
        c = r.status_counts()
        table.add_row(
            r.mission_id,
            str(c["PASS"]),
            str(c["FAIL"] + c["EXCEPTION"]),
            str(c["PARTIALLY_TESTED"]),
            str(c["NOT_TESTED"]),
            str(r.output_excel_path or "-"),
        )

    console.print(table)
    console.print(f"[green]Consolidated Markdown Report:[/green] {consolidated_md}")
    console.print(f"[green]Consolidated Word Report:[/green] {consolidated_docx}")


if __name__ == "__main__":
    app()
