"""Accounts, from the server's own command line. The web page does most of this too.

python -m app.cli add 小林        make an account; asks for its password
python -m app.cli password 小林   set another password, when it was forgotten
python -m app.cli pair 小林       make a pairing code for a phone
python -m app.cli list            list accounts
python -m app.cli devices 小林    list the devices that were let in
python -m app.cli remove 小林 3f2a91c0    shut one out, such as a lost phone
"""

import argparse
import sys
from getpass import getpass

from sqlalchemy import func, select

from app.accounts import service
from app.accounts.models import Device, User
from app.core.config import get_settings
from app.core.db import Database


def _ask_password() -> str:
    """Typed twice, since it is not shown; or one line from a pipe."""
    if not sys.stdin.isatty():
        return service.new_password(sys.stdin.readline().rstrip("\n"))
    password = getpass("密码：")
    if getpass("再输一遍：") != password:
        raise service.Unfit("两次输的不一样")
    return service.new_password(password)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="管理账号")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="新建账号")
    add.add_argument("name")
    add.add_argument("--timezone", default=service.ZONE)
    commands.add_parser("password", help="重设密码").add_argument("name")
    pair = commands.add_parser("pair", help="生成配对码")
    pair.add_argument("name")
    commands.add_parser("list", help="列出账号")
    commands.add_parser("devices", help="列出登录过的浏览器和手机").add_argument("name")
    remove = commands.add_parser("remove", help="移除一台设备，比如丢了的手机")
    remove.add_argument("name")
    remove.add_argument("device", help="devices 列出的编号")
    args = parser.parse_args(argv)

    db = Database(get_settings().database_url)
    try:
        if "name" in args:
            with db.begin() as session:
                user = service.find(session, args.name)
            if args.command == "add" and user is not None:
                raise service.NameTaken
            if args.command != "add" and user is None:
                print(f"没有这个账号：{args.name}", file=sys.stderr)
                return 1
        secret = _ask_password() if args.command in ("add", "password") else ""
        with db.begin() as session:
            if args.command == "add":
                user = service.add_user(session, args.name, args.timezone, secret)
                print(f"已建好账号：{user.name}，时区 {user.timezone}")
            elif args.command == "password":
                service.set_password(session, user.id, secret)
                print("密码改好了，网页要重新登录。手机不受影响，用 devices 看有没有不认识的。")
            elif args.command == "pair":
                code = service.new_code(session, user.id)
                print(f"配对码：{code}（10 分钟内有效，只能用一次）")
            elif args.command == "devices":
                for device in service.devices(session, user.id):
                    kind = "手机" if device.is_phone else "网页"
                    seen = f"{device.last_seen_at:%Y-%m-%d %H:%M} UTC"
                    print(f"{str(device.id)[:8]}\t{kind}\t{device.name}\t最近使用 {seen}")
            elif args.command == "remove":
                found = [
                    device
                    for device in service.devices(session, user.id)
                    if len(args.device) >= 8 and str(device.id).startswith(args.device.lower())
                ]
                if len(found) != 1:
                    print(f"没有编号是 {args.device} 的设备", file=sys.stderr)
                    return 1
                service.shut_out(session, user.id, found[0].id)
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
    except service.Unfit as unfit:
        print(unfit, file=sys.stderr)
        return 1
    except service.NameTaken:
        print(f"账号已经存在：{args.name}", file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
