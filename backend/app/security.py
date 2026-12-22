"""Password hashes and opaque cookie sessions; no default admin account."""
import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, Response
from sqlalchemy import select

from app import storage as s

def fail(code, status=400):
    raise HTTPException(status_code=status,detail=code)

def password_hash(password):
    if not 12 <= len(password) <= 256:
        raise ValueError('password_requires_12_to_256_characters')
    salt=secrets.token_bytes(16)
    digest=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)
    return 'scrypt$'+salt.hex()+'$'+digest.hex()

def verify_password(password, encoded):
    try:
        _,salt,expected=encoded.split('$')
        result=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1)
        return hmac.compare_digest(result.hex(),expected)
    except (ValueError,TypeError):
        return False

def initialize_admin(db,password):
    encoded=password_hash(password)
    with db.transaction() as c:
        if c.execute(select(s.admins.c.id)).first():
            raise ValueError('admin_already_initialized')
        s.insert(c,s.admins,id='administrator',password_hash=encoded)

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()

class Security:
    def __init__(self,db,settings):
        self.db,self.settings=db,settings
        self.attempts={}
        self.lock=threading.Lock()

    def origin(self,request:Request):
        if request.headers.get('origin') not in self.settings.allowed_origins:
            fail('origin_forbidden',403)

    def session(self,request,role,required=True):
        raw=request.cookies.get('yida_'+role)
        if not raw or len(raw)>200:
            if required: fail('authentication_required',401)
            return None
        with self.db.transaction() as c:
            row=s.get(c,s.sessions,token_hash(raw))
        if not row or row['role']!=role or datetime.fromisoformat(row['expires_at'])<=datetime.now(timezone.utc):
            if required: fail('authentication_required',401)
            return None
        if role=='admin' and row['payload'].get('account_id'):
            with self.db.transaction() as c:
                account=s.get(c,s.staff_accounts,row['payload']['account_id'])
            if not account or not account['active'] or account['role']!=row['payload'].get('account_role'):
                if required:fail('authentication_required',401)
                return None
        return row['id']

    def issue(self,response:Response,role,*,account=None):
        raw=secrets.token_urlsafe(32);digest=token_hash(raw)
        age=8*3600 if role=='admin' else 7*86400
        with self.db.transaction() as c:
            s.insert(c,s.sessions,id=digest,role=role,expires_at=(datetime.now(timezone.utc)+timedelta(seconds=age)).isoformat(),payload=account or {})
        response.set_cookie('yida_'+role,raw,httponly=True,secure=self.settings.cookie_secure,samesite='strict',max_age=age,path='/')
        return digest

    def admin(self,request:Request):
        actor=self.staff(request)
        if self.identity(actor)['role']!='admin':
            self.audit(actor,'permission_denied',request.url.path)
            fail('administrator_required',403)
        return actor

    def staff(self,request:Request):
        if request.method not in ('GET','HEAD','OPTIONS'): self.origin(request)
        return self.session(request,'admin')

    def identity(self,actor):
        with self.db.transaction() as c:row=s.get(c,s.sessions,actor)
        payload=row['payload']
        return {'role':payload.get('account_role','admin'),'username':payload.get('username','administrator'),
                'account_id':payload.get('account_id','administrator')}

    def audit(self,actor,action,object_id):
        identity=self.identity(actor)
        with self.db.transaction() as c:
            s.insert(c,s.audit_events,actor=identity['account_id'],action=action,object_id=object_id,
                     payload={'role':identity['role'],'username':identity['username']})

    def conversation(self,request,id,write=False,allow_admin=False):
        if write: self.origin(request)
        visitor=self.session(request,'visitor',required=False)
        admin=self.session(request,'admin',required=False) if allow_admin else None
        with self.db.transaction() as c: row=s.get(c,s.conversations,id)
        if admin and write and (not row or not row['payload'].get('admin_test') or row['visitor_id']!='admin_'+admin):
            admin=None
        if not row or (row['visitor_id']!=visitor and not admin):
            fail('conversation_not_found',404)
        if admin and row['visitor_id']!=visitor:
            from app.trace import visible
            if not visible(row,{**self.identity(admin),'session_id':admin}):fail('conversation_not_found',404)
        return row

    def staff_conversation(self,request,id):
        actor=self.staff(request)
        from app.trace import require_scope
        return require_scope(self.db,id,{**self.identity(actor),'session_id':actor})

    def manager(self,request):
        actor=self.staff(request)
        if self.identity(actor)['role'] not in ('admin','supervisor'):
            self.audit(actor,'permission_denied',request.url.path)
            fail('manager_required',403)
        return actor

    def attachment(self,request,id,allow_admin=False):
        with self.db.transaction() as c: row=s.get(c,s.attachments,id)
        if not row: fail('attachment_not_found',404)
        self.conversation(request,row['conversation_id'],allow_admin=allow_admin)
        return row

    def login(self,request,response,password,username='administrator'):
        self.origin(request)
        key=request.client.host if request.client else 'local'
        with self.lock:
            attempts=[t for t in self.attempts.get(key,[]) if time.monotonic()-t<60]
            if len(attempts)>=5: fail('login_rate_limited',429)
            self.attempts[key]=attempts+[time.monotonic()]
        with self.db.transaction() as c:
            if username=='administrator':row=s.get(c,s.admins,'administrator')
            else:
                found=c.execute(select(s.staff_accounts).where(s.staff_accounts.c.username==username,s.staff_accounts.c.active==1)).mappings().first()
                row=dict(found) if found else None
        if not row:
            fail('administrator_not_initialized' if username=='administrator' else 'invalid_credentials',503 if username=='administrator' else 401)
        if not verify_password(password,row['password_hash']): fail('invalid_credentials',401)
        previous=self.session(request,'admin',required=False)
        if previous:
            with self.db.transaction() as c: c.execute(s.sessions.delete().where(s.sessions.c.id==previous))
        role=row.get('role','admin')
        self.issue(response,'admin',account={'account_role':role,'username':username,**({'account_id':row['id']} if username!='administrator' else {})})
        with self.lock: self.attempts.pop(key,None)
        return {'authenticated':True,'role':role,'username':username}
