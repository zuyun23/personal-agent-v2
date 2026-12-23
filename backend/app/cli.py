"""Accounts, from the server's own command line.

python -m app.cli add 小林      make an account
python -m app.cli pair 小林     make a pairing code for a new device
python -m app.cli list          list accounts
"""

import argparse
import sys

from sqlalchemy import func, select

from app.accounts import service
from app.accounts.models import Device, User
from app.core.config import get_settings
from app.core.db import Database


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="管理账号")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="新建账号")
    add.add_argument("name")
    add.add_argument("--timezone", default="Asia/Shanghai")
    pair = commands.add_parser("pair", help="生成配对码")
    pair.add_argument("name")
    commands.add_parser("list", help="列出账号")
    args = parser.parse_args(argv)

    db = Database(get_settings().database_url)
    try:
        with db.begin() as session:
            if args.command == "add":
                service.add_user(session, args.name, args.timezone)
                print(f"已建好账号：{args.name}")
            elif args.command == "pair":
                code = service.new_code(session, args.name)
                print(f"配对码：{code}（10 分钟内有效，只能用一次）")
            else:
                rows = session.execute(
                    select(User.name, func.count(Device.id))
                    .outerjoin(Device, Device.user_id == User.id)
                    .group_by(User.id)
                    .order_by(User.created_at)
                )
                for name, devices in rows:
                    print(f"{name}\t{devices} 台设备")
    except service.NoSuchUser:
        print(f"没有这个账号：{args.name}", file=sys.stderr)
        return 1
    except service.NameTaken:
        print(f"账号已经存在：{args.name}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
