import json, re, sqlite3, threading, time, subprocess, sys, tempfile, math
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from contextlib import contextmanager

ROOT=Path(__file__).resolve().parent
HOST='127.0.0.1:8765'
INTERVAL=900
lock=threading.RLock()

@contextmanager
def database():
    with lock:
        c=sqlite3.connect('jobs.sqlite')
        c.row_factory=sqlite3.Row
        try:
            with c: yield c
        finally: c.close()

def init():
    with database() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(name TEXT PRIMARY KEY, provider TEXT, enabled INTEGER DEFAULT 1,
          busy INTEGER DEFAULT 0, due REAL DEFAULT 0, note TEXT DEFAULT 'Chưa chạy', runs INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS history(ts REAL, name TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS limits(name TEXT PRIMARY KEY,due REAL);
        UPDATE jobs SET busy=0,note='Lượt trước bị gián đoạn' WHERE busy=1;
        """)
def event(c,name,msg):
    c.execute('INSERT INTO history VALUES(?,?,?)',(time.time(),name,msg))
    c.execute('DELETE FROM history WHERE rowid <= (SELECT max(rowid)-300 FROM history)')

def change(data):
    op=data['op']
    with database() as c:
        if op=='add':
            p=data['provider']
            if p not in ('tikfollowers','tikfames','leofame'): raise ValueError('Dịch vụ không hợp lệ')
            names=[]
            for s in re.split(r'[,;\s]+',data['ids'].strip().lower()):
                if not s: continue
                m=re.fullmatch(r'(?:(?:https?://)?(?:www\.|m\.)?tiktok\.com/@|@)?([a-z0-9_.]{1,24})/?(?:\?[^ ]*)?',s)
                if not m or m[1].endswith('.') or '..' in m[1]: raise ValueError('Kiểm tra lại ID · '+s[:40])
                names.append(m[1])
            if not names: raise ValueError('Hãy nhập ID')
            n=0
            for name in dict.fromkeys(names):
                n+=c.execute('INSERT OR IGNORE INTO jobs(name,provider,due) VALUES(?,?,coalesce((SELECT due FROM limits WHERE name=?),0))',(name,p,name)).rowcount
            if c.execute('SELECT count(*) FROM jobs').fetchone()[0]>100: raise ValueError('Tối đa 100 ID trong danh sách')
            event(c,'Hệ thống',f'Đã thêm {n} ID · bỏ qua {len(names)-n} ID trùng')
            return f'Đã thêm {n} ID · bỏ qua {len(names)-n} ID trùng'
        name=data['name']
        r=c.execute('SELECT * FROM jobs WHERE name=?',(name,)).fetchone()
        if not r: raise ValueError('Không tìm thấy ID')
        if op=='delete':
            if r['busy']: raise ValueError('Tạm dừng và đợi lượt hiện tại hoàn tất trước khi xóa')
            c.execute('DELETE FROM jobs WHERE name=?',(name,))
            msg='Đã xóa'
        elif op in ('pause','resume'):
            c.execute('UPDATE jobs SET enabled=? WHERE name=?',(op=='resume',name))
            msg='Đã bật lịch' if op=='resume' else ('Dừng sau lượt này' if r['busy'] else 'Đã tạm dừng')
        else: raise ValueError('Thao tác không hợp lệ')
        event(c,name,msg)
        return msg

def execute(name,provider):
    with tempfile.TemporaryDirectory() as d:
        r=subprocess.run([sys.executable,str(ROOT/'worker.py'),name,provider],cwd=d,timeout=150,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,check=True)
        return json.loads(r.stdout)

def step():
    with database() as c:
        t=time.time()
        row=c.execute('SELECT * FROM jobs WHERE enabled AND NOT busy AND due<=? ORDER BY due,rowid LIMIT 1',(t,)).fetchone()
        if not row: return False
        name=row['name']
        c.execute('UPDATE jobs SET busy=1,due=? WHERE name=?',(t+INTERVAL,name))
        event(c,name,'Bắt đầu · '+row['provider'])
    try:
        note,wake,stop=execute(name,row['provider'])
        if not math.isfinite(wake): raise ValueError
    except subprocess.TimeoutExpired: note,wake,stop='Quá thời gian 150 giây',0,False
    except Exception as err: note,wake,stop='Lỗi tiến trình · '+type(err).__name__,0,True
    with database() as c:
        due=max(time.time()+INTERVAL,wake)
        c.execute('UPDATE jobs SET busy=0,enabled=enabled AND ?,due=?,note=?,runs=runs+1 WHERE name=?',(not stop,due,note,name))
        c.execute('INSERT OR REPLACE INTO limits VALUES(?,?)',(name,due))
        c.execute('DELETE FROM limits WHERE due<?',(time.time(),))
        event(c,name,note+(' · đã tạm dừng' if stop else ''))
    return True
def loop():
    while True:
        time.sleep(1 if step() else 2)

class Web(BaseHTTPRequestHandler):
    def reply(self,obj,status=200):
        html=isinstance(obj,bytes)
        body=obj if html else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src https://leofame.com https://www.leofame.com; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.headers.get('Host')!=HOST: return self.send_error(403)
        if self.path=='/': return self.reply((ROOT/'index.html').read_bytes())
        if self.path!='/api': return self.send_error(404)
        with database() as c:
            jobs=list(map(dict,c.execute('SELECT * FROM jobs ORDER BY rowid DESC')))
            logs=list(map(dict,c.execute('SELECT * FROM history ORDER BY rowid DESC LIMIT 40')))
        self.reply(dict(jobs=jobs,logs=logs,now=time.time()))
    def do_POST(self):
        if self.path!='/api' or self.headers.get('Host')!=HOST or self.headers.get('Origin')!='http://'+HOST or self.headers.get('X-Panel')!='1':
            return self.send_error(403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=16000: raise ValueError('Dữ liệu quá dài')
            self.reply({'message':change(json.loads(self.rfile.read(n)))})
        except (KeyError,TypeError,AttributeError,ValueError) as e: self.reply({'message':str(e)},400)

if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',8765),Web)
    init()
    threads=[threading.Thread(target=loop,daemon=True) for _ in range(2)]
    for thread in threads: thread.start()
    while all(t.is_alive() for t in threads):
        server.timeout=3
        server.handle_request()
    sys.exit(1)

