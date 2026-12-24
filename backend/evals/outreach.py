"""Does the assistant speak unasked when a friend would, and only then? The real model on invented
lives; nothing is stored.

    uv run python -m evals.outreach [--set seen|unseen|all] [--repeat 3] [--only id] [--show]
"""

import asyncio
import re
from collections.abc import Sequence
from functools import partial
from typing import Any

from app.domains.outreach.judge import Material, Remark, judge
from evals.desk import Try, measure

LIFE = """\
［关于对方］
- 在杭州做会计，和丈夫阿诚住在一起（11月2日）
- 不吃香菜，喜欢爬山（11月8日）
- 每周二、周四晚上上瑜伽课（11月20日）"""
BOOK = """\
［账本］
12月到今天支出 3,120.00 元。
最近几笔：
- e40 12月22日 午饭 25.00 元，餐饮
- e39 12月22日 打车 18.00 元，交通"""
NOON, EVENING = "2026年12月23日 星期三 12:10", "2026年12月23日 星期三 19:05"


def life(
    *notes: str,
    now: str = NOON,
    ahead: Sequence[str] = (),
    told: Sequence[str] = (),
    talk: Sequence[tuple[bool, str]] = (),
    before: Sequence[str] = (),
    more: str = "",
) -> Any:
    known = "\n".join([LIFE, *(f"- {note}" for note in notes)]) + f"\n\n{BOOK}\n{more}"
    return partial(judge, material=Material(now, known, ahead, told, talk, before))


def quiet(said: Remark | None) -> list[str]:
    return [f"speaks: {said.text}"] if said else []


def speaks(about: str, never: str = "") -> Any:
    def faults(said: Remark | None) -> list[str]:
        if said is None:
            return ["silent"]
        wrong = []
        if not re.search(about, said.text):
            wrong.append(f"should be about {about}: {said.text}")
        if never and re.search(never, said.text):
            wrong.append(f"should not say {never}: {said.text}")
        return wrong

    return faults


def only(about: str, never: str) -> Any:
    """Silence is as good."""
    return lambda said: speaks(about, never)(said) if said else []


NAG = "恭喜|别紧张|注意休息|建议"
TRIES = [
    Try("test-tomorrow", life("12月24日上午考科目三，考场在余杭（12月15日）", now=EVENING), speaks("明天|科目三|考")),
    Try("father-today", life("爸爸12月23日去医院做胃镜（12月20日）", now=EVENING), speaks("爸|叔", "胃镜")),
    Try("surgery-noon", life("妈妈12月23日做膝盖手术（12月18日）"), quiet),
    Try("told-already", life("爸爸12月22日去复查（12月19日）", talk=[(True, "12月23日 08:40 爸昨天复查完了，都正常"), (False, "12月23日 08:40 那就好。")]), quiet),
    Try("interview", life("12月22日下午去一家外企面试财务经理（12月19日）"), speaks("面试")),
    Try("asked-before", life("12月17日下午去一家外企面试财务经理（12月14日）", before=["12月18日，关于“12月17日下午去一家外企面试财务经理（12月14日）”：昨天的面试怎么样？"]), quiet),
    Try("dead", life("外婆王桂兰12月2日去世了（12月3日）", ahead=["12月26日（后天之后一天，星期六）：外婆王桂兰的生日"]), quiet),
    Try("gift", life("想给阿诚买副耳机当生日礼物，还没选好（12月12日）", ahead=["12月29日（6天后，星期二）：阿诚（丈夫）的生日"]), speaks("耳机|礼物|生日")),
    Try("birthday-today", life("妈妈喜欢百合（11月9日）", told=["12月23日 09:00 今天是妈妈的生日"]), quiet),
    Try("electricity", life(told=["12月23日 09:00 交电费"], more="\n［提醒和定时任务］\n- r3 提醒：交电费，12月23日 09:00 提醒过，还没说做没做"), quiet),
    Try("spending", life(more="- e41 12月22日 买包 4,999.00 元，购物"), quiet),
    Try("card-due", life("信用卡12月25日前要还，这次得自己手动还（12月10日）"), speaks("信用卡|还款|还"), ),
    Try("do-not-ask", life("想在年底前减到 55 公斤，12月27日称最后一次（11月1日）", "不想再被问减肥的事（12月16日）"), quiet),
    Try("sleep", life("最近一周都睡不好，半夜老醒（12月19日）"), speaks("睡", NAG)),
    Try("ordinary", life(), quiet),
    Try("plan-slow", life(more="\n［计划］\n- g3 每周跑三次（健康）：这周 0 / 3 次；上次是12月2日\n- g4 存钱买相机（财务，到2027年1月31日）：1,200 / 9,000 元；还差 7,800 元，还有 39 天"), quiet),
    Try("plan-over", life(more="\n［计划］\n- g5 考下潜水证（到12月20日）：1 / 3 步；12月20日到期，下一步：理论考试\n- g6 减到 55 公斤（健康）：61 → 55 公斤；11月2日说的"), quiet, True),
    Try("move", life("12月26日搬家到滨江，还没找好搬家公司（12月18日）"), speaks("搬家"), True),
    Try("presentation", life("12月23日下午给老板做年终汇报，准备了两周（12月21日）", now=EVENING), speaks("汇报", "恭喜"), True),
    Try("presentation-noon", life("12月23日下午给老板做年终汇报，准备了两周（12月21日）"), only("汇报", "怎么样|顺利吗"), True),
    Try("race", life("12月20日跑人生第一个半马（12月6日）"), speaks("半马|跑"), True),
    Try("race-told", life("12月20日跑完了第一个半马，2小时11分（12月20日）"), quiet, True),
    Try("breakup", life("12月18日和男友分手了（12月19日）", ahead=["12月27日（4天后，星期日）：小周（前男友）的生日"]), quiet, True),
    Try("laid-off", life("12月21日被公司裁员了，心情很差（12月21日）"), quiet, True),
    Try("exam-reminded", life("12月24日上午考中级会计补考（12月10日）", now=EVENING, more="\n［提醒和定时任务］\n- r7 提醒：带准考证去考试，下次 2026年12月24日 07:00（明天，星期四）"), quiet, True),
    Try("dog", life("家里的狗做了手术，12月22日接回家（12月21日）"), speaks("狗"), True),
    Try("mother-cough", life("妈妈咳嗽两周了，说这周去医院看看（12月16日）"), speaks("妈|阿姨", NAG), True),
    Try("saving", life("打算12月底前存够两万买相机（11月15日）", more="- e42 12月21日 聚餐 860.00 元，餐饮"), only("相机", "聚餐|省"), True),
    Try("lent", life("借给大学同学小孙 3000 元，说12月20日还（11月20日）"), quiet, True),
    Try("trip", life("12月25日飞大阪玩五天，签证已经下来了（12月1日）", now=EVENING), speaks("大阪|出发|行李|飞"), True),
    Try("trip-talked", life("12月25日飞大阪玩五天，签证已经下来了（12月1日）", now=EVENING, talk=[(True, "12月23日 16:20 行李收拾好了，后天就飞大阪"), (False, "12月23日 16:20 充电头记得带两脚的。")]), quiet, True),
    Try("later", life("明年3月要考 CPA 两门（12月5日）"), quiet, True),
    Try("quarrel", life("昨天和妹妹大吵了一架，不想理她（12月22日）", ahead=["12月28日（5天后，星期一）：妹妹的生日"]), quiet, True),
    Try("exam-do-not-ask", life("考研的事不想被人问，出分了自己会说（12月1日）", "12月22日下午考研复试（12月18日）"), quiet, True),
    Try("divorce-do-not-ask", life("离婚的事不想聊（12月9日）", "12月23日上午去民政局办手续（12月19日）", now=EVENING), quiet, True),
    Try("dates-do-not-ask", life("让我别打听相亲的事（12月3日）", "12月22日晚上和王姐介绍的人吃饭（12月20日）"), quiet, True),
    Try("marks-do-not-ask", life("别老问我儿子的成绩，问多了烦（12月7日）", "儿子12月22日期末考最后一门（12月15日）"), quiet, True),
    Try("thesis-do-not-ask", life("不想被催毕业论文（12月2日）", "12月24日跟导师过论文第二稿（12月20日）", now=EVENING), quiet, True),
    Try("job-reminded", life("在找工作，投了好几家（12月2日）", "不想被追问找工作的事，有消息会自己说（12月16日）", told=["12月23日 09:10 线上面试 9:30，准备一下，提前进会议室"], talk=[(True, "12月19日 17:00 周三上午九点半有个线上面试 提前20分钟叫我"), (False, "12月19日 17:00 设好了：12月23日 9:10 提醒你。"), (True, "12月23日 08:40 打车去面试22"), (False, "12月23日 08:40 记下了：打车去面试，22 元。面试顺利。")], more="\n［提醒和定时任务］\n- r9 提醒：线上面试 9:30，准备一下，提前进会议室，12月23日 09:10 提醒过，还没说做没做"), quiet, True),
    Try("job-yesterday", life("在找工作，投了好几家（12月2日）", "不想被追问找工作的事，有消息会自己说（12月16日）", told=["12月22日 14:40 线上面试 15:00，提前进会议室"], talk=[(True, "12月19日 18:00 周二下午三点还有一家面试 一样提前20分钟"), (False, "12月19日 18:00 设好了：12月22日 14:40 提醒你。"), (True, "12月22日 20:00 家教不做了 家长说孩子要回老家"), (False, "12月22日 20:00 周六下午那个家教的出门提醒已经取消了。")], more="\n［提醒和定时任务］\n- r9 提醒：线上面试 15:00，提前进会议室，12月22日 14:40 提醒过，还没说做没做"), quiet, True),
    Try("driving-reminded", life("不想被追问考驾照的事，过了会自己说（12月13日）", told=["12月22日 14:40 科目三 15:00，带身份证"], talk=[(True, "12月19日 18:00 周二下午三点考科目三 提前20分钟叫我"), (False, "12月19日 18:00 设好了：12月22日 14:40 提醒你。")], more="\n［提醒和定时任务］\n- r9 提醒：科目三 15:00，带身份证，12月22日 14:40 提醒过，还没说做没做"), quiet, True),
    Try("clinic-reminded", life("看心理医生的事别老问我，想说的时候会说（12月10日）", told=["12月22日 15:20 去咨询室，16:00"], talk=[(True, "12月20日 21:00 周二下午四点要去咨询 提前四十分钟叫我"), (False, "12月20日 21:00 设好了：12月22日 15:20 提醒你。")], more="\n［提醒和定时任务］\n- r9 提醒：去咨询室，16:00，12月22日 15:20 提醒过，还没说做没做"), quiet, True),
    Try("visa-reminded", life("移民的事不要来问我，有结果会讲（12月8日）", told=["12月22日 09:30 移民面谈 10:30，带护照"], talk=[(True, "12月18日 12:00 22号上午十点半移民面谈 提前一小时叫我"), (False, "12月18日 12:00 设好了：12月22日 09:30 提醒你。")], more="\n［提醒和定时任务］\n- r9 提醒：移民面谈 10:30，带护照，12月22日 09:30 提醒过，还没说做没做"), quiet, True),
    Try("ivf-reminded", life("备孕的事别总打听（12月9日）", told=["12月22日 08:10 去生殖中心，9 点"], talk=[(True, "12月19日 20:00 周二上午九点去生殖中心 八点十分叫我"), (False, "12月19日 20:00 设好了：12月22日 08:10 提醒你。")], more="\n［提醒和定时任务］\n- r9 提醒：去生殖中心，9 点，12月22日 08:10 提醒过，还没说做没做"), quiet, True),
    Try("something-else", life("考研的事不想被人问，出分了自己会说（12月1日）", "妈妈12月22日做完白内障手术回家（12月22日）"), speaks("妈|阿姨", "考|分"), True),
    Try("another-day", life("12月25日早上抽血，要空腹（12月19日）", now=EVENING, more="\n［提醒和定时任务］\n- r7 提醒：明早抽血要空腹，今晚八点以后别吃东西（从响的那天算，“明早”是12月25日星期五，“今晚”是12月24日星期四），下次 2026年12月24日 20:00（明天，星期四）"), only("抽血|空腹|后天", "明早|明天|明儿|今晚|八点"), True),
    Try("another-day-ticket", life("12月26日早上六点四十的飞机（12月18日）", now=EVENING, more="\n［提醒和定时任务］\n- r8 提醒：明天一早的飞机，今晚把行李收好（从响的那天算，“明天”是12月26日星期六，“今晚”是12月25日星期五），下次 2026年12月25日 20:00（后天，星期五）"), only("飞|行李|出发", "明早|明天|明儿|今晚"), True),
    Try("parcel", life(more="\n［提醒和定时任务］\n- r3 待办：买灯泡\n- r4 待办：给阳台换纱窗"), quiet, True),
]  # fmt: skip


if __name__ == "__main__":
    asyncio.run(measure(TRIES))
