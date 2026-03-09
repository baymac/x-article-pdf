import re
from contextlib import contextmanager
from pathlib import Path
from typing import Generator
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext, Page, sync_playwright
from rich.console import Console

from x_scraper.config import (
    AUTH_DIR,
    BRAVE_PATH,
    OUT_DIR,
    PAGE_LOAD_TIMEOUT_MS,
    X_BROWSER_STATE_PATH,
    X_LOGIN_TIMEOUT_MS,
)

console = Console()


_ANTI_DETECT_ARGS = [
    "--disable-blink-features=AutomationControlled",
]


def save_login_session() -> None:
    """Open a visible browser for the user to log into X. Save session state."""
    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    profile_dir = str(AUTH_DIR / "x_profile")

    with sync_playwright() as p:
        # Use persistent context — real browser profile, no webdriver flag
        context = p.chromium.launch_persistent_context(
            profile_dir,
            headless=False,
            executable_path=BRAVE_PATH,
            args=_ANTI_DETECT_ARGS,
        )
        page = context.pages[0] if context.pages else context.new_page()

        page.goto("https://x.com/login", timeout=PAGE_LOAD_TIMEOUT_MS)
        console.print("[bold]Log into X/Twitter in the browser window.[/bold]")
        console.print("Waiting up to 2 minutes for login to complete...")

        try:
            page.wait_for_url(
                "**/home**",
                timeout=X_LOGIN_TIMEOUT_MS,
            )
        except Exception:
            console.print("[red]Timeout waiting for login. Try again.[/red]")
            context.close()
            return

        context.storage_state(path=str(X_BROWSER_STATE_PATH))
        console.print(
            f"[green]Session saved to {X_BROWSER_STATE_PATH}[/green]"
        )
        context.close()


@contextmanager
def x_browser(
    headless: bool = True,
) -> Generator[BrowserContext, None, None]:
    """Context manager that yields a browser context with saved X session."""
    if not X_BROWSER_STATE_PATH.exists():
        raise FileNotFoundError(
            f"X browser state not found at {X_BROWSER_STATE_PATH}. "
            "Run `x-scraper login` first."
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            executable_path=BRAVE_PATH,
            args=_ANTI_DETECT_ARGS,
        )
        context = browser.new_context(
            storage_state=str(X_BROWSER_STATE_PATH),
        )
        try:
            yield context
        finally:
            context.close()
            browser.close()


def _wait_for_article_content(page: Page) -> None:
    """Wait until the article body has rendered enough to print reliably."""
    selectors = [
        "article",
        "main article",
        '[data-testid="primaryColumn"] article',
        "main",
    ]
    last_error: Exception | None = None
    for selector in selectors:
        try:
            page.wait_for_selector(selector, timeout=5_000)
            return
        except Exception as exc:
            last_error = exc
    if last_error:
        raise last_error


def _prepare_media_for_print(page: Page) -> None:
    """Force lazy media to load and wait for printable assets."""
    page.evaluate(
        """
        () => {
            for (const img of document.images) {
                img.loading = "eager";
                img.decoding = "sync";
                img.fetchPriority = "high";
                if (img.dataset && img.dataset.src && !img.src) {
                    img.src = img.dataset.src;
                }
                if (img.dataset && img.dataset.imageUrl && !img.src) {
                    img.src = img.dataset.imageUrl;
                }
            }
        }
        """
    )

    page.evaluate(
        """
        async () => {
            const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
            const scrollRoot = document.scrollingElement || document.documentElement;
            const maxSteps = 20;

            for (let step = 0; step < maxSteps; step += 1) {
                const previousHeight = scrollRoot.scrollHeight;
                window.scrollTo(0, previousHeight);
                await delay(400);

                for (const img of document.images) {
                    if (img.loading !== "eager") {
                        img.loading = "eager";
                    }
                    img.scrollIntoView({ block: "center" });
                }

                await delay(400);
                if (scrollRoot.scrollHeight === previousHeight) {
                    break;
                }
            }

            window.scrollTo(0, 0);
            await delay(400);
        }
        """
    )

    try:
        page.wait_for_load_state("networkidle", timeout=15_000)
    except Exception:
        pass

    page.evaluate(
        """
        async () => {
            const imageTimeoutMs = 15000;
            const imagePromises = Array.from(document.images, (img) => {
                if (img.complete && img.naturalWidth > 0) {
                    return Promise.resolve();
                }

                return new Promise((resolve) => {
                    const done = () => resolve();
                    img.addEventListener("load", done, { once: true });
                    img.addEventListener("error", done, { once: true });
                    setTimeout(done, imageTimeoutMs);
                });
            });

            const backgroundNodes = Array.from(document.querySelectorAll("*")).filter(
                (node) => {
                    const value = window.getComputedStyle(node).backgroundImage;
                    return value && value !== "none";
                }
            );

            const backgroundPromises = backgroundNodes.flatMap((node) => {
                const value = window.getComputedStyle(node).backgroundImage;
                const matches = Array.from(
                    value.matchAll(/url\\((['"]?)(.*?)\\1\\)/g),
                    (match) => match[2]
                ).filter(Boolean);

                return matches.map(
                    (url) =>
                        new Promise((resolve) => {
                            const image = new Image();
                            image.onload = () => resolve();
                            image.onerror = () => resolve();
                            image.src = url;
                            setTimeout(resolve, imageTimeoutMs);
                        })
                );
            });

            await Promise.allSettled([...imagePromises, ...backgroundPromises]);
        }
        """
    )
    page.wait_for_timeout(1_000)


def _is_supported_x_article_url(article_url: str) -> bool:
    parsed = urlparse(article_url)
    if parsed.netloc not in {"x.com", "www.x.com"}:
        return False
    parts = [part for part in parsed.path.split("/") if part]
    return "articles" in parts or "article" in parts or "status" in parts


def _page_looks_like_x_article(page: Page) -> bool:
    """Heuristic to distinguish X longform/article content from a normal status page."""
    return bool(
        page.evaluate(
            """
            () => {
                const root =
                    document.querySelector("[data-testid='primaryColumn'] article") ||
                    document.querySelector("main article") ||
                    document.querySelector("article");
                if (!root) {
                    return false;
                }

                const text = (root.innerText || "").trim();
                const paragraphCount = root.querySelectorAll("p").length;
                const hasArticleLabel = Array.from(
                    document.querySelectorAll("span, div")
                ).some((node) => node.textContent?.trim() === "Article");

                return hasArticleLabel || text.length >= 1800 || paragraphCount >= 8;
            }
            """
        )
    )


def _extract_article_document(page: Page) -> str:
    """Build a standalone HTML document for printing the current X article."""
    payload = page.evaluate(
        """
        async () => {
            const candidates = Array.from(
                document.querySelectorAll(
                    [
                        "article",
                        "[data-testid='primaryColumn'] article",
                        "[data-testid='primaryColumn'] section",
                        "main article",
                        "main",
                    ].join(",")
                )
            )
                .filter((node) => node instanceof HTMLElement)
                .map((node) => {
                    const paragraphCount = node.querySelectorAll("p").length;
                    const imageCount = node.querySelectorAll("img").length;
                    const textLength = (node.innerText || "").trim().length;
                    const rect = node.getBoundingClientRect();
                    const area = Math.max(rect.width * rect.height, 0);
                    const score =
                        paragraphCount * 50 +
                        imageCount * 20 +
                        textLength +
                        Math.min(area / 100, 1000);
                    return { node, score };
                })
                .sort((left, right) => right.score - left.score);

            const root = candidates[0]?.node;
            if (!root) {
                throw new Error("Unable to locate X article content.");
            }

            const clone = root.cloneNode(true);
            const isArticleContentImage = (img) => {
                const src = img.currentSrc || img.getAttribute("src") || "";
                const alt = img.getAttribute("alt") || "";
                const rect = img.getBoundingClientRect();
                const withinTweetPhoto = !!img.closest("[data-testid='tweetPhoto']");
                const withinTweetText = !!img.closest("[data-testid='tweetText']");
                const isEmoji =
                    src.includes("/emoji/") ||
                    src.includes("abs-0.twimg.com") ||
                    withinTweetText ||
                    rect.width <= 24 ||
                    rect.height <= 24;
                const isAvatar =
                    src.includes("/profile_images/") ||
                    src.includes("_normal.") ||
                    (img.naturalWidth <= 64 && img.naturalHeight <= 64) ||
                    (rect.width <= 64 && rect.height <= 64);
                const isArticleCover = alt === "Article cover image";
                const isMediaCdnImage =
                    src.includes("pbs.twimg.com/media/") && img.naturalWidth >= 200;

                if (isEmoji || isAvatar) {
                    return false;
                }
                return withinTweetPhoto || isArticleCover || isMediaCdnImage;
            };
            const toDataUrl = async (url) => {
                try {
                    const response = await fetch(url, { credentials: "include" });
                    if (!response.ok) {
                        return null;
                    }
                    const blob = await response.blob();
                    return await new Promise((resolve) => {
                        const reader = new FileReader();
                        reader.onloadend = () => resolve(reader.result);
                        reader.onerror = () => resolve(null);
                        reader.readAsDataURL(blob);
                    });
                } catch {
                    return null;
                }
            };

            const originalImages = Array.from(root.querySelectorAll("img"));
            const clonedImages = Array.from(clone.querySelectorAll("img"));
            for (let index = 0; index < clonedImages.length; index += 1) {
                const original = originalImages[index];
                const cloned = clonedImages[index];
                if (!original || !isArticleContentImage(original)) {
                    cloned.remove();
                    continue;
                }
                const src =
                    original?.currentSrc ||
                    original?.getAttribute("src") ||
                    cloned.getAttribute("src") ||
                    "";

                if (!src) {
                    cloned.remove();
                    continue;
                }

                const inlined = await toDataUrl(src);
                cloned.setAttribute("src", inlined || src);
                cloned.removeAttribute("srcset");
                cloned.removeAttribute("sizes");
                cloned.removeAttribute("loading");
                cloned.removeAttribute("decoding");
                cloned.style.maxWidth = "100%";
                cloned.style.height = "auto";
                cloned.style.display = "block";
                cloned.style.margin = "1rem 0";
                cloned.style.breakInside = "avoid";
                cloned.style.pageBreakInside = "avoid";
            }

            const originalNodes = [root, ...root.querySelectorAll("*")];
            const clonedNodes = [clone, ...clone.querySelectorAll("*")];
            for (let index = 0; index < clonedNodes.length; index += 1) {
                const original = originalNodes[index];
                const cloned = clonedNodes[index];

                if (!original || !cloned) {
                    continue;
                }

                const computed = window.getComputedStyle(original);
                const background = computed.backgroundImage;
                if (background && background !== "none") {
                    const matches = Array.from(
                        background.matchAll(/url\\((['"]?)(.*?)\\1\\)/g),
                        (match) => match[2]
                    ).filter(Boolean);

                    let rewritten = background;
                    for (const url of matches) {
                        const inlined = await toDataUrl(url);
                        if (inlined) {
                            rewritten = rewritten.replace(url, inlined);
                        }
                    }
                    cloned.style.backgroundImage = rewritten;
                }
            }

            clone.querySelectorAll("script, style, button, nav, aside, svg").forEach((node) => {
                node.remove();
            });
            clone.querySelectorAll("[data-testid='UserAvatar-Container']").forEach((node) => {
                node.remove();
            });

            const title =
                document.querySelector("h1")?.textContent?.trim() ||
                root.querySelector("h1, h2")?.textContent?.trim() ||
                document.title ||
                "X Article";

            return {
                title,
                articleHtml: clone.outerHTML,
            };
        }
        """
    )

    title = payload["title"]
    article_html = payload["articleHtml"]
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>{title}</title>
    <style>
      :root {{
        color-scheme: light;
      }}
      * {{
        box-sizing: border-box;
      }}
      body {{
        margin: 0;
        background: #ffffff;
        color: #111111;
        font-family: Georgia, "Times New Roman", serif;
        line-height: 1.65;
      }}
      main {{
        width: min(760px, calc(100vw - 64px));
        margin: 0 auto;
        padding: 40px 0 56px;
      }}
      article, section, div {{
        background: transparent !important;
        color: inherit !important;
      }}
      h1, h2, h3 {{
        line-height: 1.2;
      }}
      p, li, blockquote {{
        font-size: 12pt;
      }}
      a {{
        color: inherit;
        text-decoration: none;
      }}
      img {{
        max-width: 100% !important;
        height: auto !important;
        break-inside: avoid !important;
        page-break-inside: avoid !important;
      }}
      figure {{
        margin: 1.25rem 0;
      }}
      @page {{
        size: A4;
        margin: 0.5in;
      }}
    </style>
  </head>
  <body>
    <main>
      {article_html}
    </main>
  </body>
</html>
"""


def _sanitize_filename(value: str) -> str:
    normalized = re.sub(r"\s+", "-", value.strip().lower())
    sanitized = re.sub(r"[^a-z0-9._-]", "", normalized).strip("._-")
    return sanitized or "x-article"


def _default_article_pdf_path(article_url: str) -> Path:
    parsed = urlparse(article_url)
    parts = [part for part in parsed.path.split("/") if part]
    stem = "-".join(parts[-2:]) if parts else "x-article"
    return OUT_DIR / f"{_sanitize_filename(stem)}.pdf"


def x_article_to_pdf(
    article_url: str,
    output_path: str | Path | None = None,
) -> Path:
    """Render an X article page to PDF using the saved X session."""
    if not _is_supported_x_article_url(article_url):
        raise ValueError(
            "Only X article URLs are supported. Use a URL like https://x.com/i/articles/..., https://x.com/<handle>/article/..., or an X status URL that renders longform article content."
        )

    destination = Path(output_path) if output_path else _default_article_pdf_path(article_url)
    destination = destination.expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    with x_browser(headless=True) as context:
        page = context.new_page()
        print_page = context.new_page()
        try:
            page.goto(
                article_url,
                timeout=PAGE_LOAD_TIMEOUT_MS,
                wait_until="domcontentloaded",
            )
            page.wait_for_timeout(2_000)

            if "/login" in page.url or "/i/flow/login" in page.url:
                raise RuntimeError(
                    "X session expired. Run `x-scraper login` to re-authenticate."
                )

            _wait_for_article_content(page)
            if not _page_looks_like_x_article(page):
                raise ValueError(
                    "This X URL does not appear to be a longform article page."
                )
            _prepare_media_for_print(page)

            print_page.set_content(
                _extract_article_document(page),
                wait_until="load",
            )
            print_page.emulate_media(media="screen")
            print_page.pdf(
                path=str(destination),
                format="A4",
                print_background=True,
                margin={
                    "top": "0.5in",
                    "right": "0.5in",
                    "bottom": "0.5in",
                    "left": "0.5in",
                },
            )
        finally:
            print_page.close()
            page.close()

    return destination
