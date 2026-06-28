#!/usr/bin/env python3
"""Log in to Tokopedia with Chromium headless and persist the browser session."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import time
from urllib.parse import quote, urljoin
from getpass import getpass
from pathlib import Path

from playwright.async_api import Browser, Error, Locator, Page, TimeoutError, async_playwright


LOGIN_URL = "https://www.tokopedia.com/login"
LOGOUT_URLS = [
    "https://www.tokopedia.com/logout",
    "https://www.tokopedia.com/accounts/logout",
]
DEFAULT_STATE_PATH = "output/tokopedia-state.json"
DEFAULT_COOKIES_PATH = "output/tokopedia-cookies.json"
DEFAULT_QR_PATH = "output/tokopedia-qr.png"
DEFAULT_CLI_QR_WIDTH = 64
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Log in to Tokopedia using Chromium and save Playwright storage state."
    )
    parser.add_argument(
        "--identifier",
        default=os.getenv("TOKOPEDIA_IDENTIFIER"),
        help="Tokopedia email or phone number. Defaults to TOKOPEDIA_IDENTIFIER.",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("TOKOPEDIA_PASSWORD"),
        help="Tokopedia password. Defaults to TOKOPEDIA_PASSWORD.",
    )
    parser.add_argument(
        "--otp",
        default=os.getenv("TOKOPEDIA_OTP"),
        help="One-time code if Tokopedia asks for it. Defaults to TOKOPEDIA_OTP.",
    )
    parser.add_argument(
        "--qr",
        action="store_true",
        help="Use Tokopedia QR login instead of email/phone login.",
    )
    parser.add_argument(
        "--print-qr-url",
        action="store_true",
        help=(
            "Print the QR image URL/data URL so it can be copied from a VM "
            "without opening a browser."
        ),
    )
    parser.add_argument(
        "--print-login-url",
        action="store_true",
        help="Print the current Tokopedia login page URL after the login page opens.",
    )
    parser.add_argument(
        "--qr-path",
        default=os.getenv("TOKOPEDIA_QR_PATH", DEFAULT_QR_PATH),
        help=f"Where to save the QR screenshot. Defaults to {DEFAULT_QR_PATH}.",
    )
    parser.add_argument(
        "--no-cli-qr",
        action="store_true",
        help="Do not print the saved QR image in the terminal.",
    )
    parser.add_argument(
        "--cli-qr-width",
        type=int,
        default=int(os.getenv("TOKOPEDIA_CLI_QR_WIDTH", str(DEFAULT_CLI_QR_WIDTH))),
        help=f"Terminal QR width in character cells. Defaults to {DEFAULT_CLI_QR_WIDTH}.",
    )
    parser.add_argument(
        "--state",
        default=os.getenv("TOKOPEDIA_STORAGE_STATE", DEFAULT_STATE_PATH),
        help=f"Path for saved storage state. Defaults to {DEFAULT_STATE_PATH}.",
    )
    parser.add_argument(
        "--cookies",
        default=os.getenv("TOKOPEDIA_COOKIES_PATH", DEFAULT_COOKIES_PATH),
        help=f"Path for saved cookies JSON. Defaults to {DEFAULT_COOKIES_PATH}.",
    )
    parser.add_argument(
        "--logout",
        action="store_true",
        help="Log out the saved Tokopedia session and remove local state/cookie files.",
    )
    parser.add_argument(
        "--keep-files",
        action="store_true",
        help="With --logout, keep local state/cookie files after the remote logout attempt.",
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Run with a visible browser. Useful when Tokopedia requires CAPTCHA.",
    )
    parser.add_argument(
        "--allow-http2",
        action="store_true",
        help="Do not pass Chromium's --disable-http2 workaround.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=int(os.getenv("TOKOPEDIA_TIMEOUT_MS", "30000")),
        help="Default Playwright timeout in milliseconds.",
    )
    parser.add_argument(
        "--login-timeout",
        type=int,
        default=int(os.getenv("TOKOPEDIA_LOGIN_TIMEOUT_MS", "120000")),
        help="How long to wait for login completion in milliseconds.",
    )
    return parser.parse_args()


def chromium_args(args: argparse.Namespace) -> list[str]:
    launch_args = [
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
    ]
    if not args.allow_http2:
        launch_args.append("--disable-http2")
    return launch_args


def print_qr_to_terminal(path: Path, max_width: int = DEFAULT_CLI_QR_WIDTH) -> None:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError(
            "Printing QR to the CLI requires Pillow. Run: python -m pip install -r requirements.txt"
        ) from exc

    image = Image.open(path).convert("L")
    mask = image.point(lambda pixel: 0 if pixel > 245 else 255, mode="1")
    box = mask.getbbox()
    if box:
        image = image.crop(box)

    if image.width > max_width:
        height = max(1, round(image.height * max_width / image.width))
        image = image.resize((max_width, height), Image.Resampling.NEAREST)

    image = ImageOps.expand(image, border=4, fill=255)
    pixels = image.point(lambda pixel: 0 if pixel < 160 else 255, mode="1")

    print()
    print("Scan this QR with the Tokopedia mobile app:")
    for y in range(0, pixels.height, 2):
        row = []
        for x in range(pixels.width):
            top_dark = pixels.getpixel((x, y)) == 0
            bottom_dark = y + 1 < pixels.height and pixels.getpixel((x, y + 1)) == 0
            if top_dark and bottom_dark:
                row.append("█")
            elif top_dark:
                row.append("▀")
            elif bottom_dark:
                row.append("▄")
            else:
                row.append(" ")
        print("".join(row))
    print()


def image_path_to_data_url(path: Path) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


async def first_visible(page: Page, selectors: list[str], timeout: int = 3000):
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            await locator.wait_for(state="visible", timeout=timeout)
            return locator
        except TimeoutError:
            continue
    return None


async def click_first(page: Page, selectors: list[str], timeout: int = 2500) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            await locator.wait_for(state="visible", timeout=timeout)
            await locator.click()
            return True
        except (TimeoutError, Error):
            continue
    return False


async def goto_login(page: Page) -> None:
    errors = []
    attempts = [
        ("domcontentloaded", LOGIN_URL),
        ("commit", LOGIN_URL),
    ]

    for wait_until, url in attempts:
        try:
            await page.goto(url, wait_until=wait_until)
            return
        except Error as exc:
            errors.append(str(exc).splitlines()[0])
            await page.wait_for_timeout(1500)

    joined_errors = "; ".join(errors)
    raise RuntimeError(
        "Could not open Tokopedia login. Chromium reported: "
        f"{joined_errors}. If this is still ERR_HTTP2_PROTOCOL_ERROR, try "
        "re-running with --headful or update Playwright Chromium with "
        "`python -m playwright install chromium`."
    )


async def fill_identifier(page: Page, identifier: str) -> None:
    identifier_input = await first_visible(
        page,
        [
            "input[name='login']",
            "input[name='email']",
            "input[type='email']",
            "input[type='tel']",
            "input[placeholder*='email' i]",
            "input[placeholder*='nomor' i]",
            "input[placeholder*='ponsel' i]",
            "input[placeholder*='phone' i]",
        ],
    )
    if identifier_input is None:
        raise RuntimeError("Could not find Tokopedia email/phone input.")

    await identifier_input.fill(identifier)
    await click_first(
        page,
        [
            "button:has-text('Selanjutnya')",
            "button:has-text('Lanjut')",
            "button:has-text('Masuk')",
            "button[type='submit']",
        ],
    )


async def fill_password_if_present(page: Page, password: str | None) -> None:
    password_input = await first_visible(
        page,
        [
            "input[name='password']",
            "input[type='password']",
            "input[placeholder*='password' i]",
            "input[placeholder*='kata sandi' i]",
        ],
        timeout=8000,
    )
    if password_input is None:
        return

    if not password:
        password = getpass("Tokopedia password: ")
    await password_input.fill(password)
    await click_first(
        page,
        [
            "button:has-text('Masuk')",
            "button:has-text('Login')",
            "button[type='submit']",
        ],
    )


async def fill_otp_if_present(page: Page, otp: str | None) -> None:
    otp_input = await first_visible(
        page,
        [
            "input[name*='otp' i]",
            "input[name*='code' i]",
            "input[inputmode='numeric']",
            "input[autocomplete='one-time-code']",
            "input[placeholder*='kode' i]",
            "input[placeholder*='code' i]",
        ],
        timeout=10000,
    )
    if otp_input is None:
        return

    if not otp:
        otp = input("Tokopedia OTP/code: ").strip()
    await otp_input.fill(otp)
    await click_first(
        page,
        [
            "button:has-text('Verifikasi')",
            "button:has-text('Konfirmasi')",
            "button:has-text('Lanjut')",
            "button[type='submit']",
        ],
    )


async def wait_until_logged_in(page: Page, timeout_ms: int) -> None:
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if "/login" not in page.url.lower():
            return
        await page.wait_for_timeout(500)

    current_url = page.url.lower()
    if "/login" not in current_url:
        return

    challenge = await first_visible(
        page,
        [
            "iframe[src*='captcha' i]",
            "text=/captcha/i",
            "text=/verifikasi keamanan/i",
            "text=/security verification/i",
        ],
        timeout=1500,
    )
    if challenge is not None:
        raise RuntimeError(
            "Tokopedia is showing a CAPTCHA or security check. Re-run with --headful "
            "to complete that step manually, then save the session."
        )

    raise RuntimeError(
        "Login did not finish before the timeout. Check credentials, OTP, or page changes."
    )


async def open_qr_login(page: Page) -> None:
    await click_first(
        page,
        [
            "button:has-text('Kode QR')",
            "button:has-text('QR Code')",
            "button:has-text('QR')",
            "a:has-text('Kode QR')",
            "a:has-text('QR Code')",
            "a:has-text('QR')",
            "text=/masuk.*qr/i",
            "text=/scan.*qr/i",
        ],
        timeout=4000,
    )


async def find_qr_locator(page: Page) -> Locator | None:
    selectors = [
        "img[alt*='qr' i]",
        "img[src*='qr' i]",
        "canvas",
        "svg",
        "[data-testid*='qr' i]",
        "[class*='qr' i]",
    ]
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            await locator.wait_for(state="visible", timeout=3000)
            box = await locator.bounding_box()
            if box and box["width"] >= 100 and box["height"] >= 100:
                return locator
        except (TimeoutError, Error):
            continue
    return None


async def extract_qr_url(page: Page, qr: Locator | None) -> str | None:
    if qr is None:
        return None

    try:
        tag_name = await qr.evaluate("element => element.tagName.toLowerCase()")
        if tag_name == "img":
            src = await qr.get_attribute("src")
            if src:
                return urljoin(page.url, src)
        if tag_name == "canvas":
            return await qr.evaluate("element => element.toDataURL('image/png')")
        if tag_name == "svg":
            svg = await qr.evaluate("element => element.outerHTML")
            return "data:image/svg+xml;charset=utf-8," + quote(svg)
    except Error:
        return None
    return None


async def save_qr_screenshot(page: Page, qr_path: str) -> Path:
    path = Path(qr_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    qr = await find_qr_locator(page)
    if qr is not None:
        await qr.screenshot(path=str(path))
        return path

    await page.screenshot(path=str(path), full_page=True)
    return path


async def login_with_qr(
    page: Page,
    qr_path: str,
    login_timeout_ms: int,
    print_cli_qr: bool,
    print_qr_url: bool,
    print_login_url: bool,
    cli_qr_width: int,
) -> Path:
    await open_qr_login(page)
    qr = await find_qr_locator(page)
    saved_qr_path = await save_qr_screenshot(page, qr_path)
    print(f"QR screenshot saved to {saved_qr_path}")
    if print_login_url:
        print("Login page URL:")
        print(page.url)
    if print_qr_url:
        qr_url = await extract_qr_url(page, qr)
        if not qr_url or qr_url.startswith("blob:"):
            qr_url = image_path_to_data_url(saved_qr_path)
        if qr_url:
            print("QR URL/data URL:")
            print(qr_url)
        else:
            print("QR URL/data URL was not available; use the saved screenshot instead.")
    if print_cli_qr:
        print_qr_to_terminal(saved_qr_path, max_width=cli_qr_width)
    print("Scan it with the Tokopedia mobile app, then approve the login request.")
    await wait_until_logged_in(page, login_timeout_ms)
    return saved_qr_path


async def save_cookies(context, cookies_path: str) -> Path:
    path = Path(cookies_path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    cookies = await context.cookies()
    path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
    return path


async def logout(args: argparse.Namespace) -> tuple[bool, list[Path]]:
    state_path = Path(args.state).expanduser().resolve()
    cookies_path = Path(args.cookies).expanduser().resolve()
    removed_paths: list[Path] = []
    remote_attempted = False

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(
            headless=not args.headful and env_bool("TOKOPEDIA_HEADLESS", True),
            args=chromium_args(args),
        )
        try:
            context_kwargs = {
                "locale": "id-ID",
                "timezone_id": "Asia/Jakarta",
                "user_agent": DEFAULT_USER_AGENT,
                "viewport": {"width": 1366, "height": 768},
            }
            if state_path.exists():
                context_kwargs["storage_state"] = str(state_path)
            context = await browser.new_context(**context_kwargs)
            context.set_default_timeout(args.timeout)
            page = await context.new_page()
            for url in LOGOUT_URLS:
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=args.timeout)
                    await page.wait_for_timeout(2000)
                    remote_attempted = True
                    break
                except Error:
                    continue
            await context.clear_cookies()
        finally:
            await browser.close()

    if not args.keep_files:
        for path in [state_path, cookies_path]:
            if path.exists():
                path.unlink()
                removed_paths.append(path)

    return remote_attempted, removed_paths


async def login(args: argparse.Namespace) -> tuple[Path, Path]:
    if not args.qr and not args.identifier:
        raise RuntimeError(
            "Missing login identifier. Pass --identifier, set TOKOPEDIA_IDENTIFIER, "
            "or use --qr."
        )

    state_path = Path(args.state).expanduser().resolve()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    cookies_path = Path(args.cookies).expanduser().resolve()

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(
            headless=not args.headful and env_bool("TOKOPEDIA_HEADLESS", True),
            args=chromium_args(args),
        )
        try:
            context = await browser.new_context(
                locale="id-ID",
                timezone_id="Asia/Jakarta",
                user_agent=DEFAULT_USER_AGENT,
                viewport={"width": 1366, "height": 768},
            )
            context.set_default_timeout(args.timeout)
            page = await context.new_page()

            await goto_login(page)
            if args.qr:
                await login_with_qr(
                    page,
                    args.qr_path,
                    args.login_timeout,
                    print_cli_qr=not args.no_cli_qr,
                    print_qr_url=args.print_qr_url,
                    print_login_url=args.print_login_url or args.headful,
                    cli_qr_width=args.cli_qr_width,
                )
            else:
                if args.print_login_url or args.headful:
                    print("Login page URL:")
                    print(page.url)
                await fill_identifier(page, args.identifier)
                await fill_password_if_present(page, args.password)
                await fill_otp_if_present(page, args.otp)
                await wait_until_logged_in(page, args.login_timeout)

            await context.storage_state(path=str(state_path))
            cookies_path = await save_cookies(context, args.cookies)
        finally:
            await browser.close()
        return state_path, cookies_path


def main() -> int:
    args = parse_args()
    if args.cli_qr_width < 48:
        print("--cli-qr-width must be at least 48 for a scannable QR.", file=sys.stderr)
        return 2
    if args.logout:
        try:
            remote_attempted, removed_paths = asyncio.run(logout(args))
        except KeyboardInterrupt:
            print("Interrupted.", file=sys.stderr)
            return 130
        except Exception as exc:
            print(f"Logout failed: {exc}", file=sys.stderr)
            return 1

        if remote_attempted:
            print("Tokopedia remote logout was requested.")
        else:
            print("Tokopedia remote logout URL could not be reached; local cleanup continued.")
        if args.keep_files:
            print("Kept local Tokopedia state/cookie files.")
        elif removed_paths:
            for path in removed_paths:
                print(f"Removed {path}")
        else:
            print("No local Tokopedia state/cookie files to remove.")
        return 0

    try:
        state_path, cookies_path = asyncio.run(login(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Login failed: {exc}", file=sys.stderr)
        return 1

    print(f"Tokopedia session saved to {state_path}")
    print(f"Tokopedia cookies saved to {cookies_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
