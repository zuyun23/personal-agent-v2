"""The sides of the user's life that things can belong to, whichever domain keeps them. Domains
store the key as plain text. Which domains there are is another matter, see app/areas.py."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    key: str
    name: str
    # What belongs to it, for the model.
    about: str


# In the order in which they are shown. Keys like "t12" are kept free for those that users will
# make themselves, and "people" for the people around the user, who are not a topic to choose.
TOPICS = (
    Topic("money", "财务", "收入、开支、欠款、还钱、存钱，或者打算为什么花多少钱"),
    Topic("health", "健康", "身体、伤病、用药、忌口、饮食习惯、睡眠、运动、体重"),
)
KEYS = frozenset(topic.key for topic in TOPICS)
