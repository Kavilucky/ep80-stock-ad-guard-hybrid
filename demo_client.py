#!/usr/bin/env python3
"""Ручной клиент локального демостенда. Токен читается из .env, не выводится."""
import argparse
import json
from pathlib import Path
from urllib.request import Request, urlopen

p=argparse.ArgumentParser(description=__doc__)
p.add_argument("operation",choices=("status","check","zero","reserve","restore","expensive","error","approve"))
p.add_argument("--revision",type=int)
a=p.parse_args()
env=dict(line.strip().split("=",1) for line in (Path(__file__).resolve().parent/".env").read_text(encoding="utf-8").splitlines()
         if "=" in line and not line.lstrip().startswith("#"))
token=env["GUARD_API_TOKEN"]
base="http://127.0.0.1:18080"
body={}
method="POST"
if a.operation=="status":
    path="/status";method="GET"
elif a.operation=="check":
    path="/check"
elif a.operation=="approve":
    if a.revision is None:
        p.error("Для approve укажите --revision")
    path="/approve";body={"sku":"DEMO-001","revision":a.revision}
else:
    path="/inventory/snapshot"
    total,reserved,purchase,error = {
        "zero":(0,0,300,False),
        "reserve":(5,5,300,False),
        "restore":(5,0,300,False),
        "expensive":(5,0,850,False),
        "error":(5,0,300,True),
    }[a.operation]
    body={"sku":"DEMO-001","total":total,"reserved":reserved,"sale_price":"1000",
          "purchase_price":str(purchase),"fees":"100","delivery":"50","ad_cost":"100","other_cost":"0",
          "read_error":error}
req=Request(base+path,data=json.dumps(body).encode("utf-8") if method=="POST" else None,
            method=method,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
with urlopen(req,timeout=90) as resp:
    print(json.dumps(json.load(resp),ensure_ascii=False,indent=2))
