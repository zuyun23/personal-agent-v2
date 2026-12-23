"""Accounts, from the server's own command line.

python -m app.cli add 小林      make an account
python -m app.cli pair 小林     make a pairing code for a new device
python -m app.cli list          list accounts
python -m app.cli devices 小林  list the devices that were let in
python -m app.cli remove 小林 3f2a91c0    shut one out, such as a lost phone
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
    commands.add_parser("devices", help="列出配对过的设备").add_argument("name")
    remove = commands.add_parser("remove", help="移除一台设备，比如丢了的手机")
    remove.add_argument("name")
    remove.add_argument("device", help="devices 列出的编号")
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
            elif args.command == "devices":
                for device in service.devices(session, args.name):
                    kind = "手机" if device.is_phone else "网页"
                    seen = f"{device.last_seen_at:%Y-%m-%d %H:%M} UTC"
                    print(f"{str(device.id)[:8]}\t{kind}\t{device.name}\t最近使用 {seen}")
            elif args.command == "remove":
                found = [
                    device
                    for device in service.devices(session, args.name)
                    if len(args.device) >= 8 and str(device.id).startswith(args.device.lower())
                ]
                if len(found) != 1:
                    print(f"没有编号是 {args.device} 的设备", file=sys.stderr)
                    return 1
                service.sign_out(session, found[0].id)
                print(f"已移除：{found[0].name}。几分钟内它就什么也收不到了。")
                if found[0].is_phone:
                    print("它的 SSH 钥匙还在，要一起去掉：sudo scripts/allow-phone.sh --revoke")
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
