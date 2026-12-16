#!/usr/bin/python3 -I
import sys, json, re, urllib.request, fcntl, pathlib
path=pathlib.Path("/etc/stalwart/registry.token")
def call(method,**params):
    data=json.dumps(dict(using=["urn:ietf:params:jmap:core"],methodCalls=[["x:"+method,params,"a"]])).encode()
    req=urllib.request.Request("http://127.0.0.1:8080/jmap/",data,{"Content-Type":"application/json","Authorization":"Bearer "+path.read_text().strip()})
    with urllib.request.urlopen(req,timeout=8) as res:
        name,result,_=json.load(res)["methodResponses"][0]
    if name=="error" or result.get("notCreated") or result.get("notDestroyed"):
        raise ValueError("request failed")
    return result

def main():
    op,name=sys.stdin.readline(150).strip().split()
    if op not in ("issue","disable","status") or not re.fullmatch("[a-z][a-z0-9-]{1,39}-agent",name):
        raise ValueError()
    ids=call("Account/query",filter={"name":name,"domainId":"b"})["ids"]
    items=call("Account/get",ids=ids,properties=["emailAddress","externalId"])["list"] if ids else []
    address=name+"@lab.internal"
    account=next((a for a in items if a["emailAddress"]==address),None)
    tag="lab-agent-service:"+name
    if op=="status":
        return {"exists":bool(account)}
    if account and account.get("externalId")!=tag:
        return {"error":"conflict"}
    if not account:
        if op=="disable":return {"disabled":True}
        account=call("Account/set",create={"a":{"@type":"User","domainId":"b","externalId":tag,"name":name}})["created"]["a"]
    aid=account["id"]
    keys=call("ApiKey/get",accountId=aid,properties=["id","description"])["list"]
    old=[k["id"] for k in keys if k.get("description")==tag]
    if old:
        result=call("ApiKey/set",accountId=aid,destroy=old)
        if set(result.get("destroyed",[]))!=set(old):raise ValueError()
    if op=="disable":return {"disabled":True}
    k=call("ApiKey/set",accountId=aid,create={"k":{"description":tag}})["created"]["k"]
    return {"id":aid,"api_key":k["secret"]}

try:
    with path.open() as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        print(json.dumps(main()))
except Exception:
    print('{"error":"provisioning"}')

