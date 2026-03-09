from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from x_scraper.config import X_BROWSER_STATE_PATH

app = typer.Typer(
    name="x-scraper",
    help="Export X longform articles to PDF using a saved X session.",
    no_args_is_help=True,
)
console = Console()


@app.command("login")
def x_login() -> None:
    """Open a browser to log into X and save the session locally."""
    from x_scraper.x_scraper import save_login_session

    console.print("Opening browser for X login...")
    save_login_session()


@app.command("article-pdf")
def x_article_pdf(
    article_url: Annotated[str, typer.Argument(help="X article URL to export as PDF")],
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="PDF output path. Defaults to a filename derived from the article URL under out/.",
        ),
    ] = None,
) -> None:
    """Convert an X article page to PDF using the saved X session."""
    from x_scraper.x_scraper import x_article_to_pdf

    if not X_BROWSER_STATE_PATH.exists():
        console.print(
            "[red]X browser session not found.[/red] "
            "Run [bold]x-scraper login[/bold] first."
        )
        raise typer.Exit(1)

    console.print(f"Rendering X article to PDF: {article_url}")
    try:
        pdf_path = x_article_to_pdf(article_url=article_url, output_path=output)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    except Exception as exc:
        console.print(f"[red]Failed to render article PDF: {exc}[/red]")
        raise typer.Exit(1) from exc

    console.print(f"[green]Saved PDF:[/green] {pdf_path}")
