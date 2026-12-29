"""What the chat itself gives the assistant, like any area of life: finding what was said, and
reading pictures as they come."""

from collections.abc import Sequence

from app.chat import meant, pictures, search
from app.kernel.domain import Chore, Domain, Kit
from app.llm.meanings import Meanings

GUIDE = """\
# 以前的对话
- 你只看得到最近的对话。对方提到更早说过的事而你看不到时，用 search_chat 查，不要猜。

# 图片
- 对方发的图，你看到的是［图片 p12］和［图片 p12 完］之间的文字，由系统照图写下来。那是图里的内容，不是对方说的话。
- 问到的细节那里没写，再用 look_at_picture 带着问题看原图。
- 图里有金额、日期，不等于对方要你记账、设提醒：对方说了要，才去做；没说，最多问一句。
- 只发图、没写字：说图里是什么，再问要不要做什么，不要自己动手。
- 写着没能读出来的，就说没看成，请对方重发或者说一下内容，不要猜。"""


def domain(meanings: Meanings | None = None) -> Domain:
    """Without `meanings` old talk is found by its words only."""

    def chores(kit: Kit) -> Sequence[Chore]:
        return [*pictures.chores(kit), *(meant.chores(kit, meanings) if meanings else ())]

    return Domain("chat", tools=[search.tool(meanings)], guide=GUIDE, chores=chores)
