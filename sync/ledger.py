"""Transactional adapter to the local bookkeeping skill. No network or UI here."""
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]


def _find_skill_scripts():
    env = os.environ.get("BOOKKEEPING_SKILL_SCRIPTS")
    candidates = [Path(env)] if env else []
    candidates.extend([
        Path.home() / ".gemini/config/skills/bookkeeping/scripts",
        Path.home() / ".codex/skills/bookkeeping/scripts",
    ])
    for candidate in candidates:
        if (candidate / "bookkeeping.py").is_file():
            return candidate
    raise FileNotFoundError("找不到 bookkeeping skill 脚本目录")


SKILL = _find_skill_scripts()
if str(SKILL) not in sys.path:
    sys.path.insert(0, str(SKILL))
import bookkeeping as bk

BOOK = Path(os.environ.get("BOOKKEEPING_DB_PATH") or (ROOT / "data/bookkeeping.db"))
TYPES = ("支出", "收入", "转账", "借入", "借出", "还款", "收款")
FIELDS = ("transaction_time", "type", "amount_cents", "account", "target_account",
          "category", "transaction_object", "note", "participant")
OP_ID = re.compile(r"[a-f0-9]{32}")
RECEIPTS = """CREATE TABLE IF NOT EXISTS mobile_receipts_v1 (
 op TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, entry INTEGER NOT NULL, rev TEXT NOT NULL)"""


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def row_data(r):
    item = dict(r)
    return {**item, "rev": digest(item)}


def current(conn, entry_id):
    row = conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
    return row_data(row) if row else None


def catalog(conn):
    tree = bk.category_tree()
    return {
        "accounts": [r[0] for r in conn.execute("SELECT name FROM accounts WHERE currency='CNY' ORDER BY name")],
        "categories": {t: bk.categories_for_type(tree, t) for t in TYPES}
    }


def load_debts(conn):
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='account_debts'"
    ).fetchone()
    if not exists:
        return []
    rows = conn.execute(
        "SELECT name, receivable_cents, payable_cents FROM account_debts "
        "WHERE visible=1 AND currency='CNY' AND (receivable_cents!=0 OR payable_cents!=0) "
        "ORDER BY name"
    ).fetchall()
    return [dict(r) for r in rows]


def validate(data, choices):
    if not isinstance(data, dict) or set(data) != set(FIELDS):
        raise ValueError("账目字段不完整")
    amt = data["amount_cents"]
    if type(amt) is not int or not 0 < amt <= 99999999999:
        raise ValueError("金额须大于零且不超过九位整数")
    for k, v in data.items():
        if k == "amount_cents":
            continue
        if not isinstance(v, str) or len(v) > (8192 if k == "note" else 512) or "\x00" in v:
            raise ValueError("部分字段为空或过长")
    try:
        tm = dt.datetime.strptime(data["transaction_time"], "%Y-%m-%d %H:%M:%S")
        if str(tm) != data["transaction_time"]:
            raise ValueError()
    except ValueError:
        raise ValueError("请检查日期和时间") from None
    t = data["type"]
    if t not in TYPES or data["account"] not in choices["accounts"]:
        raise ValueError("账户或类型已变更，请重新选择")
    if t == "转账":
        if data["target_account"] not in choices["accounts"] or data["account"] == data["target_account"] or data["category"] != "转账":
            raise ValueError("请检查转出和转入账户")
    elif data["target_account"] or data["category"] not in choices["categories"][t]:
        raise ValueError("分类已变更，请重新选择")
    return dict(data, amount=f"{amt // 100}.{amt % 100:02d}", currency="CNY")


def apply_one(conn, event, choices):
    op = event["op"]
    fingerprint = digest(event)
    prior = conn.execute("SELECT * FROM mobile_receipts_v1 WHERE op=?", (op,)).fetchone()
    if prior:
        if prior["fingerprint"] != fingerprint:
            raise ValueError("操作编号不匹配")
        return prior["entry"], prior["rev"], False
    data = validate(event.get("data"), choices)
    entry = event.get("id")
    base = event.get("base")
    if type(entry) is not int or entry < 0 or entry >= 2**63 or not isinstance(base, str):
        raise ValueError("记录编号无效")
    if entry:
        old = current(conn, entry)
        if not old:
            raise ValueError("电脑已删除这笔记录")
        if old["rev"] != base:
            raise ValueError("两端都修改过这笔记录")
        if old["type"] not in TYPES or old["currency"] != "CNY":
            raise ValueError("此类记录仅支持电脑修改")
        # Use the skill's normalizer and full balance rebuild, keeping the revision
        # check, mutation and receipt inside one SQLite write transaction.
        normalized = bk.normalize_record(conn, data, apply_rules=False)
        if not normalized["category"]:
            raise ValueError("分类无效")
        normalized["id"] = entry
        conn.execute("""UPDATE entries SET transaction_time=:transaction_time,
          type=:type,category=:category,status='confirmed',amount_cents=:amount_cents,
          account=:account,target_account=:target_account,transaction_object=:transaction_object,
          participant=:participant,note=:note WHERE id=:id""", normalized)
    else:
        if base:
            raise ValueError("新增记录不应附带旧版本")
        result = bk.insert_entry_with_conn(conn, data)
        if result["status"] != "confirmed":
            raise ValueError("账目未通过校验")
        entry = result["id"]
    rev = current(conn, entry)["rev"]
    conn.execute("INSERT INTO mobile_receipts_v1 VALUES(?,?,?,?)", (op, fingerprint, entry, rev))
    return entry, rev, True


def synchronize(payload, *, read_only=False):
    ops = payload.get("ops", [])
    if not isinstance(ops, list) or len(ops) > 200:
        raise ValueError("批次无效")
    if not BOOK.is_file() or bk.DB_PATH.resolve() != BOOK.resolve():
        raise RuntimeError("请核对账本路径")
    writable_ops = bool(ops) and not read_only
    with closing(bk.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE" if writable_ops else "BEGIN")
        choices = catalog(conn)
        results = []
        changed = False
        if writable_ops:
            conn.execute(RECEIPTS)
        for event in ops:
            if not isinstance(event, dict) or not isinstance(event.get("op"), str) or not OP_ID.fullmatch(event["op"]):
                raise ValueError("无效的操作编号")
            if read_only:
                results.append({"op": event["op"], "error": "电脑当前为只读同步模式，请在电脑端记账或开启双向同步"})
                continue
            conn.execute("SAVEPOINT change_one")
            try:
                pk, rev, wrote = apply_one(conn, event, choices)
                results.append({"op": event["op"], "id": pk, "rev": rev})
                changed |= wrote
            except ValueError as err:
                conn.execute("ROLLBACK TO change_one")
                results.append({"op": event["op"], "error": str(err)})
            finally:
                conn.execute("RELEASE change_one")
        if changed:
            bk.sync_account_debts_from_entries(conn)
            bk.sync_current_balances_from_entries(conn)
        entries = [row_data(r) for r in conn.execute("SELECT * FROM entries ORDER BY transaction_time DESC,id DESC")]
        balances = {r[0]: r[1] for r in conn.execute("SELECT name,current_balance_cents FROM accounts WHERE currency='CNY'")}
        debts = load_debts(conn)
        snapshot = dict(choices, entries=entries, balances=balances, debts=debts)
        version = digest(snapshot)
        out = {"version": version, "results": results, "read_only": bool(read_only)}
        if ops or version != payload.get("version"):
            out["snapshot"] = snapshot
        return out


def summary_meta():
    """Return non-sensitive metadata (counts and date range) for the desktop UI."""
    if not BOOK.is_file() or bk.DB_PATH.resolve() != BOOK.resolve():
        return {"entries": 0, "accounts": 0, "min_date": "", "max_date": ""}
    with closing(bk.connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*), MIN(substr(transaction_time,1,10)), MAX(substr(transaction_time,1,10)) FROM entries"
        ).fetchone()
        acc_count = conn.execute("SELECT COUNT(*) FROM accounts WHERE currency='CNY'").fetchone()[0]
        return {
            "entries": row[0] or 0,
            "accounts": acc_count or 0,
            "min_date": row[1] or "",
            "max_date": row[2] or "",
        }


def configure(path=BOOK):
    global BOOK
    BOOK = Path(path).resolve()
    if not BOOK.is_file():
        raise FileNotFoundError("找不到指定账本")
    bk.set_database_path(BOOK)
    with closing(bk.connect()) as conn:
        if set(bk.ENTRY_COLUMNS) != {r[1] for r in conn.execute("pragma table_info(entries)")}:
            raise RuntimeError("账本结构与当前 Skill 不兼容")
