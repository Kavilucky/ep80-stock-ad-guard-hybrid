"""Локальный стенд: PostgreSQL, n8n и опциональный Telegram; реклама симулируется."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import json
import os
import re
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row

from core import Snapshot, State, evaluate, confirmed, decimal_money

TOKEN = os.environ.get("GUARD_API_TOKEN", "")
MIN_MARGIN = Decimal(os.environ.get("MIN_MARGIN_PCT", "15"))
GAP = timedelta(seconds=int(os.environ.get("MIN_SAMPLE_GAP_SEC", "60")))
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
APPROVER_ID = os.environ.get("TELEGRAM_APPROVER_ID", "")
BOT_ENABLED = bool(BOT_TOKEN and CHAT_ID and APPROVER_ID)
MONEY = ("sale_price", "purchase_price", "fees", "delivery", "ad_cost", "other_cost")
JOIN = """
    SELECT i.*, a.active, s.zeros, s.last_seen, s.paused_by_guard, s.approved_revision, s.last_notice
    FROM demo_inventory i
    JOIN demo_ad a ON a.ad_id = i.ad_id
    JOIN guard_state s ON s.sku = i.sku
"""

def connect():
    return psycopg.connect(row_factory=dict_row)

def decode_row(row):
    return State(row["zeros"], row["last_seen"], row["paused_by_guard"], row["approved_revision"])

def queue(conn, message):
    if BOT_ENABLED:
        conn.execute("INSERT INTO notify_outbox(message) VALUES (%s)", (message,))

def approve(sku, revision):
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ValueError("Некорректная версия")
    with connect() as conn:
        row = conn.execute(JOIN + " WHERE i.sku=%s FOR UPDATE OF i,a,s", (sku,)).fetchone()
        if not row or row["revision"] != revision or row["read_error"] or row["total"] <= row["reserved"]:
            raise ValueError("Нет подтвержденного актуального остатка или версия изменилась")
        if row["active"] or not row["paused_by_guard"]:
            raise ValueError("Подтверждение допустимо только для объявления на паузе контроллера")
        conn.execute("UPDATE guard_state SET approved_revision=%s WHERE sku=%s", (revision, sku))
    return {"sku": sku, "revision": revision, "approved": True, "next": "fresh_check"}

def telegram(method, data):
    req = Request("https://api.telegram.org/bot" + BOT_TOKEN + "/" + method,
                  data=json.dumps(data).encode("utf-8"), headers={"Content-Type":"application/json"})
    with urlopen(req, timeout=7) as resp:
        result = json.load(resp)
    if not result.get("ok"):
        raise RuntimeError("Telegram API returned error")
    return result["result"]

def poll_telegram():
    if not BOT_ENABLED:
        return
    with connect() as conn:
        offset = conn.execute("SELECT update_offset FROM bot_cursor WHERE id=1").fetchone()["update_offset"]
    updates = telegram("getUpdates", {"offset":offset,"timeout":0,"allowed_updates":["message"]})
    for upd in updates:
        msg = upd.get("message", {})
        chat = str(msg.get("chat", {}).get("id", ""))
        sender = str(msg.get("from", {}).get("id", ""))
        match = re.fullmatch(r"/approve\s+([A-Za-z0-9_-]+)\s+(\d+)", msg.get("text", ""))
        if chat == CHAT_ID and sender == APPROVER_ID and match:
            sku, rev = match.group(1), int(match.group(2))
            try:
                approve(sku, rev)
                reply = f"{sku}: подтверждение версии {rev} сохранено. Ожидается свежая проверка."
            except ValueError as exc:
                reply = f"{sku}: подтверждение отклонено. {exc}"
            with connect() as conn:
                queue(conn, reply)
        offset = max(offset, int(upd["update_id"]) + 1)
        with connect() as conn:
            conn.execute("UPDATE bot_cursor SET update_offset=%s WHERE id=1", (offset,))

def dispatch_telegram():
    if not BOT_ENABLED:
        return
    # При сетевой ошибке сообщение остается в очереди до следующего прогона.
    # После сбоя между отправкой и фиксацией возможен повтор сообщения.
    with connect() as conn:
        messages = conn.execute("SELECT id,message FROM notify_outbox WHERE sent_at IS NULL ORDER BY id LIMIT 10 FOR UPDATE").fetchall()
        for row in messages:
            telegram("sendMessage", {"chat_id":CHAT_ID,"text":row["message"]})
            conn.execute("UPDATE notify_outbox SET sent_at=now() WHERE id=%s", (row["id"],))

def run_checks():
    telegram_status = "off"
    if BOT_ENABLED:
        try:
            poll_telegram()
            telegram_status = "ok"
        except (OSError, RuntimeError, ValueError):
            telegram_status = "poll_failed"
    results = []
    with connect() as conn:
        rows = conn.execute(JOIN + " ORDER BY i.sku FOR UPDATE OF i,a,s").fetchall()
        # Демо-таблица является источником учета: каждый SQL-запрос дает новый замер.
        now = datetime.now(timezone.utc)
        for row in rows:
            snapshot = None if row["read_error"] else Snapshot(
                row["revision"], now, row["total"], row["reserved"], *(row[key] for key in MONEY)
            )
            decision = evaluate(decode_row(row), snapshot, row["active"], now, MIN_MARGIN, GAP)
            new_active = row["active"]
            if decision.action in ("pause", "resume"):
                # Только симулятор: изменение и подтверждение по точному ad_id в той же транзакции.
                target = decision.action == "resume"
                ack = conn.execute("UPDATE demo_ad SET active=%s WHERE ad_id=%s RETURNING active",
                                   (target, row["ad_id"])).fetchone()
                new_active = ack is not None and ack["active"]
                state = confirmed(decision, ack is not None and new_active == target)
            else:
                state = decision.state
            notice = None
            if decision.reason in ("invalid_stock", "approval_required"):
                notice = f"{decision.reason}:{row['revision']}"
                if row["last_notice"] != notice:
                    if decision.reason == "approval_required":
                        margin = "неизвестна" if decision.margin_pct is None else f"{decision.margin_pct:.2f}%"
                        queue(conn, f"ДЕМО {row['sku']}: пауза. Маржа {margin}; порог {MIN_MARGIN}%. "
                              f"Для ручного допуска: /approve {row['sku']} {row['revision']}")
                    else:
                        queue(conn, f"ДЕМО {row['sku']}: данные остатков недоступны, серия нулей сброшена.")
            if decision.action in ("pause", "resume"):
                queue(conn, f"ДЕМО {row['sku']} / {row['ad_id']}: "
                      f"{'запущено' if new_active else 'пауза'} подтверждена симулятором.")
            conn.execute("""UPDATE guard_state SET zeros=%s,last_seen=%s,paused_by_guard=%s,approved_revision=%s,last_notice=%s
                            WHERE sku=%s""",
                         (state.zeros, state.last_seen, state.paused_by_guard, state.approved_revision, notice, row["sku"]))
            available = snapshot.available if snapshot else None
            conn.execute("""INSERT INTO decision_log(sku,revision,observed_at,available,margin_pct,zero_streak,action,reason,ad_active)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                         (row["sku"],row["revision"],now,available,decision.margin_pct,state.zeros,
                          decision.action,decision.reason,new_active))
            results.append({"sku":row["sku"],"ad_id":row["ad_id"],"revision":row["revision"],"available":available,
                            "margin_pct":decision.margin_pct,"zero_streak":state.zeros,"action":decision.action,
                            "reason":decision.reason,"ad_active":new_active,"paused_by_guard":state.paused_by_guard})
    if BOT_ENABLED:
        try:
            dispatch_telegram()
        except (OSError, RuntimeError, ValueError):
            telegram_status = "send_failed"
    return {"mode":"demo_only","results":results,"telegram":telegram_status}

def update_inventory(body):
    sku = body.get("sku")
    if not isinstance(sku,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",sku):
        raise ValueError("Некорректный SKU")
    total,reserved=body.get("total"),body.get("reserved")
    if type(total) is not int or type(reserved) is not int or not 0<=reserved<=total<=100000000:
        raise ValueError("Требуются целые остатки и резерв в допустимом диапазоне")
    read_error=body.get("read_error",False)
    if type(read_error) is not bool:
        raise ValueError("read_error должен быть true или false")
    amounts=[decimal_money(body.get(k)) for k in MONEY]
    new_values=(total,reserved,*amounts,read_error)
    with connect() as conn:
        row=conn.execute("SELECT * FROM demo_inventory WHERE sku=%s FOR UPDATE",(sku,)).fetchone()
        if not row:
            raise ValueError("SKU не зарегистрирован")
        old_values=tuple(row[k] for k in ("total","reserved",*MONEY,"read_error"))
        if new_values==old_values:
            return {"sku":sku,"revision":row["revision"],"changed":False}
        out=conn.execute("""UPDATE demo_inventory SET revision=revision+1,total=%s,reserved=%s,sale_price=%s,
                 purchase_price=%s,fees=%s,delivery=%s,ad_cost=%s,other_cost=%s,read_error=%s
                 WHERE sku=%s RETURNING revision""",(*new_values,sku)).fetchone()
        conn.execute("UPDATE guard_state SET approved_revision=NULL WHERE sku=%s",(sku,))
        return {"sku":sku,"revision":out["revision"],"changed":True}

def status():
    with connect() as conn:
        rows=conn.execute(JOIN+" ORDER BY i.sku").fetchall()
        return {"mode":"demo_only","items":rows}

class Handler(BaseHTTPRequestHandler):
    def send_json(self, obj, code=200):
        data=json.dumps(obj,ensure_ascii=False,default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        return hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+TOKEN)

    def body(self):
        size=int(self.headers.get("Content-Length","0"))
        if not 0<=size<=16384:
            raise ValueError("Некорректный размер тела")
        data=json.loads(self.rfile.read(size)) if size else {}
        if not isinstance(data,dict):
            raise ValueError("Запрос должен быть JSON-объектом")
        return data

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method):
        if not self.authorized():
            return self.send_json({"error":"unauthorized"},401)
        try:
            if method=="GET" and self.path=="/status":
                return self.send_json(status())
            if method=="POST":
                body=self.body()
                if self.path=="/check":
                    return self.send_json(run_checks())
                if self.path=="/inventory/snapshot":
                    return self.send_json(update_inventory(body))
                if self.path=="/approve":
                    return self.send_json(approve(body.get("sku"),body.get("revision")))
            return self.send_json({"error":"not_found"},404)
        except (ValueError, TypeError, KeyError) as exc:
            return self.send_json({"error":str(exc)},400)
        except psycopg.Error:
            # При отказе БД нет подтвержденного решения и никакой команды в рекламный кабинет.
            return self.send_json({"error":"database_unavailable"},503)

if __name__=="__main__":
    if len(TOKEN)<16 or not MIN_MARGIN.is_finite() or not timedelta(seconds=1)<=GAP<=timedelta(days=1):
        raise SystemExit("Проверьте GUARD_API_TOKEN, MIN_MARGIN_PCT и MIN_SAMPLE_GAP_SEC в .env")
    print("Stock guard: DEMO ONLY, protected HTTP :8080")
    HTTPServer(("0.0.0.0",8080),Handler).serve_forever()
