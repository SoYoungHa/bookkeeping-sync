"""Use only a disposable SQLite file and a loopback TLS socket."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import hashlib
import http.client
import json
import secrets
import ssl
import sys
import tempfile
import threading
import time
import unittest
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"sync"))
import ledger
import server
bk=ledger.bk

def add():
    return dict(op=uuid.uuid4().hex,id=0,base="",data=dict(
        transaction_time="2026-11-20 10:00:00",type="支出",category="餐饮/饮料",
        account="A",amount_cents=1290,target_account="",transaction_object="Sample",participant="自己",note=""))
def send(*ops):
    return ledger.synchronize(dict(ops=list(ops)))

class Case(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        old_path,old_book,old_cfg=bk.DB_PATH,ledger.BOOK,bk.CONFIG_PATH
        self.addCleanup(setattr,bk,'DB_PATH',old_path)
        self.addCleanup(setattr,bk,'CONFIG_PATH',old_cfg)
        self.addCleanup(setattr,ledger,'BOOK',old_book)
        bk.CONFIG_PATH=self.folder/'config.yaml'
        bk.CONFIG_PATH.write_bytes(old_cfg.read_bytes())
        bk.set_database_path(self.folder/'book.db')
        bk.init_db()
        bk.set_account("A","300.00")
        bk.set_account("B","0.00")
        ledger.configure(bk.DB_PATH)

    def test_double_send(self):
        x=add()
        with ThreadPoolExecutor(2) as pool:
            a,b=pool.map(send,[x,x])
        self.assertEqual(a['results'],b['results'])
        self.assertEqual(len(send()['snapshot']['entries']),1)
        self.assertEqual(a['snapshot']['balances'],{'A':28710,'B':0})
        self.assertNotIn("snapshot",ledger.synchronize(dict(version=a['version'])))
        x["data"]["amount_cents"]=34
        self.assertIn("error",send(x)['results'][0])
        self.assertEqual(len(send()['snapshot']['entries']),1)

    def test_edit_conflict_delete(self):
        initial=send(add())['results'][0]
        x=dict(add(),id=initial["id"],base=initial["rev"])
        x["data"].update(type="转账",category="转账",target_account="B")
        ack=send(x)
        self.assertEqual(ack["snapshot"]["balances"],dict(A=28710,B=1290))
        bk.update_entry(initial['id'],dict(note="desktop"))
        stale=dict(add(),id=initial["id"],base=ack["results"][0]["rev"])
        reply=send(stale)
        self.assertIn("error",reply["results"][0])
        self.assertEqual(reply['snapshot']['entries'][0]['note'],'desktop')
        stale['base']=reply['snapshot']['entries'][0]['rev']
        self.assertEqual(send(stale)['snapshot']['balances'],dict(A=28710,B=0))
        bk.delete_entry(initial['id'])
        self.assertIn("error",send(dict(stale,op=uuid.uuid4().hex))["results"][0])
        self.assertFalse(send()['snapshot']['entries'])

    def test_validation(self):
        bad=[]
        for k,v in [('account','unknown'),('transaction_time','bad'),('category','X'),('amount_cents',-1),('type','余额修正')]:
            x=add()
            x['data'][k]=v
            bad.append(x)
        result=send(*bad,add())
        self.assertTrue(all("error" in r for r in result['results'][:-1]))
        self.assertEqual(len(result['snapshot']['entries']),1)
        self.assertEqual(result['snapshot']['balances']['A'],28710)
        with self.assertRaises(ValueError):send(add(),dict(op="invalid"))
        self.assertEqual(len(send()['snapshot']['entries']),1)

    def test_https(self):
        with self.assertRaises(ValueError):server.PhoneServer(self.folder,"0.0.0.0",0)
        srv=server.PhoneServer(self.folder,"127.0.0.1",8,0,testing=True)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.stop)
        ctx=ssl.create_default_context(cafile=str(self.folder/"phone.pem"))
        token=secrets.token_urlsafe(32)
        def req(endpoint,body=None,t=token):
            with closing(http.client.HTTPSConnection(*srv.server_address,timeout=6,context=ctx)) as conn:
                conn.request('POST',endpoint,json.dumps(body or {}),dict(Authorization="Bearer "+t,**{"Content-Type":"application/json"}))
                r=conn.getresponse()
                return r.status,json.loads(r.read())
        self.assertEqual(req('/v1/sync')[0],401)
        self.assertEqual(req('/api/entry-delete')[0],404)
        self.assertEqual(req('/v1/pair',dict(invite='invalid',code='123456'))[0],403)
        p=srv.pairing
        offer=dict(invite=p.issue(),code='123456')
        self.assertEqual(req('/v1/pair',offer)[0],202)
        self.assertEqual(req('/v1/sync')[0],401)
        self.assertTrue(p.decide(p.request,True))
        self.assertEqual(req('/v1/pair',offer)[0],200)
        self.assertEqual(req('/v1/pair',offer,secrets.token_urlsafe(32))[0],403)
        op=add()
        for _ in range(2):
            status,result=req('/v1/sync',dict(ops=[op]))
            self.assertEqual(status,200)
            self.assertEqual(len(result['snapshot']['entries']),1)
        self.assertTrue(server.Pairing(self.folder).check(hashlib.sha256(token.encode()).hexdigest()))
        p.revoke()
        self.assertEqual(req('/v1/sync')[0],401)
        offer["invite"]=p.issue()
        p.until=time.time()-2
        self.assertEqual(req('/v1/pair',offer)[0],403)

    def test_read_only_and_debts(self):
        # Insert a visible debt row and verify snapshot exposes debts and summary_meta works.
        with closing(bk.connect()) as conn, conn:
            conn.execute(
                "INSERT INTO account_debts(name,receivable_cents,payable_cents,currency,visible,created_at,updated_at) "
                "VALUES('Friend',5000,0,'CNY',1,'2026-11-01','2026-11-01')"
            )
        op = add()
        ro_reply = ledger.synchronize(dict(ops=[op]), read_only=True)
        self.assertTrue(ro_reply["read_only"])
        self.assertIn("error", ro_reply["results"][0])
        self.assertEqual(len(ro_reply["snapshot"]["entries"]), 0)
        self.assertEqual(ro_reply["snapshot"]["debts"], [{"name": "Friend", "receivable_cents": 5000, "payable_cents": 0}])

        # Switch to writable and confirm entry writes cleanly.
        rw_reply = ledger.synchronize(dict(ops=[op]), read_only=False)
        self.assertFalse(rw_reply["read_only"])
        self.assertNotIn("error", rw_reply["results"][0])
        self.assertEqual(len(rw_reply["snapshot"]["entries"]), 1)

        meta = ledger.summary_meta()
        self.assertEqual(meta["entries"], 1)
        self.assertEqual(meta["accounts"], 2)
        self.assertEqual(meta["min_date"], "2026-11-20")
        self.assertEqual(meta["max_date"], "2026-11-20")

        # Verify HTTPS server in read_only mode rejects writes and serves read_only=True.
        srv = server.PhoneServer(self.folder, "127.0.0.1", 8, 0, testing=True, read_only=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.stop)
        ctx = ssl.create_default_context(cafile=str(self.folder / "phone.pem"))
        token = secrets.token_urlsafe(32)
        p = srv.pairing
        offer = dict(invite=p.issue(), code="654321")
        def req(endpoint, body=None):
            with closing(http.client.HTTPSConnection(*srv.server_address, timeout=6, context=ctx)) as conn:
                conn.request("POST", endpoint, json.dumps(body or {}),
                             dict(Authorization="Bearer " + token, **{"Content-Type": "application/json"}))
                r = conn.getresponse()
                return r.status, json.loads(r.read())
        self.assertEqual(req("/v1/pair", offer)[0], 202)
        self.assertTrue(p.decide(p.request, True))
        status, res = req("/v1/sync", dict(ops=[add()]))
        self.assertEqual(status, 200)
        self.assertTrue(res["read_only"])
        self.assertIn("error", res["results"][0])
        self.assertEqual(len(res["snapshot"]["entries"]), 1)

if __name__=='__main__':unittest.main()
