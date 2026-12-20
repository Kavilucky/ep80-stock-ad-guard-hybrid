#!/usr/bin/env python3
"""Создать локальные секреты, сохранив уже существующий .env."""
import secrets
from pathlib import Path
root = Path(__file__).resolve().parent
target = root / ".env"
if target.exists():
    raise SystemExit(".env уже существует. Секреты сохранены.")
data = (root / ".env.example").read_text(encoding="utf-8")
data = data.replace("POSTGRES_PASSWORD=\n", "POSTGRES_PASSWORD=" + secrets.token_hex(24) + "\n", 1)
data = data.replace("GUARD_API_TOKEN=\n", "GUARD_API_TOKEN=" + secrets.token_hex(32) + "\n", 1)
with target.open("x", encoding="utf-8") as f:
    f.write(data)
print("Создан .env. Токены Telegram добавляются вручную, при необходимости.")
