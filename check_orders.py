#!/usr/bin/env python3
"""Capture Tokopedia order API responses with a saved Playwright session."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

from playwright.async_api import Error, Page, Response, async_playwright

from login_tokopedia import DEFAULT_STATE_PATH, DEFAULT_USER_AGENT, chromium_args


ORDER_URLS = [
    "https://www.tokopedia.com/order-list",
    "https://www.tokopedia.com/order-list/active",
    "https://www.tokopedia.com/order-list/completed",
    "https://www.tokopedia.com/transactions",
]
DEFAULT_OUTPUT_PATH = "output/tokopedia-orders.json"
DEFAULT_SCREENSHOT_PATH = "output/tokopedia-orders.png"
DEFAULT_API_DUMP_PATH = "output/tokopedia-order-api.json"
DEFAULT_NETWORK_LOG_PATH = "output/tokopedia-network-log.json"
DEFAULT_SIMPLE_OUTPUT_PATH = "output/tokopedia-orders-simple.json"
DEFAULT_REPORT_OUTPUT_PATH = "output/tokopedia-orders-report.md"
DEFAULT_MESSAGE_OUTPUT_PATH = "output/tokopedia-orders-message.txt"
ORDER_WAIT_MS = 45000
LOGISTIC_TRACKING_QUERY = """
query logisticTracking($input: MpLogisticTrackingInputParams!) {
  logistic_tracking(input: $input) {
    message_error
    status
    data {
      tracking_page_flow
      track_order {
        change
        status
        no_history
        has_livemap
        current_station {
          status_l1
          status_l2
          tracking_description
          latitude
          longitude
          icon_identifier
          status_color
        }
        map_route_raw
        next_station_eta {
          eta_formatted_date
        }
        track_history {
          date_time
          date
          time
          city
          status
          partner_name
          proof {
            image_id
            copy_writing_disclaimer
          }
        }
        grouped_track_history {
          status_title
          icon_identifier
          track_history {
            is_current_station
            date_time
            date
            status
            status_title
            city
            time
            partner_name
            proof {
              image_id
              image_ids
              copy_writing_disclaimer
            }
          }
        }
        receiver_name
        order_status
        detail {
          courier_name
          shipper_image_url
          shipper_city
          shipper_product_service_code
          shipper_name
          receiver_city
          receiver_name
          send_date_time
          send_date
          send_time
          service_code
          tracking_url
          eta {
            is_updated
            user_info
            user_updated_info
            eta_min
            eta_max
          }
        }
        shipping_ref_num
        invalid
      }
      page {
        additional_info {
          title
          notes
          url_detail
          url_text
        }
      }
      last_driver {
        photo
        name
        phone
        license_number
        is_changed
        has_whatsapp
      }
      tipping {
        status
        status_title
        status_subtitle
      }
    }
  }
}
"""
API_URL_HINTS = (
    "order",
    "orders",
    "transaction",
    "transactions",
    "purchase",
    "purchases",
    "invoice",
    "graphql",
    "gql",
)
ORDER_KEY_HINTS = (
    "invoice",
    "order",
    "orderid",
    "order_id",
    "transaction",
    "transactionid",
    "transaction_id",
    "purchase",
    "shipment",
    "shipping",
    "payment",
    "product",
    "shop",
    "seller",
    "status",
)
COMPLETED_STATUS_HINTS = {
    "berhasil",
    "completed",
    "selesai",
    "dibatalkan",
    "canceled",
    "cancelled",
    "batal",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check Tokopedia orders using an existing Playwright storage state."
    )
    parser.add_argument(
        "--state",
        default=DEFAULT_STATE_PATH,
        help=f"Playwright storage state path. Defaults to {DEFAULT_STATE_PATH}.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        help=f"Where to save parsed API summary. Defaults to {DEFAULT_OUTPUT_PATH}.",
    )
    parser.add_argument(
        "--api-dump",
        default=DEFAULT_API_DUMP_PATH,
        help=f"Where to save matched raw API payloads. Defaults to {DEFAULT_API_DUMP_PATH}.",
    )
    parser.add_argument(
        "--network-log",
        default=DEFAULT_NETWORK_LOG_PATH,
        help=f"Where to save fetch/xhr request metadata. Defaults to {DEFAULT_NETWORK_LOG_PATH}.",
    )
    parser.add_argument(
        "--simple-output",
        default=DEFAULT_SIMPLE_OUTPUT_PATH,
        help=f"Where to save simplified orders JSON. Defaults to {DEFAULT_SIMPLE_OUTPUT_PATH}.",
    )
    parser.add_argument(
        "--report-output",
        default=DEFAULT_REPORT_OUTPUT_PATH,
        help=f"Where to save active orders report. Defaults to {DEFAULT_REPORT_OUTPUT_PATH}.",
    )
    parser.add_argument(
        "--message-output",
        default=DEFAULT_MESSAGE_OUTPUT_PATH,
        help=f"Where to save WhatsApp-ready order message text. Defaults to {DEFAULT_MESSAGE_OUTPUT_PATH}.",
    )
    parser.add_argument(
        "--print-report",
        action="store_true",
        help=(
            "Print only the active orders report. Uses existing output files "
            "unless --refresh is passed or no local output exists."
        ),
    )
    parser.add_argument(
        "--print-message",
        action="store_true",
        help=(
            "Print only WhatsApp-ready order message text. Uses existing output "
            "files unless --refresh is passed or no local output exists."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Force a fresh Tokopedia API request even when the report file already exists.",
    )
    parser.add_argument(
        "--all-orders",
        action="store_true",
        help="Include completed, canceled, and inactive orders in the simplified output.",
    )
    parser.add_argument(
        "--date-from",
        help="Filter order creation/payment date from this value, for example 2026-06-01.",
    )
    parser.add_argument(
        "--date-to",
        help="Filter order creation/payment date through this value, for example 2026-06-28.",
    )
    parser.add_argument(
        "--page-limit",
        type=int,
        default=10,
        help="Order history page size for direct API replay. Defaults to 10.",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=20,
        help="Maximum order history pages to replay when date filters or --all-orders are used.",
    )
    parser.add_argument(
        "--screenshot",
        default=DEFAULT_SCREENSHOT_PATH,
        help=f"Where to save a page screenshot. Defaults to {DEFAULT_SCREENSHOT_PATH}.",
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Run with a visible browser.",
    )
    parser.add_argument(
        "--allow-http2",
        action="store_true",
        help="Do not pass Chromium's --disable-http2 workaround.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=45000,
        help="Default Playwright timeout in milliseconds.",
    )
    return parser.parse_args()


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_key(value: object) -> str:
    return re.sub(r"[^a-z0-9_]", "", str(value).lower())


def url_looks_relevant(url: str) -> bool:
    lowered = url.lower()
    return any(hint in lowered for hint in API_URL_HINTS)


def payload_looks_relevant(value: object, depth: int = 0) -> bool:
    if depth > 8:
        return False
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = normalize_key(key)
            if any(hint in normalized for hint in ORDER_KEY_HINTS):
                return True
            if payload_looks_relevant(nested, depth + 1):
                return True
    elif isinstance(value, list):
        return any(payload_looks_relevant(item, depth + 1) for item in value[:50])
    elif isinstance(value, str):
        lowered = value.lower()
        return "invoice" in lowered or "pesanan" in lowered or "transaksi" in lowered
    return False


async def goto_first_available(page: Page) -> str:
    errors = []
    for url in ORDER_URLS:
        try:
            await page.goto(url, wait_until="domcontentloaded")
            await page.wait_for_timeout(4000)
            if "/login" not in page.url.lower():
                return page.url
            errors.append(f"{url}: redirected to login")
        except Error as exc:
            errors.append(f"{url}: {str(exc).splitlines()[0]}")

    raise RuntimeError("Could not open Tokopedia orders. " + "; ".join(errors))


async def wait_for_api_capture(page: Page, captured: list[dict]) -> str:
    deadline = asyncio.get_running_loop().time() + ORDER_WAIT_MS / 1000
    clicked_reload = False

    while asyncio.get_running_loop().time() < deadline:
        if captured:
            return "api_loaded"

        try:
            page_text = normalize_text(await page.locator("body").inner_text(timeout=5000))
        except Error:
            await page.wait_for_timeout(1000)
            continue

        lowered = page_text.lower()

        if "maaf, permintaan anda tidak dapat diproses" in lowered:
            if not clicked_reload:
                clicked_reload = await click_reload(page)
                if clicked_reload:
                    await page.wait_for_timeout(5000)
                    continue
            return "error"

        if "oops, ada kendala" in lowered:
            if not clicked_reload:
                clicked_reload = await click_reload(page)
                if clicked_reload:
                    await page.wait_for_timeout(5000)
                    continue
            return "error"

        if "belum ada transaksi" in lowered or "tidak ada transaksi" in lowered:
            return "empty"

        await page.wait_for_timeout(2000)

    if captured:
        return "api_loaded"
    return "timeout"


async def click_reload(page: Page) -> bool:
    for selector in [
        "button:has-text('Muat Ulang')",
        "button:has-text('Coba Lagi')",
        "text=/muat ulang/i",
        "text=/coba lagi/i",
    ]:
        try:
            locator = page.locator(selector).first
            await locator.wait_for(state="visible", timeout=1500)
            await locator.click()
            return True
        except Error:
            continue
    return False


def compact_payload(value: object, max_chars: int = 1200) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= max_chars else text[:max_chars] + "..."


def compact_text(value: str | None, max_chars: int = 2000) -> str | None:
    if value is None or len(value) <= max_chars:
        return value
    return value[:max_chars] + "..."


def parse_json_value(value: object, fallback: object) -> object:
    if not isinstance(value, str) or not value:
        return fallback
    try:
        return json.loads(value)
    except ValueError:
        return fallback


def find_order_objects(value: object, depth: int = 0) -> list[dict]:
    if depth > 10:
        return []

    matches = []
    if isinstance(value, dict):
        keys = {normalize_key(key) for key in value}
        score = sum(
            1
            for hint in ORDER_KEY_HINTS
            if any(hint in key for key in keys)
        )
        if score >= 2:
            matches.append(value)
        for nested in value.values():
            matches.extend(find_order_objects(nested, depth + 1))
    elif isinstance(value, list):
        for item in value[:100]:
            matches.extend(find_order_objects(item, depth + 1))

    return matches


def summarize_api_payloads(captured: list[dict]) -> list[dict]:
    summaries = []
    seen = set()

    for item in captured:
        payload = item["payload"]
        objects = find_order_objects(payload)
        if not objects:
            objects = [payload]

        for obj in objects[:20]:
            preview = compact_payload(obj)
            key = (item["url"], preview)
            if key in seen:
                continue
            seen.add(key)
            summaries.append(
                {
                    "source_url": item["url"],
                    "status": item["status"],
                    "preview": preview,
                }
            )

    return summaries


def extract_uoh_orders(captured: list[dict]) -> list[dict]:
    orders = []
    seen = set()
    for item in captured:
        payload = item.get("payload")
        batches = payload if isinstance(payload, list) else [payload]
        for batch in batches:
            if not isinstance(batch, dict):
                continue
            batch_orders = (
                batch.get("data", {})
                .get("uohOrders", {})
                .get("orders", [])
            )
            for order in batch_orders:
                order_id = order.get("verticalID") or order.get("orderUUID")
                if order_id and order_id not in seen:
                    seen.add(order_id)
                    orders.append(order)
    return orders


def has_tracking_action(order: dict) -> bool:
    buttons = order.get("metadata", {}).get("buttons") or []
    return any(
        "lacak" in str(button.get("Label", "")).lower()
        or button.get("actionType") == "gql-mp-track"
        for button in buttons
        if isinstance(button, dict)
    )


def is_active_order(order: dict) -> bool:
    metadata = order.get("metadata") or {}
    status_values = [
        order.get("status"),
        order.get("verticalStatus"),
        (metadata.get("status") or {}).get("label"),
    ]
    normalized = {
        str(value).strip().lower()
        for value in status_values
        if value is not None and str(value).strip()
    }
    return not any(value in COMPLETED_STATUS_HINTS for value in normalized)


def is_active_simple_order(order: dict) -> bool:
    status_pesanan = order.get("status_pesanan") or {}
    status_values = [
        status_pesanan.get("label"),
        status_pesanan.get("vertical_status"),
        status_pesanan.get("display"),
    ]
    normalized = {
        str(value).strip().lower()
        for value in status_values
        if value is not None and str(value).strip()
    }
    return not any(value in COMPLETED_STATUS_HINTS for value in normalized)


def filter_cached_simple_orders(simple_orders: list[dict], include_completed: bool) -> list[dict]:
    if include_completed:
        return simple_orders
    return [order for order in simple_orders if is_active_simple_order(order)]


def format_product(product: dict, fallback_title: str | None = None) -> dict:
    return {
        "nama_produk": product.get("product_name") or fallback_title or "",
        "harga": product.get("product_price"),
        "harga_asli": product.get("original_price"),
        "quantity": product.get("quantity"),
        "product_id": product.get("product_id_str") or product.get("product_id"),
    }


def summarize_tracking_payload(payload: dict | None, error: str | None = None) -> dict:
    if not payload:
        return {
            "available": False,
            "error": error,
        }

    logistic = payload.get("data", {}).get("logistic_tracking", {})
    data = logistic.get("data") or {}
    track_order = data.get("track_order") or {}
    detail = track_order.get("detail") or {}
    current = track_order.get("current_station") or {}
    grouped_history = []
    for group in track_order.get("grouped_track_history") or []:
        grouped_history.append(
            {
                "judul": group.get("status_title"),
                "history": [
                    {
                        "status": item.get("status"),
                        "status_title": item.get("status_title"),
                        "tanggal": item.get("date"),
                        "waktu": item.get("time"),
                        "date_time": item.get("date_time"),
                        "kota": item.get("city"),
                        "kurir": item.get("partner_name"),
                        "is_current": item.get("is_current_station"),
                    }
                    for item in group.get("track_history") or []
                ],
            }
        )

    history = [
        {
            "status": item.get("status"),
            "tanggal": item.get("date"),
            "waktu": item.get("time"),
            "date_time": item.get("date_time"),
            "kota": item.get("city"),
            "kurir": item.get("partner_name"),
        }
        for item in track_order.get("track_history") or []
    ]

    return {
        "available": True,
        "status_api": logistic.get("status"),
        "message_error": logistic.get("message_error"),
        "current_status": current.get("status_l1") or track_order.get("status"),
        "current_status_detail": current.get("status_l2"),
        "description": current.get("tracking_description"),
        "order_status": track_order.get("order_status"),
        "awb": track_order.get("shipping_ref_num"),
        "kurir": detail.get("courier_name"),
        "service": detail.get("service_code"),
        "tracking_url": detail.get("tracking_url"),
        "eta": detail.get("eta"),
        "next_eta": (track_order.get("next_station_eta") or {}).get("eta_formatted_date"),
        "receiver_name": track_order.get("receiver_name") or detail.get("receiver_name"),
        "driver": data.get("last_driver"),
        "history_terakhir": history[0] if history else None,
        "grouped_history_terakhir": grouped_history[0] if grouped_history else None,
    }


def format_eta(tracking: dict) -> str:
    eta = tracking.get("eta")
    if isinstance(eta, dict):
        user_info = eta.get("user_info") or eta.get("user_updated_info")
        if user_info:
            return str(user_info)

        eta_min = eta.get("eta_min")
        eta_max = eta.get("eta_max")
        if eta_min and eta_max and eta_min != eta_max:
            return f"{eta_min} - {eta_max}"
        if eta_min or eta_max:
            return str(eta_min or eta_max)

    return str(tracking.get("next_eta") or "-")


def format_latest_shipping_status(order: dict) -> str:
    tracking = order.get("tracking") or {}
    latest_history = tracking.get("history_terakhir") or {}
    status = latest_history.get("status") if isinstance(latest_history, dict) else None
    if status:
        return str(status)

    return str(
        tracking.get("current_status")
        or (order.get("status_pesanan") or {}).get("display")
        or (order.get("status_pesanan") or {}).get("label")
        or "-"
    )


def build_orders_report(simple_orders: list[dict]) -> str:
    if not simple_orders:
        return "Tidak ada pesanan aktif.\n"

    lines = [f"Pesanan: {len(simple_orders)}", ""]

    for index, order in enumerate(simple_orders, start=1):
        products = order.get("produk") or []
        product_names = [
            product.get("nama_produk")
            for product in products
            if isinstance(product, dict) and product.get("nama_produk")
        ]
        tracking = order.get("tracking") or {}

        lines.append(f"{index}. {product_names[0] if product_names else '-'}")
        for product_name in product_names[1:]:
            lines.append(f"   + {product_name}")
        lines.append(f"   Status terakhir: {format_latest_shipping_status(order)}")
        lines.append(f"   ETA: {format_eta(tracking)}")
        lines.append(f"   Total harga: {order.get('total_harga') or '-'}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def build_orders_message(simple_orders: list[dict]) -> str:
    if not simple_orders:
        return "Tidak ada pesanan aktif."

    lines = [f"Update pesanan Tokopedia ({len(simple_orders)}):"]
    for index, order in enumerate(simple_orders, start=1):
        products = order.get("produk") or []
        product_names = [
            product.get("nama_produk")
            for product in products
            if isinstance(product, dict) and product.get("nama_produk")
        ]
        product_label = "; ".join(product_names) if product_names else "-"
        lines.append(
            (
                f"{index}. {product_label}\n"
                f"Status: {format_latest_shipping_status(order)}\n"
                f"ETA: {format_eta(order.get('tracking') or {})}\n"
                f"Total: {order.get('total_harga') or '-'}"
            )
        )

    return "\n\n".join(lines).rstrip()


def load_simple_orders(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


async def fetch_tracking_detail(api_request, order_id: str, group_type: int = 3) -> dict:
    response = await api_request.post(
        "https://gql.tokopedia.com/graphql/logisticTracking",
        data={
            "operationName": "logisticTracking",
            "variables": {
                "input": {
                    "order_id": str(order_id),
                    "order_tx_id": "",
                    "group_type": group_type,
                    "is_tracking_revamp": True,
                    "from": "buyer",
                    "lang": "id",
                    "nocache": "1",
                }
            },
            "query": LOGISTIC_TRACKING_QUERY,
        },
        headers={
            "accept": "application/json",
            "content-type": "application/json",
            "origin": "https://www.tokopedia.com",
            "referer": "https://www.tokopedia.com/order-list",
        },
        timeout=15000,
    )
    text = await response.text()
    if not response.ok:
        raise RuntimeError(f"tracking API {response.status}: {text[:500]}")
    return json.loads(text)


async def build_simple_orders(
    api_request, captured: list[dict], include_completed: bool = False
) -> list[dict]:
    simple_orders = []
    for order in extract_uoh_orders(captured):
        if not include_completed and not is_active_order(order):
            continue

        metadata = order.get("metadata") or {}
        query_params = parse_json_value(metadata.get("queryParams"), {})
        list_products = parse_json_value(metadata.get("listProducts"), [])
        product_cards = metadata.get("products") or []
        products = []
        for index, product in enumerate(list_products if isinstance(list_products, list) else []):
            fallback_title = None
            if index < len(product_cards) and isinstance(product_cards[index], dict):
                fallback_title = product_cards[index].get("title")
            products.append(format_product(product, fallback_title))

        if not products:
            products = [
                {
                    "nama_produk": product.get("title", ""),
                    "harga": None,
                    "harga_asli": None,
                    "quantity": None,
                    "product_id": None,
                }
                for product in product_cards
                if isinstance(product, dict)
            ]

        order_id = str(order.get("verticalID") or query_params.get("order_id") or "")
        tracking = {"available": False, "error": None}
        if order_id and has_tracking_action(order):
            try:
                tracking_payload = await fetch_tracking_detail(api_request, order_id)
                tracking = summarize_tracking_payload(tracking_payload)
            except Exception as exc:
                tracking = summarize_tracking_payload(None, str(exc).splitlines()[0])

        simple_orders.append(
            {
                "order_id": order_id,
                "order_uuid": order.get("orderUUID"),
                "invoice_url": query_params.get("invoice_url"),
                "tanggal_pembayaran": metadata.get("paymentDateStr"),
                "shop_name": query_params.get("shop_name"),
                "produk": products,
                "total_harga": (metadata.get("totalPrice") or {}).get("value"),
                "status_pesanan": {
                    "label": order.get("status"),
                    "vertical_status": order.get("verticalStatus"),
                    "display": (metadata.get("status") or {}).get("label"),
                },
                "tracking": tracking,
            }
        )

    return simple_orders



async def capture_response(
    response: Response,
    captured: list[dict],
    network_log: list[dict],
    order_history_requests: list[dict],
) -> None:
    request = response.request
    if request.resource_type not in {"fetch", "xhr"}:
        return
    append_order_history_request(request, order_history_requests)

    content_type = (await response.header_value("content-type") or "").lower()
    network_log.append(
        {
            "type": "response",
            "url": response.url,
            "status": response.status,
            "method": request.method,
            "resource_type": request.resource_type,
            "content_type": content_type,
            "post_data": compact_text(request.post_data),
        }
    )

    if not url_looks_relevant(response.url):
        return

    if "json" not in content_type and "graphql" not in response.url.lower():
        return

    try:
        payload = await response.json()
    except Error:
        return
    except ValueError:
        return

    if not payload_looks_relevant(payload):
        return

    captured.append(
        {
            "url": response.url,
            "status": response.status,
            "method": request.method,
            "resource_type": request.resource_type,
            "payload": payload,
        }
    )


def append_order_history_request(request, order_history_requests: list[dict]) -> None:
    if "GetOrderHistory" not in request.url or not request.post_data:
        return
    order_history_requests.append(
        {
            "url": request.url,
            "post_data": request.post_data,
        }
    )


def capture_request_failure(
    request,
    network_log: list[dict],
    failed_order_requests: list[dict],
    order_history_requests: list[dict],
) -> None:
    if request.resource_type not in {"fetch", "xhr"}:
        return
    network_log.append(
        {
            "type": "request_failed",
            "url": request.url,
            "method": request.method,
            "resource_type": request.resource_type,
            "failure": request.failure,
            "post_data": compact_text(request.post_data),
        }
    )
    if "GetOrderHistory" in request.url and request.post_data:
        failed_order_requests.append(
            {
                "url": request.url,
                "post_data": request.post_data,
            }
        )
        append_order_history_request(request, order_history_requests)


async def replay_order_api_requests(
    page: Page,
    api_request,
    failed_order_requests: list[dict],
    captured: list[dict],
    network_log: list[dict],
) -> None:
    seen = set()

    for request in failed_order_requests:
        key = (request["url"], request["post_data"])
        if key in seen:
            continue
        seen.add(key)

        try:
            api_response = await api_request.post(
                request["url"],
                data=json.loads(request["post_data"]),
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                    "origin": "https://www.tokopedia.com",
                    "referer": "https://www.tokopedia.com/order-list",
                },
                timeout=15000,
            )
            text = await api_response.text()
            payload = None
            try:
                payload = json.loads(text)
            except ValueError:
                pass
            network_log.append(
                {
                    "type": "direct_api_request_context_response",
                    "url": request["url"],
                    "status": api_response.status,
                    "ok": api_response.ok,
                    "content_type": api_response.headers.get("content-type", ""),
                    "text_preview": text[:2000],
                }
            )
            if payload is not None and payload_looks_relevant(payload):
                captured.append(
                    {
                        "url": request["url"],
                        "status": api_response.status,
                        "method": "POST",
                        "resource_type": "api_request_context",
                        "payload": payload,
                    }
                )
                continue
        except Exception as exc:
            network_log.append(
                {
                    "type": "direct_api_request_context_error",
                    "url": request["url"],
                    "failure": str(exc).splitlines()[0],
                }
            )

        try:
            result = await page.evaluate(
                """async ({ url, body }) => {
                    const response = await fetch(url, {
                        method: "POST",
                        credentials: "include",
                        headers: {
                            "accept": "application/json",
                            "content-type": "application/json"
                        },
                        body
                    });
                    const contentType = response.headers.get("content-type") || "";
                    const text = await response.text();
                    let payload = null;
                    try {
                        payload = JSON.parse(text);
                    } catch (_) {}
                    return {
                        ok: response.ok,
                        status: response.status,
                        contentType,
                        text,
                        payload
                    };
                }""",
                {"url": request["url"], "body": request["post_data"]},
            )
        except Error as exc:
            network_log.append(
                {
                    "type": "direct_api_error",
                    "url": request["url"],
                    "failure": str(exc).splitlines()[0],
                }
            )
            continue

        network_log.append(
            {
                "type": "direct_api_response",
                "url": request["url"],
                "status": result["status"],
                "ok": result["ok"],
                "content_type": result["contentType"],
                "text_preview": result["text"][:2000],
            }
        )

        payload = result.get("payload")
        if payload is not None and payload_looks_relevant(payload):
            captured.append(
                {
                    "url": request["url"],
                    "status": result["status"],
                    "method": "POST",
                    "resource_type": "direct_fetch",
                    "payload": payload,
                }
            )


def should_replay_order_history_pages(args: argparse.Namespace) -> bool:
    return bool(args.all_orders or args.date_from or args.date_to)


def build_order_history_post_data(
    template_post_data: str, args: argparse.Namespace, page: int
) -> object:
    payload = json.loads(template_post_data)
    batches = payload if isinstance(payload, list) else [payload]

    for batch in batches:
        if not isinstance(batch, dict):
            continue
        variables = batch.setdefault("variables", {})
        if not isinstance(variables, dict):
            continue
        variables["Page"] = page
        variables["Limit"] = args.page_limit
        if args.date_from is not None:
            variables["CreateTimeStart"] = args.date_from
        if args.date_to is not None:
            variables["CreateTimeEnd"] = args.date_to
        if args.all_orders:
            variables["Status"] = ""

    return payload


def count_orders_in_payload(payload: object) -> int:
    count = 0
    batches = payload if isinstance(payload, list) else [payload]
    for batch in batches:
        if not isinstance(batch, dict):
            continue
        orders = (
            batch.get("data", {})
            .get("uohOrders", {})
            .get("orders", [])
        )
        if isinstance(orders, list):
            count += len(orders)
    return count


async def replay_order_history_pages(
    api_request,
    order_history_requests: list[dict],
    captured: list[dict],
    network_log: list[dict],
    args: argparse.Namespace,
) -> None:
    if not should_replay_order_history_pages(args):
        return
    if not order_history_requests:
        raise RuntimeError("Could not find a GetOrderHistory request template.")
    if args.page_limit < 1:
        raise RuntimeError("--page-limit must be at least 1.")
    if args.max_pages < 1:
        raise RuntimeError("--max-pages must be at least 1.")

    request = order_history_requests[0]
    captured.clear()

    for page in range(1, args.max_pages + 1):
        post_data = build_order_history_post_data(request["post_data"], args, page)
        response = await api_request.post(
            request["url"],
            data=post_data,
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "origin": "https://www.tokopedia.com",
                "referer": "https://www.tokopedia.com/order-list",
            },
            timeout=15000,
        )
        text = await response.text()
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None

        network_log.append(
            {
                "type": "direct_order_history_page",
                "url": request["url"],
                "page": page,
                "status": response.status,
                "ok": response.ok,
                "content_type": response.headers.get("content-type", ""),
                "text_preview": text[:2000],
            }
        )

        if payload is None:
            break

        captured.append(
            {
                "url": request["url"],
                "status": response.status,
                "method": "POST",
                "resource_type": "api_request_context",
                "payload": payload,
            }
        )

        if count_orders_in_payload(payload) < args.page_limit:
            break


async def check_orders(
    args: argparse.Namespace,
) -> tuple[str, str, list[dict], list[dict], str, str, Path, Path, Path, Path, Path, Path, int]:
    state_path = Path(args.state).expanduser().resolve()
    if not state_path.exists():
        raise RuntimeError(
            f"Storage state not found at {state_path}. Login first with login_tokopedia.py --qr."
        )

    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    api_dump_path = Path(args.api_dump).expanduser().resolve()
    api_dump_path.parent.mkdir(parents=True, exist_ok=True)
    network_log_path = Path(args.network_log).expanduser().resolve()
    network_log_path.parent.mkdir(parents=True, exist_ok=True)
    simple_output_path = Path(args.simple_output).expanduser().resolve()
    simple_output_path.parent.mkdir(parents=True, exist_ok=True)
    report_output_path = Path(args.report_output).expanduser().resolve()
    report_output_path.parent.mkdir(parents=True, exist_ok=True)
    message_output_path = Path(args.message_output).expanduser().resolve()
    message_output_path.parent.mkdir(parents=True, exist_ok=True)
    screenshot_path = Path(args.screenshot).expanduser().resolve()
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    captured: list[dict] = []
    network_log: list[dict] = []
    failed_order_requests: list[dict] = []
    order_history_requests: list[dict] = []
    response_tasks: set[asyncio.Task] = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not args.headful,
            args=chromium_args(args),
        )
        try:
            context = await browser.new_context(
                storage_state=str(state_path),
                locale="id-ID",
                timezone_id="Asia/Jakarta",
                user_agent=DEFAULT_USER_AGENT,
                viewport={"width": 1366, "height": 768},
            )
            context.set_default_timeout(args.timeout)
            page = await context.new_page()

            def on_response(response: Response) -> None:
                task = asyncio.create_task(
                    capture_response(
                        response, captured, network_log, order_history_requests
                    )
                )
                response_tasks.add(task)
                task.add_done_callback(response_tasks.discard)

            page.on("response", on_response)
            page.on(
                "requestfailed",
                lambda request: capture_request_failure(
                    request, network_log, failed_order_requests, order_history_requests
                ),
            )
            final_url = await goto_first_available(page)
            status = await wait_for_api_capture(page, captured)
            if response_tasks:
                await asyncio.gather(*response_tasks, return_exceptions=True)
            if failed_order_requests and not captured:
                await replay_order_api_requests(
                    page, context.request, failed_order_requests, captured, network_log
                )
                if captured:
                    status = "api_loaded"
            if should_replay_order_history_pages(args):
                await replay_order_history_pages(
                    context.request, order_history_requests, captured, network_log, args
                )
                if captured:
                    status = "api_loaded"
            await page.screenshot(path=str(screenshot_path), full_page=True)
            orders = summarize_api_payloads(captured)
            simple_orders = await build_simple_orders(
                context.request, captured, include_completed=args.all_orders
            )
            report = build_orders_report(simple_orders)
            message = build_orders_message(simple_orders)

            output = {
                "url": final_url,
                "status": status,
                "api_response_count": len(captured),
                "orders": orders,
            }
            output_path.write_text(
                json.dumps(output, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            api_dump_path.write_text(
                json.dumps(captured, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            network_log_path.write_text(
                json.dumps(network_log, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            simple_output_path.write_text(
                json.dumps(simple_orders, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            report_output_path.write_text(report, encoding="utf-8")
            message_output_path.write_text(message + "\n", encoding="utf-8")
        finally:
            await browser.close()

    return (
        final_url,
        status,
        orders,
        simple_orders,
        report,
        message,
        output_path,
        api_dump_path,
        network_log_path,
        simple_output_path,
        report_output_path,
        message_output_path,
        screenshot_path,
        len(network_log),
    )


def main() -> int:
    args = parse_args()
    report_output_path = Path(args.report_output).expanduser().resolve()
    message_output_path = Path(args.message_output).expanduser().resolve()
    simple_output_path = Path(args.simple_output).expanduser().resolve()
    if (args.print_report or args.print_message) and not args.refresh:
        cached_simple_orders = load_simple_orders(simple_output_path)
        if cached_simple_orders is not None:
            cached_simple_orders = filter_cached_simple_orders(
                cached_simple_orders, include_completed=args.all_orders
            )
            report = build_orders_report(cached_simple_orders)
            message = build_orders_message(cached_simple_orders)
            report_output_path.parent.mkdir(parents=True, exist_ok=True)
            message_output_path.parent.mkdir(parents=True, exist_ok=True)
            report_output_path.write_text(report, encoding="utf-8")
            message_output_path.write_text(message + "\n", encoding="utf-8")
            print(message if args.print_message else report, end="")
            if args.print_message:
                print()
            return 0

        if args.print_message and message_output_path.exists():
            print(message_output_path.read_text(encoding="utf-8"), end="")
            return 0

        if args.print_report and report_output_path.exists():
            print(report_output_path.read_text(encoding="utf-8"), end="")
            return 0

    try:
        (
            final_url,
            status,
            orders,
            simple_orders,
            report,
            message,
            output_path,
            api_dump_path,
            network_log_path,
            simple_output_path,
            report_output_path,
            message_output_path,
            screenshot_path,
            network_log_count,
        ) = asyncio.run(check_orders(args))
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Check orders failed: {exc}", file=sys.stderr)
        return 1

    if args.print_report:
        print(report, end="")
        return 0
    if args.print_message:
        print(message)
        return 0

    print(f"Opened: {final_url}")
    print(f"Status: {status}")
    print(f"Fetch/XHR network entries: {network_log_count}")
    print(f"API responses matched: {len(orders)} summaries")
    print(f"Simple orders: {len(simple_orders)}")
    print(f"Saved parsed API summary: {output_path}")
    print(f"Saved raw API dump: {api_dump_path}")
    print(f"Saved fetch/xhr network log: {network_log_path}")
    print(f"Saved simple orders: {simple_output_path}")
    print(f"Saved report: {report_output_path}")
    print(f"Saved message: {message_output_path}")
    print(f"Saved screenshot: {screenshot_path}")
    if not orders:
        print("No order API payload found.")
        return 0

    for index, order in enumerate(orders[:10], start=1):
        print(f"API summary {index}:")
        print(f"Source: {order['source_url']}")
        print(f"Status: {order['status']}")
        print(order["preview"][:800])
        if len(order["preview"]) > 800:
            print("...")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
