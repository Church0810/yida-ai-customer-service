"""Run locally; read password using an invisible terminal prompt."""
import getpass
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.config import Settings
from app.storage import Database
from app.security import initialize_admin

if __name__=='__main__':
    password=getpass.getpass('管理员密码（至少12字符）: ')
    confirmation=getpass.getpass('再次输入: ')
    if password!=confirmation: raise SystemExit('两次输入不一致')
    db=Database(Settings().database_path);db.migrate()
    try: initialize_admin(db,password)
    except ValueError as exc: raise SystemExit(str(exc))
    finally: db.close()
    print('管理员已初始化，未打印或保存明文密码。')
