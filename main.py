
import os
import time
import json
import sqlite3
import logging
from pathlib import Path
from typing import Dict, Any, List
import requests
from dotenv import load_dotenv
import yaml

# --------------------------
# Setup
# --------------------------
APP_NAME = "pendle_pool_notifier"
ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "state.sqlite3"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(APP_NAME)

# --------------------------
# Utilities
# --------------------------
def getenv_required(name: str) -> str:
    v = os.getenv(name)
    if not v:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return v

def http_get_json(url: str, timeout: int = 20, headers: Dict[str,str] | None = None, payload: Dict[str,Any] | None = None) -> Any:
    if payload:
        r = requests.post(url, json=payload, timeout=timeout, headers=headers or {})
    else:
        r = requests.get(url, timeout=timeout, headers=headers or {})
    r.raise_for_status()
    return r.json()

# --------------------------
# Providers
# --------------------------
def fetch_from_defillama() -> List[Dict[str, Any]]:
    """
    Returns a list of normalized pools:
    [{
        "provider": "defillama",
        "pool_id": "<unique id>",
        "name": "...",
        "chain": "...",
        "address": "...",
        "symbol": "...",
        "apy": 0.0 or None,
        "tvlUsd": 0.0 or None,
        "url": "https://app.pendle.finance/..." or external page,
        "raw": {original json dict}
    }]
    """
    url = "https://yields.llama.fi/pools"
    data = http_get_json(url)
    pools = data.get("data") or data  # API sometimes returns {"data":[...]} or just [...]
    out: List[Dict[str, Any]] = []
    for p in pools:
        project = (p.get("project") or "").lower()
        if project != "pendle":
            continue
        pool_uid = p.get("pool") or f"{p.get('chain','?')}:{p.get('symbol','?')}:{p.get('address','?')}"
        out.append({
            "provider": "defillama",
            "pool_id": f"defillama:{pool_uid}",
            "name": p.get("symbol") or p.get("poolMeta") or "Pendle Pool",
            "chain": p.get("chain"),
            "address": p.get("address"),
            "symbol": p.get("symbol"),
            "apy": p.get("apy"),
            "tvlUsd": p.get("tvlUsd"),
            "url": p.get("url") or "",
            "raw": p,
        })
    return out

def fetch_from_graphql(endpoint: str, query: str, id_field: str, headers: Dict[str,str] | None = None) -> List[Dict[str, Any]]:
    """
    Generic GraphQL fetcher. You can add Pendle subgraphs in config.yaml.
    The query must return 'markets' or 'pools' with fields including id_field and ideally name/symbol/address/chain.
    """
    payload = {"query": query}
    data = http_get_json(endpoint, timeout=30, headers=headers, payload=payload)
    # Find top-level array-like in data["data"]
    root = data.get("data") or {}
    # Look for common keys
    arr = None
    for key in ["markets", "pools", "liquidityPools", "pendleMarkets", "data"]:
        if key in root and isinstance(root[key], list):
            arr = root[key]
            break
    if arr is None:
        # If single-level dict, try to aggregate lists within
        arr = []
        for v in root.values():
            if isinstance(v, list):
                arr.extend(v)

    out = []
    for item in arr:
        pool_id_val = item.get(id_field) if isinstance(item, dict) else None
        if not pool_id_val:
            # try nested id
            if isinstance(item, dict):
                for k,v in item.items():
                    if isinstance(v, dict) and id_field in v:
                        pool_id_val = v[id_field]
                        break
        if not pool_id_val:
            continue
        name = item.get("name") or item.get("symbol") or "Pendle Pool"
        address = item.get("address") or item.get("id") or ""
        chain = item.get("chain") or ""
        url = item.get("url") or ""
        symbol = item.get("symbol") or ""
        out.append({
            "provider": "graphql",
            "pool_id": f"graphql:{pool_id_val}",
            "name": name,
            "chain": chain,
            "address": address,
            "symbol": symbol,
            "apy": None,
            "tvlUsd": None,
            "url": url,
            "raw": item,
        })
    return out

# --------------------------
# Storage
# --------------------------
def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS seen_pools (
                provider TEXT NOT NULL,
                pool_id  TEXT NOT NULL,
                first_seen_ts INTEGER NOT NULL,
                meta_json TEXT NOT NULL,
                PRIMARY KEY (provider, pool_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS meta (
                k TEXT PRIMARY KEY,
                v TEXT
            )
        """)
        conn.commit()

def mark_existing_as_seen(pools: List[Dict[str, Any]]):
    with sqlite3.connect(DB_PATH) as conn:
        for p in pools:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO seen_pools(provider,pool_id,first_seen_ts,meta_json) VALUES(?,?,?,?)",
                    (p["provider"], p["pool_id"], int(time.time()), json.dumps(p, ensure_ascii=False))
                )
            except Exception as e:
                log.warning("DB insert ignore failed for %s | %s", p.get("pool_id"), e)
        conn.commit()

def get_new_pools(pools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    new_list = []
    with sqlite3.connect(DB_PATH) as conn:
        for p in pools:
            cur = conn.execute(
                "SELECT 1 FROM seen_pools WHERE provider=? AND pool_id=?",
                (p["provider"], p["pool_id"])
            ).fetchone()
            if cur is None:
                new_list.append(p)
    return new_list

def save_new_pools(pools: List[Dict[str, Any]]):
    with sqlite3.connect(DB_PATH) as conn:
        for p in pools:
            conn.execute(
                "INSERT OR IGNORE INTO seen_pools(provider,pool_id,first_seen_ts,meta_json) VALUES(?,?,?,?)",
                (p["provider"], p["pool_id"], int(time.time()), json.dumps(p, ensure_ascii=False))
            )
        conn.commit()

# --------------------------
# Telegram
# --------------------------
def telegram_send(token: str, chat_id: str, text: str, disable_web_page_preview: bool = False):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
    }
    r = requests.post(url, json=payload, timeout=20)
    r.raise_for_status()
    return r.json()

def format_pool_msg(p: Dict[str, Any]) -> str:
    lines = []
    title = p.get("name") or p.get("symbol") or "Pendle Pool"
    chain = p.get("chain") or ""
    address = p.get("address") or ""
    apy = p.get("apy")
    tvl = p.get("tvlUsd")
    url = p.get("url") or ""

    header = f"🆕 <b>Новый пул Pendle</b>"
    name_line = f"<b>{title}</b>"
    if chain:
        name_line += f" · <i>{chain}</i>"
    lines.append(header)
    lines.append(name_line)

    if address:
        lines.append(f"<code>{address}</code>")
    if apy is not None:
        try:
            lines.append(f"APY: {float(apy):.2f}%")
        except Exception:
            pass
    if tvl is not None:
        try:
            lines.append(f"TVL: ${float(tvl):,.0f}")
        except Exception:
            pass
    if url:
        lines.append(url)

    lines.append("")  # spacer
    lines.append(f"<i>Источник:</i> {p.get('provider')}")
    return "\n".join(lines)

# --------------------------
# Main loop
# --------------------------
def main():
    load_dotenv()
    init_db()

    token = getenv_required("TELEGRAM_BOT_TOKEN")
    chat_id = getenv_required("TELEGRAM_CHAT_ID")

    # Config
    cfg_path = ROOT / "config.yaml"
    if not cfg_path.exists():
        log.warning("config.yaml not found, creating default...")
        default = {
            "poll_interval_sec": 300,
            "suppress_initial_blast": True,
            "providers": {
                "defillama": {"enabled": True},
                # Example for GraphQL subgraphs (disabled by default):
                # "graphql": {
                #   "enabled": True,
                #   "endpoints": [
                #       {
                #           "endpoint": "https://api.thegraph.com/subgraphs/name/pendle-finance/pendle-v2-arbitrum",
                #           "id_field": "id",
                #           "query": "query { markets(first: 1000, orderBy: createdAt, orderDirection: desc) { id name address } }"
                #       }
                #   ],
                #   "headers": {"Content-Type": "application/json"}
                # }
            }
        }
        cfg_path.write_text(yaml.safe_dump(default, sort_keys=False, allow_unicode=True))

    config = yaml.safe_load(cfg_path.read_text())
    poll_interval = int(config.get("poll_interval_sec", 300))
    suppress_initial = bool(config.get("suppress_initial_blast", True))
    providers_cfg = config.get("providers", {})

    # First fetch
    all_pools: List[Dict[str,Any]] = []
    if providers_cfg.get("defillama", {}).get("enabled", True):
        try:
            all_pools.extend(fetch_from_defillama())
            log.info("Fetched %d pools from DefiLlama", len(all_pools))
        except Exception as e:
            log.error("DefiLlama fetch failed: %s", e)

    gql_cfg = providers_cfg.get("graphql", {})
    if gql_cfg.get("enabled", False):
        headers = gql_cfg.get("headers") or {}
        for ep in gql_cfg.get("endpoints", []):
            try:
                arr = fetch_from_graphql(ep["endpoint"], ep["query"], ep.get("id_field", "id"), headers=headers)
                log.info("Fetched %d pools from GraphQL %s", len(arr), ep.get("endpoint"))
                all_pools.extend(arr)
            except Exception as e:
                log.error("GraphQL fetch failed for %s: %s", ep.get("endpoint"), e)

    if suppress_initial:
        # Seed DB without sending alerts
        mark_existing_as_seen(all_pools)
        log.info("Initial run: seeded %d pools as seen (no alerts). Next changes will be alerted.", len(all_pools))

    # Poll loop
    while True:
        try:
            current: List[Dict[str,Any]] = []
            if providers_cfg.get("defillama", {}).get("enabled", True):
                try:
                    current.extend(fetch_from_defillama())
                except Exception as e:
                    log.error("DefiLlama fetch failed: %s", e)

            if gql_cfg.get("enabled", False):
                headers = gql_cfg.get("headers") or {}
                for ep in gql_cfg.get("endpoints", []):
                    try:
                        arr = fetch_from_graphql(ep["endpoint"], ep["query"], ep.get("id_field", "id"), headers=headers)
                        current.extend(arr)
                    except Exception as e:
                        log.error("GraphQL fetch failed for %s: %s", ep.get("endpoint"), e)

            new_pools = get_new_pools(current)
            if new_pools:
                save_new_pools(new_pools)
                for p in new_pools:
                    try:
                        msg = format_pool_msg(p)
                        telegram_send(token, chat_id, msg, disable_web_page_preview=False)
                        log.info("Alerted new pool: %s", p.get("pool_id"))
                    except Exception as e:
                        log.error("Telegram send failed: %s", e)
            else:
                log.info("No new pools detected.")

        except Exception as e:
            log.exception("Unexpected error in polling loop: %s", e)

        time.sleep(poll_interval)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Shutting down...")
