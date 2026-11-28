"""Rich terminal UI formatting, badges, panels, and interactive menus."""

from typing import List, Optional
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich.markdown import Markdown

from shx.core.safety.rules import RiskLevel, RiskReport
from shx.core.simulator import SimulationReport, format_size
from shx.llm.client import FlagExplanation

console = Console()


def get_risk_badge(level: RiskLevel, score: int) -> Text:
    """Generate color-coded risk badge."""
    if level == RiskLevel.SAFE:
        return Text(f" SAFE ({score}/100) ", style="bold green on #1c2e1c")
    elif level == RiskLevel.MODERATE:
        return Text(f" MODERATE RISK ({score}/100) ", style="bold yellow on #332b00")
    elif level == RiskLevel.DANGEROUS:
        return Text(f" DANGEROUS ({score}/100) ", style="bold white on #8b0000")
    elif level == RiskLevel.CRITICAL:
        return Text(f" CRITICAL - BLOCKED ({score}/100) ", style="bold white on red")
    return Text(f" UNKNOWN ({score}/100) ")


def render_command_card(
    command: str,
    summary: str,
    report: RiskReport,
    flags_breakdown: Optional[List[FlagExplanation]] = None,
    notes: Optional[str] = None,
) -> None:
    """Render full command card with syntax highlighting and safety breakdown."""
    console.print()

    # Header with Summary & Risk Badge
    badge = get_risk_badge(report.level, report.score)
    header_table = Table.grid(expand=True)
    header_table.add_column(justify="left")
    header_table.add_column(justify="right")
    header_table.add_row(Text(summary or "Synthesized command", style="bold cyan"), badge)

    console.print(header_table)
    console.print()

    # Syntax highlighted command
    syntax = Syntax(command, "bash", theme="monokai", line_numbers=False, word_wrap=True)
    border_color = "red" if report.level in (RiskLevel.CRITICAL, RiskLevel.DANGEROUS) else "cyan" if report.level == RiskLevel.SAFE else "yellow"
    console.print(Panel(syntax, title="[bold]Command[/]", border_style=border_color, expand=True))

    # Safety Violations Warning Box
    if report.violations:
        console.print()
        violation_table = Table(title="[bold red]Safety Guardrail Analysis[/]", border_style="red", expand=True)
        violation_table.add_column("Severity", justify="center", style="bold", width=12)
        violation_table.add_column("Rule", style="cyan", width=22)
        violation_table.add_column("Details", style="white")

        for v in report.violations:
            sev_color = "red" if v.severity in (RiskLevel.CRITICAL, RiskLevel.DANGEROUS) else "yellow"
            violation_table.add_row(
                f"[{sev_color}]{v.severity.value}[/{sev_color}]",
                escape(v.rule_id),
                f"{escape(v.message)}\n[dim italic]{escape(v.rationale)}[/dim italic]",
            )
        console.print(violation_table)

    # Flag breakdown table
    if flags_breakdown:
        console.print()
        flag_table = Table(title="[bold blue]Flag & Parameter Breakdown[/]", border_style="blue", expand=True)
        flag_table.add_column("Flag / Token", style="bold green", width=20)
        flag_table.add_column("Function", style="white")
        for f in flags_breakdown:
            flag_table.add_row(escape(f.flag), escape(f.description))
        console.print(flag_table)

    # Notes or safety tip
    if notes:
        console.print()
        console.print(f"[dim]Tip: {escape(notes)}[/dim]")

    console.print()


def render_safety_report(report: RiskReport) -> None:
    """Render audit report for `shx check` command with escaped markup."""
    console.print()
    badge = get_risk_badge(report.level, report.score)

    console.print(f"[bold]Target Command:[/bold] [italic cyan]{escape(report.command)}[/italic cyan]")
    console.print("[bold]Risk Assessment:[/bold] ", end="")
    console.print(badge)
    console.print(f"[bold]AST Parsed Successfully:[/bold] {'[green]Yes[/green]' if report.ast_parsed else '[yellow]No (Fallback Shlex Used)[/yellow]'}")
    console.print(f"[bold]Execution Status:[/bold] {'[red]BLOCKED[/red]' if report.is_blocked else '[green]ALLOWED[/green]'}")

    if report.violations:
        console.print()
        table = Table(title="[bold]Detected Violations & Risky Patterns[/]", border_style="red", expand=True)
        table.add_column("Severity", justify="center", width=12)
        table.add_column("Rule ID", style="cyan", width=24)
        table.add_column("Description", style="white")

        for v in report.violations:
            sev_color = "red" if v.severity in (RiskLevel.CRITICAL, RiskLevel.DANGEROUS) else "yellow"
            table.add_row(
                f"[{sev_color}]{v.severity.value}[/{sev_color}]",
                escape(v.rule_id),
                f"{escape(v.message)}\n[dim]{escape(v.rationale)}[/dim]",
            )
        console.print(table)
    else:
        console.print("\n[green]No dangerous patterns detected. Command is safe to execute.[/green]")
    console.print()


def render_markdown_explanation(markdown_text: str) -> None:
    """Render rich markdown explanation panel."""
    console.print()
    md = Markdown(markdown_text)
    console.print(Panel(md, title="[bold cyan]Command & Flags Explanation[/bold cyan]", border_style="cyan", expand=True))
    console.print()


def render_simulation_report(report: SimulationReport) -> None:
    """Render Blast Radius dry-run simulation table and summary panel."""
    console.print()
    console.print(
        f"[bold magenta]▶ Blast Radius Dry-Run Simulation[/bold magenta] [dim]({escape(report.strategy)})[/dim]"
    )
    console.print(f"[bold]Target Command:[/bold] [italic cyan]{escape(report.command)}[/italic cyan]")

    if report.items:
        table = Table(
            title=f"[bold]Affected Items ({report.total_count} total)[/bold]",
            border_style="magenta",
            expand=True,
        )
        target_header = "Target Path" if report.target_category == "files" else "Process / PID"
        table.add_column(target_header, style="cyan", overflow="fold")
        table.add_column("Type", style="yellow", width=12)
        table.add_column("Size", justify="right", width=12)
        table.add_column("Status / Alert", justify="center", width=18)

        max_display = 15
        for item in report.items[:max_display]:
            if item.is_system:
                status_text = (
                    "[bold red]SYSTEM FILE[/bold red]"
                    if report.target_category == "files"
                    else "[bold red]SYSTEM PROCESS[/bold red]"
                )
            elif item.item_type == "missing":
                status_text = "[dim]Not Found[/dim]"
            else:
                status_text = "[green]Safe to Touch[/green]"

            size_str = format_size(item.size_bytes) if item.size_bytes > 0 else "-"
            table.add_row(
                escape(item.target),
                escape(item.item_type.capitalize()),
                size_str,
                status_text,
            )

        if len(report.items) > max_display:
            remaining = len(report.items) - max_display
            table.add_row(
                f"[dim]... and {remaining} more items[/dim]",
                "[dim]...[/dim]",
                "[dim]...[/dim]",
                "[dim]...[/dim]",
            )

        console.print(table)
    else:
        console.print("\n[green]✔ Blast radius is 0: No target files or processes match this command.[/green]")

    # Summary Panel
    summary_color = "red" if report.system_count > 0 else "green"
    summary_text = f"[bold]Blast Radius:[/bold] {escape(report.summary_message)}"
    if report.system_count > 0:
        summary_text += (
            f"\n[bold red]⚠ CAUTION: {report.system_count} critical system item(s) detected in blast radius![/bold red]"
        )

    console.print()
    console.print(Panel(summary_text, border_style=summary_color, expand=True))

    if report.error_message:
        console.print(f"[yellow]Notice: {escape(report.error_message)}[/yellow]")

    console.print()


def prompt_action(report: RiskReport) -> str:
    """Display interactive action prompt with safe default behavior and unambiguous hotkeys."""
    if report.is_blocked:
        console.print("[bold red]This command is BLOCKED by safety guardrails due to critical risks.[/bold red]")
        prompt_text = "[bold][S]imulate | [Al]ias | [C]opy to clipboard | [Ex]plain | [A]bort[/bold] (default: Abort): "
        allowed = {"s", "simulate", "sim", "al", "alias", "c", "copy", "ex", "explain", "x", "a", "abort", "q", ""}
        default_action = "a"
    elif report.level == RiskLevel.DANGEROUS:
        console.print("[bold yellow]WARNING: High-risk command detected. Please verify before running.[/bold yellow]")
        prompt_text = "[bold][E]xecute | [S]imulate | [Al]ias | [C]opy | [Ex]plain | [M]odify | [A]bort[/bold] (default: Abort): "
        allowed = {"e", "execute", "s", "simulate", "sim", "al", "alias", "c", "copy", "ex", "explain", "x", "m", "modify", "a", "abort", "q", ""}
        default_action = "a"
    else:
        prompt_text = "[bold][E]xecute | [S]imulate | [Al]ias | [C]opy | [Ex]plain | [M]odify | [A]bort[/bold] (default: Execute): "
        allowed = {"e", "execute", "s", "simulate", "sim", "al", "alias", "c", "copy", "ex", "explain", "x", "m", "modify", "a", "abort", "q", ""}
        default_action = "e"

    try:
        user_input = console.input(prompt_text).strip().lower()
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Aborted.[/dim]")
        return "a"

    if not user_input:
        return default_action

    if user_input not in allowed:
        return user_input

    return user_input


def render_secret_alert(secrets: List) -> None:
    """Render high-visibility warning card when credentials or high-entropy secrets are detected."""
    console.print()
    grid = Table.grid(expand=True)
    grid.add_column(style="bold yellow", width=28)
    grid.add_column(style="cyan")

    for s in secrets:
        grid.add_row(f"• {s.secret_type}:", s.masked_display)

    panel = Panel(
        grid,
        title="[bold red]🚨 High-Entropy Credential Detected in Command[/bold red]",
        border_style="red",
        expand=True,
    )
    console.print(panel)
    console.print()


def prompt_secret_action() -> str:
    """Prompt user for secret handling: Mask into env var, Block, or Ignore."""
    prompt_text = "[bold][M]ask into env var & run | [B]lock execution | [I]gnore & run[/bold] (default: Mask): "
    allowed = {"m", "mask", "b", "block", "i", "ignore", ""}
    try:
        user_input = console.input(prompt_text).strip().lower()
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Aborted.[/dim]")
        return "b"

    if not user_input or user_input in ("m", "mask"):
        return "m"
    if user_input in ("i", "ignore"):
        return "i"
    if user_input in allowed:
        return "b"
    return user_input

