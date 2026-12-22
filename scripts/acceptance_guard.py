"""Fail closed before acceptance tools import the application or launch services."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAILY_DATABASE = ROOT / 'data' / 'wardrobe.db'
REFUSAL = '检测到日常库路径，拒绝运行'


def require_isolated_database() -> Path:
    # Inspect the inherited process environment, never Settings or .env defaults.
    raw = os.environ.get('DATABASE_PATH')
    reason = 'DATABASE_PATH 未显式设置'
    if raw and raw.strip():
        candidate = Path(raw).expanduser().resolve()
        daily = DAILY_DATABASE.resolve()
        same = os.path.normcase(str(candidate)) == os.path.normcase(str(daily))
        if not same and candidate.exists() and daily.exists():
            same = candidate.samefile(daily)
        if not same:
            # Child processes may change cwd; retain the path we actually checked.
            os.environ['DATABASE_PATH'] = str(candidate)
            return candidate
        reason = 'DATABASE_PATH 解析后指向 data/wardrobe.db'
    raise RuntimeError(
        f'{REFUSAL}：{reason}。请在运行前显式设置 DATABASE_PATH，'
        '改用隔离目录中的数据库文件（例如系统临时目录/<唯一编号>/test.sqlite3）。'
    )


if __name__ == '__main__':
    print(require_isolated_database())
