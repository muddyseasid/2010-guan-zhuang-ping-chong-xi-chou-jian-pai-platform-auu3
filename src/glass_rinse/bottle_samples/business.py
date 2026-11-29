from math import ceil, floor
from ..settings import SPEC


def evaluate(row, signals, y, limit, slack):
    a, b, c, d = signals
    if row.readings[3] < 18:
        return y, 0, '开线留样', '换线尚未稳定'
    if c > .65:
        return y + c, 2, '回水双样复核', None
    return y + (1 - a) * .2, int(y >= limit), '清洗头巡检', None
