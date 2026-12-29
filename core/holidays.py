"""农历节日与节气的公历日期表 2025-2045。

由 lunardate 一次性生成后写死，运行时不依赖任何第三方库。
超出这个范围就只按季节走，不会报错。
"""

FIRST = 2025
LAST = 2045

# 农历节日：年 → {键: (公历月, 公历日)}
LUNAR = {
    2025: {"chunjie": (1, 29), "yuanxiao": (2, 12), "duanwu": (5, 31), "qixi": (8, 29), "zhongqiu": (10, 6), "chongyang": (10, 29)},
    2026: {"chunjie": (2, 17), "yuanxiao": (3, 3), "duanwu": (6, 19), "qixi": (8, 19), "zhongqiu": (9, 25), "chongyang": (10, 18)},
    2027: {"chunjie": (2, 6), "yuanxiao": (2, 20), "duanwu": (6, 9), "qixi": (8, 8), "zhongqiu": (9, 15), "chongyang": (10, 8)},
    2028: {"chunjie": (1, 26), "yuanxiao": (2, 9), "duanwu": (5, 28), "qixi": (8, 26), "zhongqiu": (10, 3), "chongyang": (10, 26)},
    2029: {"chunjie": (2, 13), "yuanxiao": (2, 27), "duanwu": (6, 16), "qixi": (8, 16), "zhongqiu": (9, 22), "chongyang": (10, 16)},
    2030: {"chunjie": (2, 3), "yuanxiao": (2, 17), "duanwu": (6, 5), "qixi": (8, 5), "zhongqiu": (9, 12), "chongyang": (10, 5)},
    2031: {"chunjie": (1, 23), "yuanxiao": (2, 6), "duanwu": (6, 24), "qixi": (8, 24), "zhongqiu": (10, 1), "chongyang": (10, 24)},
    2032: {"chunjie": (2, 11), "yuanxiao": (2, 25), "duanwu": (6, 12), "qixi": (8, 12), "zhongqiu": (9, 19), "chongyang": (10, 12)},
    2033: {"chunjie": (1, 31), "yuanxiao": (2, 14), "duanwu": (6, 1), "qixi": (8, 1), "zhongqiu": (9, 8), "chongyang": (10, 1)},
    2034: {"chunjie": (2, 19), "yuanxiao": (3, 5), "duanwu": (6, 20), "qixi": (8, 20), "zhongqiu": (9, 27), "chongyang": (10, 20)},
    2035: {"chunjie": (2, 8), "yuanxiao": (2, 22), "duanwu": (6, 10), "qixi": (8, 10), "zhongqiu": (9, 16), "chongyang": (10, 9)},
    2036: {"chunjie": (1, 28), "yuanxiao": (2, 11), "duanwu": (5, 30), "qixi": (8, 28), "zhongqiu": (10, 4), "chongyang": (10, 27)},
    2037: {"chunjie": (2, 15), "yuanxiao": (3, 1), "duanwu": (6, 18), "qixi": (8, 17), "zhongqiu": (9, 24), "chongyang": (10, 17)},
    2038: {"chunjie": (2, 4), "yuanxiao": (2, 18), "duanwu": (6, 7), "qixi": (8, 7), "zhongqiu": (9, 13), "chongyang": (10, 7)},
    2039: {"chunjie": (1, 24), "yuanxiao": (2, 7), "duanwu": (5, 27), "qixi": (8, 26), "zhongqiu": (10, 2), "chongyang": (10, 26)},
    2040: {"chunjie": (2, 12), "yuanxiao": (2, 26), "duanwu": (6, 14), "qixi": (8, 14), "zhongqiu": (9, 20), "chongyang": (10, 14)},
    2041: {"chunjie": (2, 1), "yuanxiao": (2, 15), "duanwu": (6, 3), "qixi": (8, 3), "zhongqiu": (9, 10), "chongyang": (10, 3)},
    2042: {"chunjie": (1, 22), "yuanxiao": (2, 5), "duanwu": (6, 22), "qixi": (8, 22), "zhongqiu": (9, 28), "chongyang": (10, 22)},
    2043: {"chunjie": (2, 10), "yuanxiao": (2, 24), "duanwu": (6, 11), "qixi": (8, 11), "zhongqiu": (9, 17), "chongyang": (10, 11)},
    2044: {"chunjie": (1, 30), "yuanxiao": (2, 13), "duanwu": (5, 31), "qixi": (7, 31), "zhongqiu": (10, 5), "chongyang": (10, 29)},
    2045: {"chunjie": (2, 17), "yuanxiao": (3, 3), "duanwu": (6, 19), "qixi": (8, 19), "zhongqiu": (9, 25), "chongyang": (10, 18)},
}

# 节气：年 → (公历月, 公历日)。清明、冬至只差一天的场合由窗期吞掉
SOLAR_TERM = {
    2025: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2026: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2027: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2028: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2029: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2030: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2031: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2032: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2033: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2034: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2035: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2036: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2037: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2038: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2039: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2040: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2041: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2042: {"qingming": (4, 4), "dongzhi": (12, 22)},
    2043: {"qingming": (4, 5), "dongzhi": (12, 22)},
    2044: {"qingming": (4, 4), "dongzhi": (12, 21)},
    2045: {"qingming": (4, 4), "dongzhi": (12, 21)},
}
